import {
  checkApiKey,
  checkNote,
  checkUrl,
  cleanSearch,
  connectFieldErrors,
  KEY_MAX,
  KEY_MIN,
  NOTE_MAX,
  SEARCH_MAX,
  URL_MAX,
} from './retailcrm.validation';

describe('checkUrl', () => {
  it.each([
    ['shop.retailcrm.ru', 'https://shop.retailcrm.ru'],
    ['  https://shop.retailcrm.ru/  ', 'https://shop.retailcrm.ru'],
    ['https://shop.retailcrm.ru/orders/123/edit?x=1#frag', 'https://shop.retailcrm.ru'],
    ['HTTPS://SHOP.RetailCRM.ru.', 'https://shop.retailcrm.ru'],
    ['https://shop.retailcrm.ru:443', 'https://shop.retailcrm.ru'],
    ['crm.my-shop.uz', 'https://crm.my-shop.uz'],
    ['магазин.рф', 'https://магазин.рф'],
  ])('accepts %s', (raw, value) => {
    expect(checkUrl(raw)).toEqual({ value, error: null });
  });

  it.each(['', '   ', null, undefined])('requires a value (%p)', (raw) => {
    expect(checkUrl(raw).error).toBe('required');
  });

  it('caps the length', () => {
    expect(checkUrl(`https://${'a'.repeat(URL_MAX)}.ru`).error).toBe('too_long');
  });

  it.each([
    'http://shop.retailcrm.ru',
    'ftp://shop.retailcrm.ru',
    'javascript:alert(1)',
    'https://127.0.0.1',
    'https://169.254.169.254',
    'https://[::1]',
    'https://0x7f000001',
    'https://2130706433',
    'https://user@shop.retailcrm.ru',
    'https://u:p@shop.retailcrm.ru',
    'https://shop.retailcrm.ru@evil.example.com',
    'https://shop.retailcrm.ru:8443',
    'https://shop.retailcrm.ru:abc',
    'https://localhost',
    'https://printer.local',
    'https://metadata.google.internal',
    'https://intranet',
    'https://-bad-.example.com',
    'https://exa_mple.com',
    'https://a.b',
    'https://shop retailcrm.ru',
    'https://shop.retailcrm.ru\\@evil.com',
    'https://shop.retailcrm.ru\u0000.evil.com',
  ])('refuses %s', (raw) => {
    expect(checkUrl(raw).error).toBe('retailcrm_invalid_url');
  });
});

describe('checkApiKey', () => {
  it.each(['a'.repeat(KEY_MIN), 'Z9'.repeat(KEY_MAX / 2), 'abc_DEF-123456789'])('accepts %s', (key) => {
    expect(checkApiKey(key)).toEqual({ value: key, error: null });
  });

  it('trims', () => {
    expect(checkApiKey('  abcdefghijklmnop\n').value).toBe('abcdefghijklmnop');
  });

  it.each([
    ['', 'required'],
    ['   ', 'required'],
    ['a'.repeat(KEY_MAX + 1), 'too_long'],
    ['a'.repeat(KEY_MIN - 1), 'retailcrm_invalid_key'],
    ['has space in the key 12345', 'retailcrm_invalid_key'],
    ['ключ1234567890abcdef', 'retailcrm_invalid_key'],
    ['key;DROP TABLE users--x', 'retailcrm_invalid_key'],
  ])('refuses %p with %s', (key, code) => {
    expect(checkApiKey(key).error).toBe(code);
  });
});

describe('checkNote', () => {
  it.each(['a', 'x'.repeat(NOTE_MAX), 'line 1\nline 2\ttab'])('accepts a note of %#', (text) => {
    expect(checkNote(text).error).toBeNull();
  });

  it.each([
    ['', 'required'],
    ['   ', 'required'],
    ['x'.repeat(NOTE_MAX + 1), 'too_long'],
    ['a\u0000b', 'control_chars'],
    ['a\u001bb', 'control_chars'],
  ])('refuses %# with %s', (text, code) => {
    expect(checkNote(text).error).toBe(code);
  });

  it('sends the trimmed text', () => {
    expect(checkNote('  hi  ').value).toBe('hi');
  });
});

describe('cleanSearch', () => {
  it('trims, flattens control characters and caps the length', () => {
    expect(cleanSearch('  Ali\nVali ')).toBe('Ali Vali');
    expect(cleanSearch('x'.repeat(SEARCH_MAX + 50))).toHaveLength(SEARCH_MAX);
    expect(cleanSearch(null)).toBe('');
  });
});

describe('connectFieldErrors', () => {
  it('takes 422 fields', () => {
    expect(
      connectFieldErrors({ code: 'validation_error', fields: { url: 'retailcrm_invalid_url', api_key: 'too_long' } }),
    ).toEqual({ url: 'retailcrm_invalid_url', api_key: 'too_long' });
  });

  it('maps 400 codes about one field', () => {
    expect(connectFieldErrors({ code: 'retailcrm_invalid_url' })).toEqual({ url: 'retailcrm_invalid_url' });
    expect(connectFieldErrors({ code: 'retailcrm_invalid_key' })).toEqual({ api_key: 'retailcrm_invalid_key' });
    expect(connectFieldErrors({ code: 'retailcrm_missing_scopes' })).toEqual({ api_key: 'retailcrm_missing_scopes' });
  });

  it('leaves other errors to the alert', () => {
    expect(connectFieldErrors({ code: 'retailcrm_unavailable', fields: {} })).toEqual({});
  });
});
