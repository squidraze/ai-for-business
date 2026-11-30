/**
 * Input rules for BILLZ, mirroring the backend (backend/app/integrations/billz/schemas.py):
 * same limits, same field codes (`validation.<code>` in the translations).
 */

import { isTooLong, normalizeSearch as normalizeSearchTo, type FieldCheck } from '../../validation';

/** BILLZ doesn't document the integration key format; these are the backend's bounds. */
export const SECRET_MIN = 8;
export const SECRET_MAX = 4096;
/** Longest search string the backend accepts (`q`). */
export const SEARCH_MAX = 100;
/** Longest report period, in days, start and end included. */
export const RANGE_MAX_DAYS = 366;
const REPORT_MIN_DATE = '2000-01-01';

export type BillzKeyCode = 'required' | 'too_short' | 'too_long' | 'control_chars' | 'billz_invalid_key';
export type BillzPeriodCode = 'invalid_date' | 'out_of_range' | 'billz_invalid_range' | 'billz_range_too_long';

export type { FieldCheck };

// Cc (C0, DEL, C1) and the invisible format characters the backend also rejects (zero-width, BOM, bidi).
// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f-\u009f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/;
// eslint-disable-next-line no-control-regex
const CONTROL_GLOBAL_RE = /[\u0000-\u001f\u007f-\u009f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g;
const SECRET_RE = /^[\x21-\x7e]+$/; // printable ASCII, no spaces
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** The key as it will be sent (trimmed) and the first broken rule, in the backend's order. */
export function checkSecretKey(raw: string | null | undefined): FieldCheck<BillzKeyCode> {
  const value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (CONTROL_RE.test(value)) return { value, error: 'control_chars' };
  if (isTooLong(value, SECRET_MAX)) return { value, error: 'too_long' };
  if (!SECRET_RE.test(value)) return { value, error: 'billz_invalid_key' };
  if (value.length < SECRET_MIN) return { value, error: 'too_short' };
  return { value, error: null };
}

/**
 * The shared search normalisation with BILLZ's wider control class (invisible format characters
 * become spaces too), cut to the backend's `SEARCH_MAX`.
 */
export function normalizeSearch(raw: string | null | undefined): string {
  return normalizeSearchTo(raw, SEARCH_MAX, CONTROL_GLOBAL_RE);
}

/** A BILLZ customer / shop id: a UUID (any version). */
export function isBillzId(raw: unknown): raw is string {
  return typeof raw === 'string' && UUID_RE.test(raw.trim());
}

function dayNumber(value: string): number | null {
  const m = DATE_RE.exec(value);
  if (!m) return null;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const date = new Date(Date.UTC(y, mo - 1, d));
  if (date.getUTCFullYear() !== y || date.getUTCMonth() !== mo - 1 || date.getUTCDate() !== d) return null;
  return Math.round(date.getTime() / 86_400_000);
}

/** Tashkent's calendar day (UTC+5, no DST), the backend's "today". */
function tashkentToday(now: Date): number {
  return Math.floor((now.getTime() + 5 * 3_600_000) / 86_400_000);
}

/**
 * A sales report period: both `YYYY-MM-DD`, 2000-01-01 … tomorrow in Tashkent, start ≤ end and at
 * most RANGE_MAX_DAYS. Returns the first broken rule and the field it belongs to, or null.
 */
export function checkPeriod(
  period: { start_date: string; end_date: string },
  now = new Date(),
): { field: 'start_date' | 'end_date'; error: BillzPeriodCode } | null {
  const min = dayNumber(REPORT_MIN_DATE) as number;
  const max = tashkentToday(now) + 1;
  const days: Record<'start_date' | 'end_date', number> = { start_date: 0, end_date: 0 };
  for (const field of ['start_date', 'end_date'] as const) {
    const n = dayNumber(period[field] ?? '');
    if (n === null) return { field, error: 'invalid_date' };
    if (n < min || n > max) return { field, error: 'out_of_range' };
    days[field] = n;
  }
  if (days.start_date > days.end_date) return { field: 'end_date', error: 'billz_invalid_range' };
  if (days.end_date - days.start_date + 1 > RANGE_MAX_DAYS) return { field: 'end_date', error: 'billz_range_too_long' };
  return null;
}
