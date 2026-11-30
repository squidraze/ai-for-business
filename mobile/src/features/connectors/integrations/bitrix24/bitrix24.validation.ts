/**
 * Input rules for Bitrix24, mirroring the backend (backend/app/integrations/bitrix24/schemas.py):
 * same limits, same field codes (`validation.<code>` in the translations).
 *
 * The webhook check is the static half of the server's SSRF guard (https, a public domain name,
 * path exactly /rest/<id>/<token>/). The server also resolves the host, so a URL that passes here
 * can still come back as `bitrix24_invalid_webhook`.
 */

/** Longest search string the backend accepts (`q`). */
export const SEARCH_MAX = 100;
/** Longest timeline comment the backend accepts. */
export const COMMENT_MAX = 10_000;
/** Longest webhook address the backend accepts. */
export const WEBHOOK_MAX = 2048;

export type BitrixFieldCode = 'required' | 'too_long' | 'control_chars' | 'bitrix24_invalid_webhook';

export type FieldCheck = { value: string; error: BitrixFieldCode | null };

// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
// eslint-disable-next-line no-control-regex
const CONTROL_GLOBAL_RE = /[\u0000-\u001f\u007f]/g;
// keeps \t \n \r: comments may span lines
// eslint-disable-next-line no-control-regex
const CONTROL_MULTILINE_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;

// the sample call people paste whole: .../rest/1/abc/profile.json?x=1 → .../rest/1/abc/
const METHOD_SUFFIX_RE = /(\/rest\/[0-9]+\/[A-Za-z0-9_-]+)\/[A-Za-z0-9_.]+\.json(\?[^#]*)?$/i;
const SCHEME_RE = /^[a-z][a-z0-9+.-]*:\/\//i;
const URL_RE = /^https:\/\/([^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?$/i;
const HOST_RE = /^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/;
const INTERNAL_SUFFIXES = ['.local', '.localhost', '.internal', '.intranet', '.lan', '.home', '.corp', '.arpa'];
const PATH_RE = /^\/rest\/([1-9][0-9]{0,9})\/([A-Za-z0-9_-]{8,64})\/?$/;

const invalid = (value: string): FieldCheck => ({ value, error: 'bitrix24_invalid_webhook' });

/** The webhook as it will be sent (canonical `https://host/rest/<id>/<token>/`) and the first broken rule. */
export function checkWebhook(raw: string | null | undefined): FieldCheck {
  let value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (value.length > WEBHOOK_MAX || /\s|\\/.test(value) || CONTROL_RE.test(value)) return invalid(value);
  value = value.replace(METHOD_SUFFIX_RE, '$1/');
  if (!SCHEME_RE.test(value)) value = `https://${value}`;
  const m = URL_RE.exec(value);
  if (!m) return invalid(value); // http://, ftp://, javascript:…
  const [, authority, path, query, fragment] = m;
  if (query || fragment || authority.includes('@')) return invalid(value);
  const portMatch = /:(\d*)$/.exec(authority);
  if (portMatch && portMatch[1] !== '443') return invalid(value);
  const host = (portMatch ? authority.slice(0, -portMatch[0].length) : authority).toLowerCase().replace(/\.$/, '');
  if (
    !HOST_RE.test(host) ||
    INTERNAL_SUFFIXES.some((suffix) => host.endsWith(suffix)) ||
    /^[0-9.]+$/.test(host) || // dotted IPv4 (the TLD rule already refuses most, keep it explicit)
    /^(0x[0-9a-f]+\.?)+$/i.test(host)
  ) {
    return invalid(value);
  }
  const p = PATH_RE.exec(path);
  if (!p) return invalid(value);
  return { value: `https://${host}/rest/${p[1]}/${p[2]}/`, error: null };
}

/** A timeline comment: trimmed, 1…COMMENT_MAX characters, line breaks and tabs allowed. */
export function checkComment(raw: string | null | undefined): FieldCheck {
  const value = (raw ?? '').trim();
  if (!value) return { value, error: 'required' };
  if (CONTROL_MULTILINE_RE.test(value)) return { value, error: 'control_chars' };
  if (value.length > COMMENT_MAX) return { value, error: 'too_long' };
  return { value, error: null };
}

/**
 * A search string safe to send: control characters (pasted line breaks, tabs) become spaces,
 * then it is trimmed and cut to `SEARCH_MAX`, so typing never ends in a 422.
 */
export function normalizeSearch(raw: string | null | undefined): string {
  return (raw ?? '').replace(CONTROL_GLOBAL_RE, ' ').trim().slice(0, SEARCH_MAX).trim();
}

/** A deal / lead id from a route param: what the backend accepts in `{deal_id}`. */
export function isBitrixId(raw: string | null | undefined): boolean {
  return /^[1-9][0-9]{0,17}$/.test(raw ?? '');
}
