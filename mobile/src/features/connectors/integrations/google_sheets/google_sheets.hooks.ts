import { useInfiniteQuery, useQuery } from '@tanstack/react-query';

import { googleSheetsApi } from './google_sheets.api';
import { isValidPageToken, isValidSheetName, isValidSpreadsheetId, normalizeSearch } from './google_sheets.validation';

export const PREVIEW_ROWS = 50;

export const googleSheetsKeys = {
  all: ['google_sheets'] as const,
  list: (q: string) => [...googleSheetsKeys.all, 'list', q] as const,
  spreadsheet: (id: string) => [...googleSheetsKeys.all, 'spreadsheet', id] as const,
  preview: (id: string, sheet: string) => [...googleSheetsKeys.all, 'preview', id, sheet] as const,
};

/** The user's spreadsheets, most recently modified first, paged by Drive's `next_page_token`. */
export function useSpreadsheets(rawQuery: string) {
  const q = normalizeSearch(rawQuery);
  return useInfiniteQuery({
    queryKey: googleSheetsKeys.list(q),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => googleSheetsApi.spreadsheets({ q: q || undefined, page_token: pageParam }),
    // a malformed token would be a 422 on the next page: end the list instead
    getNextPageParam: (last) => (isValidPageToken(last.next_page_token) ? last.next_page_token : null),
  });
}

/** Title, link and tabs of one spreadsheet. */
export function useSpreadsheet(id: string) {
  return useQuery({
    queryKey: googleSheetsKeys.spreadsheet(id),
    queryFn: () => googleSheetsApi.spreadsheet(id),
    // the id comes from the route (or a deep link): an id the backend would refuse is never requested
    enabled: isValidSpreadsheetId(id),
  });
}

/** The first PREVIEW_ROWS rows of one tab. */
export function useSheetPreview(id: string, sheet: string) {
  return useQuery({
    queryKey: googleSheetsKeys.preview(id, sheet),
    queryFn: () => googleSheetsApi.preview(id, sheet, PREVIEW_ROWS),
    enabled: isValidSpreadsheetId(id) && isValidSheetName(sheet),
  });
}
