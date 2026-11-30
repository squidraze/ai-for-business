import { AxiosError } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { HttpRequest } from '@/bridge/protocol';
import { flushMicrotasks, installNativeHost } from '@/test/bridge';

import { isAbortError } from './errors';

// The client holds the pending-request map and the request counter at module
// level: a fresh module per test keeps request ids predictable.
type ClientModule = typeof import('./client');
let client: ClientModule;
let host: ReturnType<typeof installNativeHost>;

beforeEach(async () => {
  vi.resetModules();
  const bridge = await import('@/bridge/bridge');
  host = installNativeHost(bridge);
  client = await import('./client');
  client.configureApi();
});

afterEach(() => {
  vi.useRealTimers();
});

const requests = () => host.messages('http.request') as HttpRequest[];

/** axios runs its pipeline on promises, so the adapter posts a tick later. */
async function waitForRequests(count: number): Promise<HttpRequest[]> {
  await vi.waitFor(() => expect(requests().length).toBeGreaterThanOrEqual(count));
  return requests();
}

const okResponse = (requestId: string, data: unknown, status = 200) =>
  host.deliver({ type: 'http.response', payload: { requestId, ok: true, status, data } });

describe('api()', () => {
  it('throws before configureApi()', async () => {
    vi.resetModules();
    const fresh = await import('./client');
    expect(() => fresh.api()).toThrow(/before `init`/);
  });
});

describe('request encoding', () => {
  it('posts http.request with method, path, params and body', async () => {
    const pending = client
      .api()
      .post('/api/v1/things', { a: 1 }, { params: { q: 'x', n: 2, b: true } });

    expect(await waitForRequests(1)).toEqual([
      {
        requestId: 'req-1',
        method: 'post',
        url: '/api/v1/things',
        params: { q: 'x', n: 2, b: true },
        body: { a: 1 },
      },
    ]);

    okResponse('req-1', { id: 7 }, 201);
    await expect(pending).resolves.toMatchObject({ status: 201, data: { id: 7 } });
  });

  it('drops non-scalar params and omits empty params / undefined body', async () => {
    const pending = client
      .api()
      .get('/api/v1/x', { params: { nested: { a: 1 }, list: [1], nil: null } });

    const [request] = await waitForRequests(1);
    expect(request).toEqual({ requestId: 'req-1', method: 'get', url: '/api/v1/x' });

    okResponse('req-1', null);
    await pending;
  });

  it('gives each request its own id', async () => {
    const a = client.api().get('/api/v1/a');
    const b = client.api().delete('/api/v1/b');
    const [first, second] = await waitForRequests(2);
    expect(first.requestId).not.toBe(second.requestId);
    expect(second.method).toBe('delete');
    okResponse(first.requestId, 1);
    okResponse(second.requestId, 2);
    await Promise.all([a, b]);
  });

  it.each(['https://evil.example/api', '//evil.example/api', 'api/v1/relative'])(
    'refuses a non-path URL (%s) without posting anything',
    async (url) => {
      await expect(client.api().get(url)).rejects.toThrow(/Unsupported request/);
      expect(requests()).toHaveLength(0);
    },
  );

  it('refuses a FormData body inside the native host', async () => {
    const form = new FormData();
    form.append('file', 'x');
    await expect(client.api().post('/api/v1/upload', form)).rejects.toThrow(/multipart/);
    expect(requests()).toHaveLength(0);
  });
});

describe('response correlation', () => {
  it('matches responses to requests by requestId, regardless of order', async () => {
    const first = client.api().get('/api/v1/a');
    const second = client.api().get('/api/v1/b');
    await waitForRequests(2);

    okResponse('req-2', 'B');
    okResponse('req-1', 'A');

    await expect(first).resolves.toMatchObject({ data: 'A' });
    await expect(second).resolves.toMatchObject({ data: 'B' });
  });

  it('ignores a response for an unknown request id', async () => {
    const pending = client.api().get('/api/v1/a');
    await waitForRequests(1);
    const settled = vi.fn();
    pending.then(settled, settled);

    okResponse('req-999', 1);
    await flushMicrotasks();
    expect(settled).not.toHaveBeenCalled();

    okResponse('req-1', 2);
    await expect(pending).resolves.toMatchObject({ data: 2 });
  });

  it('a duplicate response cannot settle a request twice', async () => {
    const pending = client.api().get('/api/v1/a');
    await waitForRequests(1);
    okResponse('req-1', 'first');
    okResponse('req-1', 'second');
    await expect(pending).resolves.toMatchObject({ data: 'first' });
  });
});

describe('failures', () => {
  async function failWith(payload: Record<string, unknown>): Promise<AxiosError> {
    const pending = client.api().get('/api/v1/a');
    await waitForRequests(1);
    host.deliver({
      type: 'http.response',
      payload: { requestId: 'req-1', ok: false, message: 'failed', ...payload },
    });
    return (await pending.catch((e: unknown) => e)) as AxiosError;
  }

  it('turns ok:false with a status into an AxiosError carrying response.data', async () => {
    const error = await failWith({ status: 409, data: { detail: 'busy' } });
    expect(error).toBeInstanceOf(AxiosError);
    expect(error.response?.status).toBe(409);
    expect(error.response?.data).toEqual({ detail: 'busy' });
    expect(error.code).toBe(AxiosError.ERR_BAD_REQUEST);
  });

  it('marks 5xx as ERR_BAD_RESPONSE', async () => {
    const error = await failWith({ status: 503 });
    expect(error.code).toBe(AxiosError.ERR_BAD_RESPONSE);
  });

  it('a failure with no status has no response and defaults to ERR_NETWORK', async () => {
    const error = await failWith({});
    expect(error.response).toBeUndefined();
    expect(error.code).toBe(AxiosError.ERR_NETWORK);
  });

  it('keeps the host-provided code (e.g. ECONNABORTED)', async () => {
    const error = await failWith({ code: 'ECONNABORTED' });
    expect(error.code).toBe('ECONNABORTED');
  });

  it('falls back to a translated message when the host sends none', async () => {
    const error = await failWith({ message: '', status: 500 });
    expect(error.message).toBe('The request failed.');
  });

  it('rejects an ok:true response whose status fails validateStatus', async () => {
    const pending = client.api().get('/api/v1/a');
    await waitForRequests(1);
    okResponse('req-1', null, 418);
    const error = (await pending.catch((e: unknown) => e)) as AxiosError;
    expect(error.response?.status).toBe(418);
  });
});

describe('timeouts and aborts', () => {
  it('times out, tells the host to abort, and drops the late response', async () => {
    vi.useFakeTimers();
    const outcome = client
      .api()
      .get('/api/v1/slow', { timeout: 1000 })
      .catch((e: unknown) => e);
    await flushMicrotasks(20);
    expect(requests()).toHaveLength(1);

    vi.advanceTimersByTime(1000);
    const error = (await outcome) as AxiosError;

    expect(error.code).toBe(AxiosError.ECONNABORTED);
    expect(host.messages('http.abort')).toEqual([{ requestId: 'req-1' }]);
    // A straggler must not throw or resurrect anything.
    expect(() => okResponse('req-1', 1)).not.toThrow();
  });

  it('uses the 30s floor when no timeout is configured', async () => {
    vi.useFakeTimers();
    const outcome = client
      .api()
      .get('/api/v1/slow', { timeout: 0 })
      .catch((e: unknown) => e);
    await flushMicrotasks(20);
    expect(requests()).toHaveLength(1);

    vi.advanceTimersByTime(29_999);
    expect(host.messages('http.abort')).toHaveLength(0);
    vi.advanceTimersByTime(1);

    expect(((await outcome) as AxiosError).message).toMatch(/30000ms/);
  });

  it('an abort signal cancels in flight and posts http.abort', async () => {
    const controller = new AbortController();
    const outcome = client
      .api()
      .get('/api/v1/a', { signal: controller.signal })
      .catch((e: unknown) => e);
    await waitForRequests(1);

    controller.abort();
    const error = await outcome;

    expect(isAbortError(error)).toBe(true);
    expect(host.messages('http.abort')).toEqual([{ requestId: 'req-1' }]);
  });

  it('an already-aborted signal posts nothing at all', async () => {
    const controller = new AbortController();
    controller.abort();

    const error = await client
      .api()
      .get('/api/v1/a', { signal: controller.signal })
      .catch((e: unknown) => e);

    expect(isAbortError(error)).toBe(true);
    expect(host.envelopes().filter((e) => e.type.startsWith('http.'))).toHaveLength(0);
  });
});
