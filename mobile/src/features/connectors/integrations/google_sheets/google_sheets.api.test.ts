import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { googleSheetsApi } from './google_sheets.api';

const api = mockApi();
const BASE = '/api/v1/connectors/google_sheets';

describe('googleSheetsApi', () => {
  it('spreadsheets: q and page_token only when set', async () => {
    api.getData({ items: [{ id: 's1', name: 'Sales' }], next_page_token: null });
    await expect(googleSheetsApi.spreadsheets({})).resolves.toEqual({
      items: [{ id: 's1', name: 'Sales' }],
      next_page_token: null,
    });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/spreadsheets`, { params: {} });
    await googleSheetsApi.spreadsheets({ q: 'sales', page_token: 'n' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/spreadsheets`, { params: { q: 'sales', page_token: 'n' } });
  });

  it.each(GARBAGE_BODIES)('spreadsheets normalises %p', async (body) => {
    api.getData(body);
    await expect(googleSheetsApi.spreadsheets({})).resolves.toEqual({ items: [], next_page_token: null });
  });

  it('spreadsheet: encodes the id and always returns a sheets array', async () => {
    api.getData({ id: 'x', title: 'T', sheets: [{ id: 0, title: 'Sheet1' }] });
    await expect(googleSheetsApi.spreadsheet('a/b')).resolves.toMatchObject({ sheets: [{ id: 0, title: 'Sheet1' }] });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/spreadsheets/a%2Fb`);
    api.getData({ id: 'x', title: 'T', sheets: null });
    await expect(googleSheetsApi.spreadsheet('x')).resolves.toMatchObject({ id: 'x', sheets: [] });
    api.getData(undefined);
    await expect(googleSheetsApi.spreadsheet('x')).resolves.toMatchObject({ sheets: [] });
  });

  it('preview: passes sheet and rows (default 50)', async () => {
    api.getData({ range: 'A1:C2', items: [['a', 'b'], ['c']], row_count: 2, column_count: 3, truncated: true });
    await expect(googleSheetsApi.preview('id1', 'Sheet 1')).resolves.toEqual({
      range: 'A1:C2',
      items: [['a', 'b'], ['c']],
      row_count: 2,
      column_count: 3,
      truncated: true,
    });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/spreadsheets/id1/preview`, {
      params: { sheet: 'Sheet 1', rows: 50 },
    });
    await googleSheetsApi.preview('id1', 'S', 10);
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/spreadsheets/id1/preview`, { params: { sheet: 'S', rows: 10 } });
  });

  it('preview: normalises garbage rows and counts', async () => {
    api.getData({ items: [['a'], 'junk', null, ['b', 'c']], row_count: 'many' });
    await expect(googleSheetsApi.preview('id', 'S')).resolves.toEqual({
      range: '',
      items: [['a'], [], [], ['b', 'c']],
      row_count: 4,
      column_count: 0,
      truncated: false,
    });
  });

  it.each(GARBAGE_BODIES)('preview normalises %p to an empty table', async (body) => {
    api.getData(body);
    await expect(googleSheetsApi.preview('id', 'S')).resolves.toEqual({
      range: '',
      items: [],
      row_count: 0,
      column_count: 0,
      truncated: false,
    });
  });

  it('authUrl / disconnect', async () => {
    api.getData({ url: 'https://google/auth' });
    await expect(googleSheetsApi.authUrl()).resolves.toBe('https://google/auth');
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/auth-url`);
    await googleSheetsApi.disconnect();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/disconnect`);
  });
});
