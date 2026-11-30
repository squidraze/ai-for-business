import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { connectorsApi } from './connectors.api';

const api = mockApi();

describe('connectorsApi.list', () => {
  it('GETs /api/v1/connectors and returns the rows', async () => {
    const rows = [{ id: 'telegram', connected: true, account: { username: 'x' } }];
    api.getData(rows);
    await expect(connectorsApi.list()).resolves.toEqual(rows);
    expect(api.get).toHaveBeenCalledWith('/api/v1/connectors');
  });

  it.each(GARBAGE_BODIES)('normalises %p to []', async (body) => {
    api.getData(body);
    await expect(connectorsApi.list()).resolves.toEqual([]);
  });
});
