import { api } from '@/lib/api';

import { clampPreviewRows } from './google_sheets.validation';

export type GoogleSheetsAccount = { email?: string | null };

export type Spreadsheet = {
  id: string;
  name: string;
  modified_time?: string | null;
  url?: string | null;
  owner?: string | null;
};

export type SpreadsheetPage = { items: Spreadsheet[]; next_page_token?: string | null };

export type SheetTab = {
  id: number;
  title: string;
  index?: number | null;
  type?: string | null;
  row_count?: number | null;
  column_count?: number | null;
};

export type SpreadsheetDetail = {
  id: string;
  title: string;
  url?: string | null;
  time_zone?: string | null;
  sheets: SheetTab[];
};

/** The first rows of one tab: `items` are rows of display strings (ragged, right-trimmed by Google). */
export type SheetPreviewData = {
  range: string;
  items: string[][];
  row_count: number;
  column_count: number;
  truncated: boolean;
};

const BASE = '/api/v1/connectors/google_sheets';
const spreadsheetPath = (id: string) => `${BASE}/spreadsheets/${encodeURIComponent(id)}`;

export const googleSheetsApi = {
  spreadsheets: async (params: { q?: string; page_token?: string | null }): Promise<SpreadsheetPage> => {
    const { data } = await api.get<SpreadsheetPage>(`${BASE}/spreadsheets`, {
      params: {
        ...(params.q ? { q: params.q } : {}),
        ...(params.page_token ? { page_token: params.page_token } : {}),
      },
    });
    return { items: Array.isArray(data?.items) ? data.items : [], next_page_token: data?.next_page_token ?? null };
  },
  spreadsheet: async (id: string): Promise<SpreadsheetDetail> => {
    const { data } = await api.get<SpreadsheetDetail>(spreadsheetPath(id));
    return { ...data, sheets: Array.isArray(data?.sheets) ? data.sheets : [] };
  },
  preview: async (id: string, sheet: string, rows = 50): Promise<SheetPreviewData> => {
    const { data } = await api.get<SheetPreviewData>(`${spreadsheetPath(id)}/preview`, {
      params: { sheet: sheet.trim(), rows: clampPreviewRows(rows) },
    });
    const items = Array.isArray(data?.items) ? data.items.map((row) => (Array.isArray(row) ? row : [])) : [];
    return {
      range: data?.range ?? '',
      items,
      row_count: typeof data?.row_count === 'number' ? data.row_count : items.length,
      column_count: typeof data?.column_count === 'number' ? data.column_count : 0,
      truncated: !!data?.truncated,
    };
  },
  authUrl: async (): Promise<string> => (await api.get<{ url: string }>(`${BASE}/auth-url`)).data.url,
  disconnect: async (): Promise<void> => {
    await api.post(`${BASE}/disconnect`);
  },
};
