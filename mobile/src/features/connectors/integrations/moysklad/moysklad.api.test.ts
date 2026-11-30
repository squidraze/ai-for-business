import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { moyskladApi } from './moysklad.api';

const api = mockApi();
const BASE = '/api/v1/connectors/moysklad';

describe('moyskladApi', () => {
  it('stock / orders pass offset, q only when set', async () => {
    api.getData({ items: [{ id: 's' }], next: 100 });
    await expect(moyskladApi.stock({ offset: 0 })).resolves.toEqual({ items: [{ id: 's' }], next: 100 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/stock`, { params: { offset: 0 } });
    await moyskladApi.orders({ offset: 100, q: '00012' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/orders`, { params: { offset: 100, q: '00012' } });
  });

  it.each(GARBAGE_BODIES)('lists normalise %p', async (body) => {
    api.getData(body);
    await expect(moyskladApi.stock({ offset: 0 })).resolves.toEqual({ items: [], next: null });
    api.getData(body);
    await expect(moyskladApi.orders({ offset: 0 })).resolves.toEqual({ items: [], next: null });
  });

  it('order encodes the id', async () => {
    await moyskladApi.order('uuid/1');
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/orders/uuid%2F1`);
  });

  it('connect sends token, disconnect posts', async () => {
    await moyskladApi.connect('tok');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/connect`, { token: 'tok' });
    await moyskladApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });
});
