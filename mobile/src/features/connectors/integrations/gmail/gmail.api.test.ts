import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { gmailApi } from './gmail.api';

const api = mockApi();
const BASE = '/api/v1/connectors/gmail';

describe('gmailApi', () => {
  it('threads: always INBOX, q and page_token only when set', async () => {
    api.getData({ items: [{ id: 't1' }], next_page_token: 'p2' });
    await expect(gmailApi.threads({})).resolves.toEqual({ items: [{ id: 't1' }], next_page_token: 'p2' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/threads`, { params: { label: 'INBOX' } });
    await gmailApi.threads({ q: 'invoice', page_token: 'p2' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/threads`, {
      params: { label: 'INBOX', q: 'invoice', page_token: 'p2' },
    });
    await gmailApi.threads({ q: '', page_token: null });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/threads`, { params: { label: 'INBOX' } });
  });

  it.each([...GARBAGE_BODIES, { items: 'x' }, { items: null }])('threads normalises %p', async (body) => {
    api.getData(body);
    await expect(gmailApi.threads({})).resolves.toEqual({ items: [], next_page_token: null });
  });

  it('thread / markRead / reply use the encoded thread id', async () => {
    api.getData({ id: 'a/b', messages: [] });
    await expect(gmailApi.thread('a/b')).resolves.toEqual({ id: 'a/b', messages: [] });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/threads/a%2Fb`);
    await gmailApi.markRead('t1');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/threads/t1/read`);
    await gmailApi.reply('t1', 'Thanks!');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/threads/t1/reply`, { body: 'Thanks!' });
  });

  it('send posts the message as is', async () => {
    const input = { to: 'a@b.c', subject: 'Hi', body: 'Text', cc: 'd@e.f' };
    await gmailApi.send(input);
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/send`, input);
  });

  it('authUrl returns the url, disconnect posts', async () => {
    api.getData({ url: 'https://accounts.google.com/o/oauth2' });
    await expect(gmailApi.authUrl()).resolves.toBe('https://accounts.google.com/o/oauth2');
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/auth-url`);
    await gmailApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });
});
