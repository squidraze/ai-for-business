/**
 * Client-side rules for Telegram inputs, identical to the backend's
 * (backend/app/integrations/telegram/schemas.py). Each validator returns an
 * error code (translated as `validation.<code>`) or null.
 */

export type TelegramValidationCode =
  | 'required'
  | 'invalid_phone'
  | 'telegram_invalid_code_format'
  | 'telegram_invalid_chat'
  | 'too_long'
  | 'out_of_range'
  | 'control_chars';

export const PHONE_MIN_DIGITS = 7;
export const PHONE_MAX_DIGITS = 15; // E.164
export const PASSWORD_MAX = 256;
/** Telegram's limit for one text message, in UTF-16 units (= JS `length`). */
export const MESSAGE_MAX = 4096;
export const DIALOG_QUERY_MAX = 128;
export const SEARCH_QUERY_MAX = 256;
export const CHAT_TITLE_MAX = 128;

const PHONE_SEPARATORS = /[\s\-().]/g;
const CODE_RE = /^[0-9]{5,6}$/;
const USERNAME_RE = /^@[A-Za-z][A-Za-z0-9_]{3,31}$/;
const NUMERIC_RE = /^-?[0-9]+$/;
const INT64_MIN = BigInt('-9223372036854775808');
const INT64_MAX = BigInt('9223372036854775807');
const SAVED_ALIASES = new Set(['me', 'self', 'saved', 'saved messages']);
// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
// message text keeps tab and line breaks
// eslint-disable-next-line no-control-regex
const TEXT_CONTROL_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
// eslint-disable-next-line no-control-regex
const CONTROL_RE_GLOBAL = /[\u0000-\u001f\u007f]/g;

/** `+998 (90) 123-45-67` → `+998901234567`; what the backend stores. Garbage is returned as typed. */
export function normalizePhone(value: string): string {
  const v = value.replace(PHONE_SEPARATORS, '');
  if (!v) return '';
  const digits = v.startsWith('+') ? v.slice(1) : v;
  return /^[0-9]+$/.test(digits) ? `+${digits}` : v;
}

export function validatePhone(value: string): TelegramValidationCode | null {
  const v = value.replace(PHONE_SEPARATORS, '');
  if (!v) return 'required';
  const digits = v.startsWith('+') ? v.slice(1) : v;
  if (!/^[1-9][0-9]*$/.test(digits)) return 'invalid_phone';
  if (digits.length < PHONE_MIN_DIGITS || digits.length > PHONE_MAX_DIGITS) return 'invalid_phone';
  return null;
}

/** The login code Telegram sends: 5 or 6 digits. */
export function validateLoginCode(value: string): TelegramValidationCode | null {
  const v = value.trim();
  if (!v) return 'required';
  return CODE_RE.test(v) ? null : 'telegram_invalid_code_format';
}

/** 2FA password: not trimmed (spaces may be part of it), 1..256, no NUL. */
export function validatePassword(value: string): TelegramValidationCode | null {
  if (!value) return 'required';
  if (value.length > PASSWORD_MAX) return 'too_long';
  if (value.includes('\u0000')) return 'control_chars';
  return null;
}

/** Message text as it will be sent (not trimmed); empty is "nothing to send", not an error. */
export function validateMessageText(value: string): TelegramValidationCode | null {
  if (!value.trim()) return 'required';
  if (value.length > MESSAGE_MAX) return 'too_long';
  if (TEXT_CONTROL_RE.test(value)) return 'control_chars';
  return null;
}

/** Search box: drop control characters and cut to the backend limit, so a request never 422s. */
export function sanitizeQuery(value: string, max: number = DIALOG_QUERY_MAX): string {
  return value.replace(CONTROL_RE_GLOBAL, '').slice(0, max);
}

/** A chat reference: numeric id in int64 range, `@username`, `me`, or a chat title. */
export function validateChat(value: string, { allowTitle = true } = {}): TelegramValidationCode | null {
  const v = value.trim();
  if (!v) return 'required';
  if (NUMERIC_RE.test(v)) {
    const n = BigInt(v);
    return n < INT64_MIN || n > INT64_MAX ? 'out_of_range' : null;
  }
  if (v.startsWith('@')) return USERNAME_RE.test(v) ? null : 'telegram_invalid_chat';
  if (SAVED_ALIASES.has(v.toLowerCase())) return null;
  if (!allowTitle) return 'telegram_invalid_chat';
  if (v.length > CHAT_TITLE_MAX) return 'too_long';
  if (CONTROL_RE.test(v)) return 'control_chars';
  return null;
}
