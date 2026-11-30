/**
 * Input rules for RetailCRM, mirroring the backend (backend/app/integrations/retailcrm/schemas.py):
 * same limits, same field codes (`validation.<code>` in the translations).
 *
 * The address check is the static half of the server's SSRF guard (app/lib/url_guard.py: https, a public
 * domain name, no IP, no user:password, no port). The server also resolves the host, so an address that
 * passes here can still come back as `retailcrm_invalid_url`.
 */

/** Longest system address the backend accepts. */
export const URL_MAX = 300;
/** API key length bounds (letters, digits, `_`, `-`). */
export const KEY_MIN = 16;
export const KEY_MAX = 128;
/** A customer note: 1–2000 characters (the RetailCRM API limit). */
export const NOTE_MAX = 2000;
/** Longest search string (`q`) for orders and customers. */
export const SEARCH_MAX = 255;

export type RetailcrmFieldCode =
  | 'required'
  | 'too_long'
  | 'control_chars'
  | 'retailcrm_invalid_url'
  | 'retailcrm_invalid_key';

export type FieldCheck = { value: string; error: RetailcrmFieldCode | null };

// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
// keeps \t \n \r: notes may span lines
// eslint-disable-next-line no-control-regex
const CONTROL_MULTILINE_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const SCHEME_RE = /^[a-z][a-z0-9+.-]*:\/\//i;
const URL_RE = /^https:\/\/([^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?$/i;
const HOST_RE = /^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/;
const INTERNAL_SUFFIXES = ['.local', '.localhost', '.internal', '.intranet', '.lan', '.home', '.corp', '.arpa'];
const KEY_RE = new RegExp(`^[A-Za-z0-9_-]{${KEY_MIN},${KEY_MAX}}$`);

const badUrl = (value: string): FieldCheck => ({ value, error: 'retailcrm_invalid_url' });

/**
 * The system address as the server will store it (`https://<host>`) and the first broken rule.
 * `name.retailcrm.ru`, `https://name.retailcrm.ru/orders/` → `https://name.retailcrm.ru`.
 */
export function checkUrl(raw: string | null | undefined): FieldCheck {
  let value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (value.length > URL_MAX) return { value, error: 'too_long' };
  if (/\s|\\/.test(value) || CONTROL_RE.test(value)) return badUrl(value);
  if (!SCHEME_RE.test(value)) value = `https://${value}`;
  const m = URL_RE.exec(value);
  if (!m) return badUrl(value); // http://, ftp://, javascript:…
  const authority = m[1];
  if (authority.includes('@') || authority.startsWith('[')) return badUrl(value); // user:pass@, IPv6 literal
  const portMatch = /:([^:]*)$/.exec(authority);
  if (portMatch && portMatch[1] !== '443') return badUrl(value);
  const host = (portMatch ? authority.slice(0, -portMatch[0].length) : authority).toLowerCase().replace(/\.$/, '');
  // a Cyrillic (IDN) domain: the server converts it to punycode and checks it fully
  // eslint-disable-next-line no-control-regex
  if (/[^\u0000-\u007f]/.test(host)) {
    const ok = /^[\p{L}\p{N}-]+(\.[\p{L}\p{N}-]+)+$/u.test(host) && host.length <= 253;
    return ok ? { value: `https://${host}`, error: null } : badUrl(value);
  }
  if (
    host === 'localhost' ||
    !HOST_RE.test(host) ||
    INTERNAL_SUFFIXES.some((suffix) => host.endsWith(suffix)) ||
    /^[0-9.]+$/.test(host) ||
    /^(0x[0-9a-f]+\.?)+$/i.test(host)
  ) {
    return badUrl(value);
  }
  return { value: `https://${host}`, error: null };
}

/** The API key, trimmed. Letters, digits, `_` and `-`, 16–128 characters. */
export function checkApiKey(raw: string | null | undefined): FieldCheck {
  const value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (value.length > KEY_MAX) return { value, error: 'too_long' };
  if (!KEY_RE.test(value)) return { value, error: 'retailcrm_invalid_key' };
  return { value, error: null };
}

/** A customer note, trimmed: 1–2000 characters, line breaks allowed. */
export function checkNote(raw: string | null | undefined): FieldCheck {
  const value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (value.length > NOTE_MAX) return { value, error: 'too_long' };
  if (CONTROL_MULTILINE_RE.test(value)) return { value, error: 'control_chars' };
  return { value, error: null };
}

/** The search string as sent: trimmed, one line, at most SEARCH_MAX characters (never an error). */
export function cleanSearch(raw: string | null | undefined): string {
  // eslint-disable-next-line no-control-regex
  return (raw ?? '').replace(/[\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, SEARCH_MAX).trim();
}

/** Server error → the connect-form field it belongs to (422 `fields`, or a 400 code about that field). */
export function connectFieldErrors(parsed: {
  code: string;
  field?: string | null;
  fields?: Record<string, string>;
}): { url?: string; api_key?: string } {
  const out: { url?: string; api_key?: string } = {};
  const fields = parsed.fields ?? {};
  if (fields.url) out.url = fields.url;
  if (fields.api_key) out.api_key = fields.api_key;
  if (parsed.code === 'retailcrm_invalid_url') out.url = out.url ?? 'retailcrm_invalid_url';
  if (parsed.code === 'retailcrm_invalid_key') out.api_key = out.api_key ?? 'retailcrm_invalid_key';
  if (parsed.code === 'retailcrm_missing_scopes') out.api_key = out.api_key ?? 'retailcrm_missing_scopes';
  return out;
}
