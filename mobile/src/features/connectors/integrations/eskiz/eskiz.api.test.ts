import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { eskizApi } from './eskiz.api';

const api = mockApi();
const BASE = '/api/v1/connectors/eskiz';

describe('eskizApi', () => {
  it('balance returns the number and currency', async () => {
    api.getData({ balance: 12000, currency: 'UZS' });
    await expect(eskizApi.balance()).resolves.toEqual({ balance: 12000, currency: 'UZS' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/balance`);
  });

  it.each([...GARBAGE_BODIES, { balance: '12000', currency: '' }])('balance normalises %p', async (body) => {
    api.getData(body);
    await expect(eskizApi.balance()).resolves.toEqual({ balance: null, currency: 'UZS' });
  });

  it('messages passes days and page', async () => {
    api.getData({ items: [{ id: '1' }], next: 2, total: 3 });
    await expect(eskizApi.messages({ days: 7, page: 1 })).resolves.toEqual({ items: [{ id: '1' }], next: 2, total: 3 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/messages`, { params: { days: 7, page: 1 } });
  });

  it.each([...GARBAGE_BODIES, { items: 'x', next: '2', total: null }])('messages normalises %p', async (body) => {
    api.getData(body);
    await expect(eskizApi.messages({ days: 30, page: 1 })).resolves.toEqual({ items: [], next: null, total: null });
  });

  it('connect sends email and password, disconnect posts', async () => {
    await eskizApi.connect('me@shop.uz', 'p@ss');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/connect`, { email: 'me@shop.uz', password: 'p@ss' });
    await eskizApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });
});
