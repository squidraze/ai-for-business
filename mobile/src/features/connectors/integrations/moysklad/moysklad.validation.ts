/**
 * Input rules for МойСклад, mirroring the backend (backend/app/integrations/moysklad/schemas.py):
 * same limits, same field codes (`validation.<code>` in the translations).
 */

import {
  hasControlChars,
  isTooLong,
  normalizeSearch as normalizeSearchTo,
  type FieldCheck as SharedFieldCheck,
} from '../../validation';

/** A JSON API token is 40 hex characters; we accept the backend's wider safe charset. */
export const TOKEN_MIN = 20;
export const TOKEN_MAX = 256;
/** Longest search string the backend accepts (`q`). */
export const SEARCH_MAX = 200;

export type MoySkladFieldCode = 'required' | 'too_long' | 'control_chars' | 'moysklad_invalid_token';

export type FieldCheck = SharedFieldCheck<MoySkladFieldCode>;

const TOKEN_RE = /^[A-Za-z0-9._-]+$/;
const BEARER_RE = /^bearer\s+/i;

/** The token as it will be sent (trimmed, without a pasted `Bearer ` prefix) and the first broken rule. */
export function checkToken(raw: string | null | undefined): FieldCheck {
  let value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (hasControlChars(value)) return { value, error: 'control_chars' };
  value = value.replace(BEARER_RE, '').trim();
  if (value.length < TOKEN_MIN || isTooLong(value, TOKEN_MAX) || !TOKEN_RE.test(value)) {
    return { value, error: 'moysklad_invalid_token' };
  }
  return { value, error: null };
}

/** The shared search normalisation, cut to the backend's `SEARCH_MAX`. */
export function normalizeSearch(raw: string | null | undefined): string {
  return normalizeSearchTo(raw, SEARCH_MAX);
}
