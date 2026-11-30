import {
  clampPreviewRows,
  isValidPageToken,
  isValidSheetName,
  isValidSpreadsheetId,
  normalizeSearch,
  PAGE_TOKEN_MAX,
  SEARCH_MAX,
  SHEET_TITLE_MAX,
} from './google_sheets.validation';

describe('isValidSpreadsheetId', () => {
  it.each(['a'.repeat(20), 'Z'.repeat(100), '1AbCdEfGhIjKlMnOpQrStUvWxYz-0123456789_ab', '  ' + 'a'.repeat(20) + ' '])(
    'accepts %s',
    (id) => expect(isValidSpreadsheetId(id)).toBe(true),
  );

  it.each([
    '',
    'a'.repeat(19),
    'a'.repeat(101),
    '../../drive/v3/files',
    '1AbCdEfGhIjKlMnOpQrSt?x=1',
    '1AbCdEfGhIjKlMnOpQrSt Uv',
    '1AbCdEfGhIjKlMnOpQrSt%2F',
    null,
    undefined,
  ])('rejects %s', (id) => expect(isValidSpreadsheetId(id)).toBe(false));
});

describe('isValidSheetName', () => {
  it('accepts names of existing tabs, symbols included', () => {
    expect(isValidSheetName('Sales 2026')).toBe(true);
    expect(isValidSheetName('Q1/Q2 [old]')).toBe(true);
    expect(isValidSheetName('x'.repeat(SHEET_TITLE_MAX))).toBe(true);
  });

  it.each(['', '   ', 'x'.repeat(SHEET_TITLE_MAX + 1), 'a\u0000b', 'line\nbreak', null, undefined])(
    'rejects %j',
    (name) => expect(isValidSheetName(name)).toBe(false),
  );
});

describe('isValidPageToken', () => {
  it('accepts a Drive-like token', () => expect(isValidPageToken('~!!~AI9FV7Q-x_y/z+=')).toBe(true));
  it.each(['', 'a b', 'tök', 't'.repeat(PAGE_TOKEN_MAX + 1), null, undefined])('rejects %j', (token) =>
    expect(isValidPageToken(token)).toBe(false),
  );
});

describe('clampPreviewRows', () => {
  it.each([
    [50, 50],
    [0, 1],
    [-3, 1],
    [500, 200],
    [12.7, 12],
    [Number.NaN, 1],
  ])('%p -> %p', (given, expected) => expect(clampPreviewRows(given)).toBe(expected));
});

describe('normalizeSearch', () => {
  it('trims, replaces control characters and cuts to the backend limit', () => {
    expect(normalizeSearch('  Sales\n2026\t ')).toBe('Sales 2026');
    expect(normalizeSearch('x'.repeat(SEARCH_MAX + 50))).toHaveLength(SEARCH_MAX);
    expect(normalizeSearch(null)).toBe('');
    expect(normalizeSearch('\u0000')).toBe('');
  });
});
