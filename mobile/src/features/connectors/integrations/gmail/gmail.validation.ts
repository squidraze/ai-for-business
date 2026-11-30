/**
 * Client-side rules of the Gmail screens (compose, reply, search), identical to the
 * backend's (backend/app/integrations/gmail/schemas.py). Each validator returns an
 * error code, translated as `validation.<code>`, or null.
 */

export type GmailFieldCode =
  | 'required'
  | 'invalid'
  | 'invalid_email'
  | 'too_long'
  | 'control_chars'
  | 'gmail_too_many_recipients';

export const GMAIL_EMAIL_MAX = 254;
export const GMAIL_DISPLAY_NAME_MAX = 100;
export const GMAIL_RECIPIENTS_MAX = 50; // to + cc + bcc together, after de-duplication
export const GMAIL_ADDRESS_FIELD_MAX = 10_000;
export const GMAIL_SUBJECT_MAX = 900;
export const GMAIL_BODY_MAX_BYTES = 1_000_000;
export const GMAIL_QUERY_MAX = 500;

// local@domain.tld, no spaces; the server runs a full RFC check on top.
const EMAIL_RE = /^[^\s@<>(),;:"[\]\\]+@[^\s@<>(),;:"[\]\\.]+(\.[^\s@<>(),;:"[\]\\.]+)+$/;
// "Name <addr>" or "<addr>"
const NAMED_RE = /^(.*?)\s*<([^<>]*)>$/;
// C0 controls, DEL..C1 and the Unicode line/paragraph separators (header injection).
const LINE_SEPARATORS = String.fromCharCode(0x2028, 0x2029);
// eslint-disable-next-line no-control-regex
const CONTROL_RE = new RegExp(`[\\u0000-\\u001f\\u007f-\\u009f${LINE_SEPARATORS}]`);
// Body text keeps tabs and line breaks.
// eslint-disable-next-line no-control-regex
const BODY_CONTROL_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;

export type ParsedRecipients = { addresses: string[]; error: GmailFieldCode | null };

/** Split on commas/semicolons outside double quotes ("Doe, J" <j@x.com> stays whole). */
function splitList(value: string): string[] {
  const out: string[] = [];
  let cur = '';
  let quoted = false;
  for (const ch of value) {
    if (ch === '"') quoted = !quoted;
    if (!quoted && (ch === ',' || ch === ';')) {
      out.push(cur);
      cur = '';
    } else {
      cur += ch;
    }
  }
  out.push(cur);
  return out.map((s) => s.trim()).filter(Boolean);
}

function bareAddress(item: string): { name: string; addr: string } {
  const m = NAMED_RE.exec(item);
  if (!m) return { name: '', addr: item.trim() };
  return { name: (m[1] ?? '').trim().replace(/^"(.*)"$/, '$1'), addr: (m[2] ?? '').trim() };
}

/** A typed To / Cc / Bcc field → de-duplicated addresses (as typed) or the first error. */
export function parseGmailRecipients(value: string): ParsedRecipients {
  const text = value ?? '';
  if (text.length > GMAIL_ADDRESS_FIELD_MAX) return { addresses: [], error: 'too_long' };
  if (CONTROL_RE.test(text)) return { addresses: [], error: 'control_chars' };
  const addresses: string[] = [];
  const seen = new Set<string>();
  for (const item of splitList(text)) {
    const { name, addr } = bareAddress(item);
    if (!addr || addr.length > GMAIL_EMAIL_MAX || !EMAIL_RE.test(addr)) {
      return { addresses: [], error: 'invalid_email' };
    }
    if (name.length > GMAIL_DISPLAY_NAME_MAX) return { addresses: [], error: 'too_long' };
    const key = addr.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    addresses.push(item);
  }
  if (addresses.length > GMAIL_RECIPIENTS_MAX) return { addresses: [], error: 'gmail_too_many_recipients' };
  return { addresses, error: null };
}

export function validateGmailTo(value: string): GmailFieldCode | null {
  const { addresses, error } = parseGmailRecipients(value);
  if (error) return error;
  return addresses.length ? null : 'required';
}

/** Cc / Bcc: optional. */
export function validateGmailCopies(value: string): GmailFieldCode | null {
  return parseGmailRecipients(value).error;
}

/** One line: CR/LF would inject headers. Empty is allowed. */
export function validateGmailSubject(value: string): GmailFieldCode | null {
  const subject = value ?? '';
  if (CONTROL_RE.test(subject)) return 'control_chars';
  if (subject.trim().length > GMAIL_SUBJECT_MAX) return 'too_long';
  return null;
}

function utf8Length(value: string): number {
  let bytes = 0;
  for (const ch of value) {
    const cp = ch.codePointAt(0) ?? 0;
    bytes += cp < 0x80 ? 1 : cp < 0x800 ? 2 : cp < 0x10000 ? 3 : 4;
  }
  return bytes;
}

/** Email / reply text: not blank, line breaks allowed, at most 1 MB of UTF-8. */
export function validateGmailBody(value: string): GmailFieldCode | null {
  const body = value ?? '';
  if (!body.trim()) return 'required';
  if (BODY_CONTROL_RE.test(body)) return 'control_chars';
  if (body.length > GMAIL_BODY_MAX_BYTES || utf8Length(body) > GMAIL_BODY_MAX_BYTES) return 'too_long';
  return null;
}

/** Search box: Gmail query syntax passes through; no control chars, at most 500 chars. */
export function validateGmailQuery(value: string): GmailFieldCode | null {
  const q = value ?? '';
  if (CONTROL_RE.test(q)) return 'control_chars';
  if (q.trim().length > GMAIL_QUERY_MAX) return 'too_long';
  return null;
}

export type GmailComposeValues = { to: string; cc: string; bcc: string; subject: string; body: string };
export type GmailComposeErrors = Record<keyof GmailComposeValues, GmailFieldCode | null>;

export function validateGmailCompose(v: GmailComposeValues): GmailComposeErrors {
  const errors: GmailComposeErrors = {
    to: validateGmailTo(v.to),
    cc: validateGmailCopies(v.cc),
    bcc: validateGmailCopies(v.bcc),
    subject: validateGmailSubject(v.subject),
    body: validateGmailBody(v.body),
  };
  if (!errors.to && !errors.cc && !errors.bcc) {
    // the server counts each address once across the three fields
    const all = new Set(
      [v.to, v.cc, v.bcc].flatMap((f) => parseGmailRecipients(f).addresses).map((a) => bareAddress(a).addr.toLowerCase()),
    );
    if (all.size > GMAIL_RECIPIENTS_MAX) errors.to = 'gmail_too_many_recipients';
  }
  return errors;
}

export function isGmailComposeValid(v: GmailComposeValues): boolean {
  return Object.values(validateGmailCompose(v)).every((e) => !e);
}

/** Server 422 `fields` → the compose form's fields (other keys are ignored). */
export function gmailServerErrors(
  fields: Record<string, string> | null | undefined,
): Partial<Record<keyof GmailComposeValues, string>> {
  const out: Partial<Record<keyof GmailComposeValues, string>> = {};
  for (const key of ['to', 'cc', 'bcc', 'subject', 'body'] as const) {
    const code = fields?.[key];
    if (typeof code === 'string' && code) out[key] = code;
  }
  return out;
}
