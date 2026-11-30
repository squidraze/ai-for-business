/**
 * Input rules for МойСклад, mirroring the backend (backend/app/integrations/moysklad/schemas.py):
 * same limits, same field codes (`validation.<code>` in the translations).
 */

/** A JSON API token is 40 hex characters; we accept the backend's wider safe charset. */
export const TOKEN_MIN = 20;
export const TOKEN_MAX = 256;
/** Longest search string the backend accepts (`q`). */
export const SEARCH_MAX = 200;

export type MoySkladFieldCode = 'required' | 'too_long' | 'control_chars' | 'moysklad_invalid_token';

export type FieldCheck = { value: string; error: MoySkladFieldCode | null };

// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
// eslint-disable-next-line no-control-regex
const CONTROL_GLOBAL_RE = /[\u0000-\u001f\u007f]/g;
const TOKEN_RE = /^[A-Za-z0-9._-]+$/;
const BEARER_RE = /^bearer\s+/i;

/** The token as it will be sent (trimmed, without a pasted `Bearer ` prefix) and the first broken rule. */
export function checkToken(raw: string | null | undefined): FieldCheck {
  let value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (CONTROL_RE.test(value)) return { value, error: 'control_chars' };
  value = value.replace(BEARER_RE, '').trim();
  if (value.length < TOKEN_MIN || value.length > TOKEN_MAX || !TOKEN_RE.test(value)) {
    return { value, error: 'moysklad_invalid_token' };
  }
  return { value, error: null };
}

/**
 * A search string safe to send: control characters (pasted line breaks, tabs) become spaces,
 * then it is trimmed and cut to `SEARCH_MAX`, so typing never ends in a 422.
 */
export function normalizeSearch(raw: string | null | undefined): string {
  return (raw ?? '').replace(CONTROL_GLOBAL_RE, ' ').trim().slice(0, SEARCH_MAX).trim();
}
