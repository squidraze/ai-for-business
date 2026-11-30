import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { retailcrmApi } from './retailcrm.api';

const api = mockApi();
const BASE = '/api/v1/connectors/retailcrm';

describe('retailcrmApi', () => {
  it('orders / customers: page, q only when set', async () => {
    api.getData({ items: [{ id: '1' }], next: 2, total: 40 });
    await expect(retailcrmApi.orders({ page: 1 })).resolves.toEqual({ items: [{ id: '1' }], next: 2, total: 40 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/orders`, { params: { page: 1 } });
    await retailcrmApi.customers({ page: 3, q: 'Ali' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/customers`, { params: { page: 3, q: 'Ali' } });
  });

  it.each(GARBAGE_BODIES)('lists normalise %p', async (body) => {
    api.getData(body);
    await expect(retailcrmApi.orders({ page: 1 })).resolves.toEqual({ items: [], next: null, total: null });
    api.getData(body);
    await expect(retailcrmApi.customers({ page: 1 })).resolves.toEqual({ items: [], next: null, total: null });
  });

  it('order / customer / addNote encode ids', async () => {
    await retailcrmApi.order('A-1/2');
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/orders/A-1%2F2`);
    await retailcrmApi.customer('9');
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/customers/9`);
    api.postData({ id: 'n1' });
    await expect(retailcrmApi.addNote('9', 'VIP')).resolves.toEqual({ id: 'n1' });
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/customers/9/notes`, { text: 'VIP' });
  });

  it('connect sends url and api_key, disconnect posts', async () => {
    await retailcrmApi.connect('https://shop.retailcrm.ru', 'key123');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/connect`, { url: 'https://shop.retailcrm.ru', api_key: 'key123' });
    await retailcrmApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });
});
