/**
 * Input rules for Google Sheets, mirroring the backend (backend/app/integrations/google_sheets/schemas.py):
 * same limits and patterns, so the app never sends something the server answers with a 422.
 */

/** A spreadsheet id (Drive file id) goes into the URL path: Google's charset, 20..100 characters. */
export const SPREADSHEET_ID_RE = /^[A-Za-z0-9_-]{20,100}$/;
/** Longest search string the backend accepts (`q`). */
export const SEARCH_MAX = 200;
/** Longest tab name Google allows (and the backend accepts for `sheet`). */
export const SHEET_TITLE_MAX = 100;
/** Drive page tokens: printable ASCII without spaces, at most this long. */
export const PAGE_TOKEN_MAX = 2048;
/** `rows` of the preview endpoint. */
export const PREVIEW_ROWS_MIN = 1;
export const PREVIEW_ROWS_MAX = 200;

// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
// eslint-disable-next-line no-control-regex
const CONTROL_GLOBAL_RE = /[\u0000-\u001f\u007f]/g;
const PAGE_TOKEN_RE = /^[\x21-\x7e]+$/;

/** A route param / deep-link id the backend will accept. Anything else is never requested. */
export function isValidSpreadsheetId(raw: string | null | undefined): boolean {
  return typeof raw === 'string' && SPREADSHEET_ID_RE.test(raw.trim());
}

/** The title of an existing tab as Google returns it: non-empty, ≤ 100 characters, no control characters. */
export function isValidSheetName(raw: string | null | undefined): boolean {
  if (typeof raw !== 'string') return false;
  const value = raw.trim();
  return value.length > 0 && value.length <= SHEET_TITLE_MAX && !CONTROL_RE.test(value);
}

/** A `next_page_token` safe to send back; a malformed one ends the list instead of failing it. */
export function isValidPageToken(raw: string | null | undefined): raw is string {
  return typeof raw === 'string' && raw.length > 0 && raw.length <= PAGE_TOKEN_MAX && PAGE_TOKEN_RE.test(raw);
}

/** Preview row count clamped to the backend's 1..200. */
export function clampPreviewRows(rows: number): number {
  if (!Number.isFinite(rows)) return PREVIEW_ROWS_MIN;
  return Math.min(PREVIEW_ROWS_MAX, Math.max(PREVIEW_ROWS_MIN, Math.trunc(rows)));
}

/**
 * A search string safe to send: control characters (pasted line breaks, tabs) become spaces,
 * then it is trimmed and cut to `SEARCH_MAX`, so typing never ends in a 422.
 */
export function normalizeSearch(raw: string | null | undefined): string {
  return (raw ?? '').replace(CONTROL_GLOBAL_RE, ' ').trim().slice(0, SEARCH_MAX).trim();
}
