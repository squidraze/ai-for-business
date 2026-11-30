/**
 * Client-side rules of the Eskiz connect form and history screen, identical to the
 * backend's (backend/app/integrations/eskiz/schemas.py). Each validator returns an
 * error code, translated as `validation.<code>`, or null.
 */

import { CC_CHARS_RE, isTooLong } from '../../validation';

export type EskizFieldCode = 'required' | 'invalid' | 'invalid_email' | 'too_long' | 'control_chars' | 'out_of_range';

export const ESKIZ_EMAIL_MAX = 254;
export const ESKIZ_PASSWORD_MAX = 256;
export const ESKIZ_DAYS_MIN = 1;
export const ESKIZ_DAYS_MAX = 366;
export const ESKIZ_PAGE_MAX = 1000;

/** The look-back periods the history screen offers (all inside 1..366). */
export const ESKIZ_PERIODS = ['7', '30', '90'] as const;
export type EskizPeriodValue = (typeof ESKIZ_PERIODS)[number];

// local@domain.tld, no spaces; the server runs a full RFC check on top.
const EMAIL_RE = /^[^\s@]+@[^\s@.]+(\.[^\s@.]+)+$/;
// C0 controls and DEL..C1, like unicodedata category "Cc" on the server.
const CONTROL_RE = CC_CHARS_RE;

/** The email is trimmed but keeps its case: Eskiz gets it as typed. */
export function normalizeEskizEmail(value: string): string {
  return (value ?? '').trim();
}

export function validateEskizEmail(value: string): EskizFieldCode | null {
  const email = normalizeEskizEmail(value);
  if (!email) return 'required';
  if (isTooLong(email, ESKIZ_EMAIL_MAX) || CONTROL_RE.test(email) || !EMAIL_RE.test(email)) return 'invalid_email';
  return null;
}

/** Not trimmed: the password is sent exactly as typed. */
export function validateEskizPassword(value: string): EskizFieldCode | null {
  const password = value ?? '';
  if (!password) return 'required';
  if (isTooLong(password, ESKIZ_PASSWORD_MAX)) return 'too_long';
  if (CONTROL_RE.test(password)) return 'control_chars';
  return null;
}

export type EskizConnectErrors = { email: EskizFieldCode | null; password: EskizFieldCode | null };

export function validateEskizConnect(email: string, password: string): EskizConnectErrors {
  return { email: validateEskizEmail(email), password: validateEskizPassword(password) };
}

export function isEskizConnectValid(email: string, password: string): boolean {
  const errors = validateEskizConnect(email, password);
  return !errors.email && !errors.password;
}

/** Server 422 `fields` → the connect form's fields (other keys are ignored). */
export function eskizConnectServerErrors(fields: Record<string, string> | null | undefined): {
  email: string | null;
  password: string | null;
} {
  const pick = (key: string) => (fields && typeof fields[key] === 'string' && fields[key] ? fields[key] : null);
  return { email: pick('email'), password: pick('password') };
}

export function isEskizPeriod(value: unknown): value is EskizPeriodValue {
  return typeof value === 'string' && (ESKIZ_PERIODS as readonly string[]).includes(value);
}

export function validateEskizDays(days: number): EskizFieldCode | null {
  if (!Number.isInteger(days)) return 'invalid';
  if (days < ESKIZ_DAYS_MIN || days > ESKIZ_DAYS_MAX) return 'out_of_range';
  return null;
}

/** History query params the server accepts: integers inside the server's bounds. */
export function eskizHistoryParams(days: number, page: number): { days: number; page: number } {
  const clamp = (n: number, lo: number, hi: number, fallback: number) =>
    Number.isFinite(n) ? Math.min(hi, Math.max(lo, Math.trunc(n))) : fallback;
  return {
    days: clamp(days, ESKIZ_DAYS_MIN, ESKIZ_DAYS_MAX, 30),
    page: clamp(page, 1, ESKIZ_PAGE_MAX, 1),
  };
}
