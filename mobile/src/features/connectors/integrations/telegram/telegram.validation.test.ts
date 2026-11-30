import {
  CHAT_TITLE_MAX,
  DIALOG_QUERY_MAX,
  MESSAGE_MAX,
  PASSWORD_MAX,
  normalizePhone,
  sanitizeQuery,
  validateChat,
  validateLoginCode,
  validateMessageText,
  validatePassword,
  validatePhone,
} from './telegram.validation';

describe('telegram validation (mirrors backend schemas.py)', () => {
  it.each([
    ['+998901234567', '+998901234567'],
    ['998901234567', '+998901234567'],
    [' +998 (90) 123-45.67 ', '+998901234567'],
    ['', ''],
  ])('normalizePhone(%p) → %p', (raw, out) => {
    expect(normalizePhone(raw)).toBe(out);
  });

  it.each([
    ['+998901234567', null],
    ['+1234567', null],
    ['+123456789012345', null],
    ['', 'required'],
    ['   ', 'required'],
    ['+123456', 'invalid_phone'],
    ['+1234567890123456', 'invalid_phone'],
    ['+0998901234567', 'invalid_phone'],
    ['++998901234567', 'invalid_phone'],
    ['+99890abc4567', 'invalid_phone'],
    ['+', 'invalid_phone'],
  ])('validatePhone(%p) → %p', (raw, code) => {
    expect(validatePhone(raw)).toBe(code);
  });

  it.each([
    ['12345', null],
    ['123456', null],
    [' 54321 ', null],
    ['', 'required'],
    ['1234', 'telegram_invalid_code_format'],
    ['1234567', 'telegram_invalid_code_format'],
    ['12a45', 'telegram_invalid_code_format'],
  ])('validateLoginCode(%p) → %p', (raw, code) => {
    expect(validateLoginCode(raw)).toBe(code);
  });

  it('validatePassword: not trimmed, 1..256, no NUL', () => {
    expect(validatePassword(' pass word ')).toBeNull();
    expect(validatePassword('p'.repeat(PASSWORD_MAX))).toBeNull();
    expect(validatePassword('')).toBe('required');
    expect(validatePassword('p'.repeat(PASSWORD_MAX + 1))).toBe('too_long');
    expect(validatePassword('a\u0000b')).toBe('control_chars');
  });

  it('validateMessageText: up to 4096 UTF-16 units, tabs and newlines allowed', () => {
    expect(validateMessageText('x'.repeat(MESSAGE_MAX))).toBeNull();
    expect(validateMessageText('line 1\nline 2\ttab\r\n')).toBeNull();
    expect(validateMessageText('😀'.repeat(MESSAGE_MAX / 2))).toBeNull();
    expect(validateMessageText('😀'.repeat(MESSAGE_MAX / 2) + 'x')).toBe('too_long');
    expect(validateMessageText('x'.repeat(MESSAGE_MAX + 1))).toBe('too_long');
    expect(validateMessageText('  \n')).toBe('required');
    expect(validateMessageText('hi\u0000')).toBe('control_chars');
    expect(validateMessageText('bell\u0007')).toBe('control_chars');
  });

  it('sanitizeQuery drops control characters and cuts to the limit', () => {
    expect(sanitizeQuery('a\u0000b\u0007c')).toBe('abc');
    expect(sanitizeQuery('x'.repeat(500))).toHaveLength(DIALOG_QUERY_MAX);
    expect(sanitizeQuery('x'.repeat(500), 10)).toHaveLength(10);
  });

  it.each([
    ['5', null],
    ['-1000000000100', null],
    ['9223372036854775807', null],
    ['9223372036854775808', 'out_of_range'],
    ['-9223372036854775809', 'out_of_range'],
    ['1'.repeat(25), 'out_of_range'],
    ['@ali_v', null],
    ['@abcd', null],
    ['@ab', 'telegram_invalid_chat'],
    ['@bad-name', 'telegram_invalid_chat'],
    ['@1abc', 'telegram_invalid_chat'],
    ['me', null],
    ['Saved Messages', null],
    ['Shop team', null],
    ['', 'required'],
    ['t'.repeat(CHAT_TITLE_MAX + 1), 'too_long'],
    ['bad\u0001title', 'control_chars'],
  ])('validateChat(%p) → %p', (raw, code) => {
    expect(validateChat(raw)).toBe(code);
  });

  it('validateChat without titles (avatars)', () => {
    expect(validateChat('5', { allowTitle: false })).toBeNull();
    expect(validateChat('Ali Valiev', { allowTitle: false })).toBe('telegram_invalid_chat');
  });
});
