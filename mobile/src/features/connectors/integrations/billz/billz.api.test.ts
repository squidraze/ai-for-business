import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { billzApi } from './billz.api';

const api = mockApi();
const BASE = '/api/v1/connectors/billz';
const EMPTY = { items: [], next: null, total: null };

describe('billzApi', () => {
  it('products / clients pass page and q', async () => {
    api.getData({ items: [{ id: 'p' }], next: 2, total: 10 });
    await expect(billzApi.products({ page: 1, q: 'cola' })).resolves.toEqual({
      items: [{ id: 'p' }],
      next: 2,
      total: 10,
    });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/products`, { params: { page: 1, q: 'cola' } });
    await billzApi.clients({ page: 2 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/clients`, { params: { page: 2 } });
  });

  it('sales / totals pass the period', async () => {
    const period = { start_date: '2025-06-01', end_date: '2025-06-07' };
    await billzApi.sales({ ...period, page: 1 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/sales`, { params: { ...period, page: 1 } });
    api.getData({ ...period, total: 100 });
    await expect(billzApi.totals(period)).resolves.toMatchObject({ total: 100 });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/sales/totals`, { params: period });
  });

  it.each([...GARBAGE_BODIES, { items: {}, next: '2', total: '10' }])('pages normalise %p', async (body) => {
    for (const call of [
      () => billzApi.products({ page: 1 }),
      () => billzApi.clients({ page: 1 }),
      () => billzApi.sales({ start_date: 'a', end_date: 'b', page: 1 }),
    ]) {
      api.getData(body);
      await expect(call()).resolves.toEqual(EMPTY);
    }
  });

  it('client encodes the id', async () => {
    await billzApi.client('a b');
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/clients/a%20b`);
  });

  it('connect sends secret_key, disconnect posts', async () => {
    api.postData({ status: 'ok', account: { company_name: 'Shop' } });
    await expect(billzApi.connect('sk_123')).resolves.toEqual({ status: 'ok', account: { company_name: 'Shop' } });
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/connect`, { secret_key: 'sk_123' });
    await billzApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });
});
