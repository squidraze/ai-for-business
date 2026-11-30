/**
 * Pure input helpers shared by every integration's `<id>.validation.ts`: control-character
 * classes, search normalisation, length counting and the static public-host check.
 * Integration-specific rules (limits, formats, field codes) stay in the integration.
 */

import type { TFunction } from 'i18next';

/** A checked field: the value as it will be sent and the first broken rule (a `validation.<code>`), or null. */
export type FieldCheck<C extends string = string> = { value: string; error: C | null };

/* eslint-disable no-control-regex */
/** C0 controls and DEL — what most backend schemas reject in one-line fields. */
export const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;
export const CONTROL_CHARS_GLOBAL_RE = /[\u0000-\u001f\u007f]/g;
/** The same, but keeps tab, LF and CR: multi-line text (messages, comments, notes). */
export const TEXT_CONTROL_CHARS_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
/** Unicode category "Cc": C0, DEL and C1 (what `unicodedata.category == "Cc"` refuses on the server). */
export const CC_CHARS_RE = /[\u0000-\u001f\u007f-\u009f]/;
/* eslint-enable no-control-regex */

/** One-line field: has a C0 control character or DEL. */
export function hasControlChars(value: string | null | undefined): boolean {
  return CONTROL_CHARS_RE.test(value ?? '');
}

/** Multi-line text: has a control character other than tab / line breaks. */
export function hasTextControlChars(value: string | null | undefined): boolean {
  return TEXT_CONTROL_CHARS_RE.test(value ?? '');
}

/**
 * Longer than `max` the way the backend counts it for these fields: UTF-16 code units, i.e. JS
 * `.length` (an emoji counts 2).
 */
export function isTooLong(value: string | null | undefined, max: number): boolean {
  return (value ?? '').length > max;
}

/** Size of the string in UTF-8 bytes (for byte limits such as an email body). */
export function utf8Length(value: string): number {
  let bytes = 0;
  for (const ch of value) {
    const cp = ch.codePointAt(0) ?? 0;
    bytes += cp < 0x80 ? 1 : cp < 0x800 ? 2 : cp < 0x10000 ? 3 : 4;
  }
  return bytes;
}

/**
 * A search string safe to send: control characters (pasted line breaks, tabs) become spaces,
 * then it is trimmed and cut to `max`, so typing never ends in a 422. `controlRe` must be global;
 * pass a wider class when the backend rejects more than C0 + DEL.
 */
export function normalizeSearch(
  raw: string | null | undefined,
  max: number,
  controlRe: RegExp = CONTROL_CHARS_GLOBAL_RE,
): string {
  return (raw ?? '').replace(controlRe, ' ').trim().slice(0, max).trim();
}

/** Any `scheme://` prefix (to tell "no scheme typed" from "a wrong scheme"). */
export const SCHEME_RE = /^[a-z][a-z0-9+.-]*:\/\//i;
/** An https URL split into authority, path, query and fragment. */
export const HTTPS_URL_RE = /^https:\/\/([^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?$/i;

const HOST_RE = /^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/;
const INTERNAL_SUFFIXES = ['.local', '.localhost', '.internal', '.intranet', '.lan', '.home', '.corp', '.arpa'];

/**
 * The static half of the server's SSRF guard (app/lib/url_guard.py) for a lower-cased ASCII host
 * without port: a public DNS name, not an IP literal, not an internal suffix. The server also
 * resolves the host, so a name that passes here can still be refused.
 */
export function isPublicHostName(host: string): boolean {
  return !(
    host === 'localhost' ||
    !HOST_RE.test(host) ||
    INTERNAL_SUFFIXES.some((suffix) => host.endsWith(suffix)) ||
    /^[0-9.]+$/.test(host) || // dotted IPv4 (the TLD rule already refuses most, keep it explicit)
    /^(0x[0-9a-f]+\.?)+$/i.test(host)
  );
}

/** A field code as text: `validation.<code>`, or the generic `validation.invalid` for an unknown code. */
export function validationMessage(t: TFunction, code: string | null | undefined): string | null {
  if (!code) return null;
  return t(`validation.${code}`, { defaultValue: t('validation.invalid') });
}
