import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { bitrixApi, isBitrixEntity } from './bitrix24.api';

const api = mockApi();
const BASE = '/api/v1/connectors/bitrix24';

describe('bitrixApi', () => {
  it('list: deals/leads with start, q only when set', async () => {
    api.getData({ items: [{ id: '1' }], next: 50 });
    await expect(bitrixApi.list('deals', { start: 0 })).resolves.toEqual({ items: [{ id: '1' }], next: 50 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/deals`, { params: { start: 0 } });
    await bitrixApi.list('leads', { start: 50, q: 'acme' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/leads`, { params: { start: 50, q: 'acme' } });
  });

  it.each(GARBAGE_BODIES)('list normalises %p', async (body) => {
    api.getData(body);
    await expect(bitrixApi.list('deals', { start: 0 })).resolves.toEqual({ items: [], next: null });
  });

  it('detail / addComment encode the id', async () => {
    api.getData({ id: '7', comments: [] });
    await expect(bitrixApi.detail('deals', '7')).resolves.toEqual({ id: '7', comments: [] });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/deals/7`);
    api.postData({ id: 'c1' });
    await expect(bitrixApi.addComment('leads', 'a/b', 'Called back')).resolves.toEqual({ id: 'c1' });
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/leads/a%2Fb/comments`, { text: 'Called back' });
  });

  it('connect sends webhook_url, disconnect posts', async () => {
    api.postData({ status: 'ok', account: { portal: 'x.bitrix24.ru' } });
    await bitrixApi.connect('https://x.bitrix24.ru/rest/1/abc/');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/connect`, { webhook_url: 'https://x.bitrix24.ru/rest/1/abc/' });
    await bitrixApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });

  it('isBitrixEntity accepts only deals and leads', () => {
    expect(isBitrixEntity('deals')).toBe(true);
    expect(isBitrixEntity('leads')).toBe(true);
    for (const value of ['contacts', '', null, undefined, ['deals'], 1]) expect(isBitrixEntity(value)).toBe(false);
  });
});
