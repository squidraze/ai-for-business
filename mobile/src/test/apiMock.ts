import { AxiosError, AxiosHeaders, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios';

import { api } from '@/lib/api';

/**
 * Spies on the shared axios `api` for one test file: `get`/`post` resolve with
 * `{ data }` you queue via `getData`/`postData`. Restored after each test.
 */
export function mockApi() {
  const mocks = {
    get: undefined as unknown as jest.SpyInstance,
    post: undefined as unknown as jest.SpyInstance,
  };
  beforeEach(() => {
    mocks.get = jest.spyOn(api, 'get').mockResolvedValue({ data: undefined });
    mocks.post = jest.spyOn(api, 'post').mockResolvedValue({ data: undefined });
  });
  afterEach(() => {
    mocks.get.mockRestore();
    mocks.post.mockRestore();
  });
  return {
    get get() {
      return mocks.get;
    },
    get post() {
      return mocks.post;
    },
    getData(data: unknown) {
      mocks.get.mockResolvedValueOnce({ data });
    },
    postData(data: unknown) {
      mocks.post.mockResolvedValueOnce({ data });
    },
  };
}

/** An axios error with a server response, as the backend sends it. */
export function httpError(status: number, data?: unknown, url = '/x'): AxiosError {
  const config = { url, headers: new AxiosHeaders() } as InternalAxiosRequestConfig;
  const response = { status, statusText: '', data, headers: {}, config } as AxiosResponse;
  return new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_RESPONSE', config, {}, response);
}

/** Values a broken or changed backend might send instead of the expected body. */
export const GARBAGE_BODIES: unknown[] = [undefined, null, '', 'oops', 42, [], {}];
