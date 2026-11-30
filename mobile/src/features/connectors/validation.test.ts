import i18n from '@/lib/i18n';

import {
  CC_CHARS_RE,
  CONTROL_CHARS_GLOBAL_RE,
  hasControlChars,
  hasTextControlChars,
  HTTPS_URL_RE,
  isPublicHostName,
  isTooLong,
  normalizeSearch,
  SCHEME_RE,
  utf8Length,
  validationMessage,
} from './validation';

describe('hasControlChars (one-line fields)', () => {
  it.each(['a\u0000b', 'a\tb', 'a\nb', 'a\rb', 'a\u001fb', 'a\u007fb'])('flags %j', (value) => {
    expect(hasControlChars(value)).toBe(true);
  });

  it.each(['', 'plain text', 'Привет', 'a b', 'emoji 🙂', 'a\u0080b'])('accepts %j', (value) => {
    expect(hasControlChars(value)).toBe(false);
  });

  it('treats null / undefined as empty', () => {
    expect(hasControlChars(null)).toBe(false);
    expect(hasControlChars(undefined)).toBe(false);
  });
});

describe('hasTextControlChars (multi-line text)', () => {
  it('keeps tab and line breaks', () => {
    expect(hasTextControlChars('line 1\nline 2\r\n\tindented')).toBe(false);
  });

  it.each(['a\u0000b', 'a\u0008b', 'a\u000bb', 'a\u000cb', 'a\u001bb', 'a\u007fb'])('flags %j', (value) => {
    expect(hasTextControlChars(value)).toBe(true);
  });
});

describe('CC_CHARS_RE (unicodedata "Cc")', () => {
  it('covers C0, DEL and C1 only', () => {
    expect(CC_CHARS_RE.test('a\u0085b')).toBe(true);
    expect(CC_CHARS_RE.test('a\u009fb')).toBe(true);
    expect(CC_CHARS_RE.test('a b')).toBe(false);
    expect(CC_CHARS_RE.test('a​b')).toBe(false);
  });
});

describe('isTooLong (counts like JS .length, as the backend does)', () => {
  it('allows exactly max', () => {
    expect(isTooLong('x'.repeat(5), 5)).toBe(false);
    expect(isTooLong('x'.repeat(6), 5)).toBe(true);
  });

  it('counts an astral character as two units', () => {
    expect(isTooLong('🙂🙂', 3)).toBe(true);
    expect(isTooLong('🙂', 2)).toBe(false);
  });

  it('treats null as empty', () => {
    expect(isTooLong(null, 0)).toBe(false);
  });
});

describe('utf8Length', () => {
  it.each([
    ['', 0],
    ['abc', 3],
    ['é', 2],
    ['Я', 2],
    ['€', 3],
    ['🙂', 4],
  ])('%j is %i bytes', (value, bytes) => {
    expect(utf8Length(value)).toBe(bytes);
  });
});

describe('normalizeSearch', () => {
  it('turns each control character into a space, trims and cuts to max', () => {
    expect(normalizeSearch('  a\tb\n\nc  ', 100)).toBe('a b  c');
    expect(normalizeSearch('abcdef', 3)).toBe('abc');
  });

  it('trims again after the cut', () => {
    expect(normalizeSearch('ab cd', 3)).toBe('ab');
  });

  it('never returns more than max characters', () => {
    expect(normalizeSearch('x'.repeat(500), 100)).toHaveLength(100);
  });

  it('handles null / undefined', () => {
    expect(normalizeSearch(null, 10)).toBe('');
    expect(normalizeSearch(undefined, 10)).toBe('');
  });

  it('takes a wider (global) control class', () => {
    expect(normalizeSearch('a​b', 10)).toBe('a​b');
    expect(normalizeSearch('a​b', 10, /[​]/g)).toBe('a b');
    expect(normalizeSearch('a\n\n\nb', 10, /[\n]+/g)).toBe('a b');
  });

  it('is repeatable with the shared global regex (no lastIndex leaks)', () => {
    expect(normalizeSearch('a\nb', 10, CONTROL_CHARS_GLOBAL_RE)).toBe('a b');
    expect(normalizeSearch('a\nb', 10, CONTROL_CHARS_GLOBAL_RE)).toBe('a b');
  });
});

describe('SCHEME_RE / HTTPS_URL_RE', () => {
  it('detects a typed scheme', () => {
    expect(SCHEME_RE.test('https://x.ru')).toBe(true);
    expect(SCHEME_RE.test('ftp://x.ru')).toBe(true);
    expect(SCHEME_RE.test('x.ru/path')).toBe(false);
  });

  it('splits an https URL', () => {
    const m = HTTPS_URL_RE.exec('https://a.example.com:443/rest/1/x?q=1#top');
    expect(m?.slice(1)).toEqual(['a.example.com:443', '/rest/1/x', '?q=1', '#top']);
    expect(HTTPS_URL_RE.test('http://a.example.com')).toBe(false);
  });
});

describe('isPublicHostName', () => {
  it.each(['example.com', 'my.bitrix24.ru', 'shop.retailcrm.ru', 'xn--80ak6aa92e.com'])('accepts %s', (host) => {
    expect(isPublicHostName(host)).toBe(true);
  });

  it.each([
    'localhost',
    'intranet',
    'portal.local',
    'box.internal',
    'router.lan',
    'x.corp',
    '1.1.1.1',
    '127.0.0.1',
    '0x7f.0x0.0x0.0x1',
    'a..com',
    '-bad.com',
  ])('refuses %s', (host) => {
    expect(isPublicHostName(host)).toBe(false);
  });
});

describe('validationMessage', () => {
  const t = i18n.t.bind(i18n);

  it('is null without a code', () => {
    expect(validationMessage(t, null)).toBeNull();
    expect(validationMessage(t, undefined)).toBeNull();
    expect(validationMessage(t, '')).toBeNull();
  });

  it('translates a known code', () => {
    expect(validationMessage(t, 'required')).toBe(t('validation.required'));
  });

  it('falls back to the generic message for an unknown code', () => {
    expect(validationMessage(t, 'no_such_code_anywhere')).toBe(t('validation.invalid'));
  });
});
