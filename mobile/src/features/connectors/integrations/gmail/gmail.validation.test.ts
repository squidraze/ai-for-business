import {
  GMAIL_BODY_MAX_BYTES,
  GMAIL_QUERY_MAX,
  GMAIL_SUBJECT_MAX,
  gmailServerErrors,
  isGmailComposeValid,
  parseGmailRecipients,
  validateGmailBody,
  validateGmailCompose,
  validateGmailCopies,
  validateGmailQuery,
  validateGmailSubject,
  validateGmailTo,
} from './gmail.validation';

const many = (n: number, domain = 'x.com') => Array.from({ length: n }, (_, i) => `user${i}@${domain}`).join(', ');

describe('recipients', () => {
  it.each([
    ['a@x.com', ['a@x.com']],
    [' a@x.com ; b@x.com, ', ['a@x.com', 'b@x.com']],
    ['A@x.com, a@X.com', ['A@x.com']],
    ['"Doe, J" <j@x.com>, plain@x.com', ['"Doe, J" <j@x.com>', 'plain@x.com']],
    ['Боб <bob@пример.рф>', ['Боб <bob@пример.рф>']],
    ['<a@x.com>', ['<a@x.com>']],
    ['', []],
    [' , ; ', []],
  ])('parses %j', (value, expected) => {
    expect(parseGmailRecipients(value)).toEqual({ addresses: expected, error: null });
  });

  it.each([
    ['a@', 'invalid_email'],
    ['@x.com', 'invalid_email'],
    ['a@x', 'invalid_email'],
    ['a b@x.com', 'invalid_email'],
    ['a@x.com b@x.com', 'invalid_email'],
    ['a@x.com, oops', 'invalid_email'],
    [`${'x'.repeat(300)}@x.com`, 'invalid_email'],
    ['a@x.com\r\nBcc: evil@x.com', 'control_chars'],
    [`a@x.com${String.fromCharCode(0x2028)}`, 'control_chars'],
    [many(51), 'gmail_too_many_recipients'],
    ['x'.repeat(10_001), 'too_long'],
  ])('rejects %j', (value, code) => {
    expect(parseGmailRecipients(value).error).toBe(code);
  });

  it('requires To but not Cc/Bcc', () => {
    expect(validateGmailTo('   ')).toBe('required');
    expect(validateGmailTo(many(50))).toBeNull();
    expect(validateGmailCopies('')).toBeNull();
    expect(validateGmailCopies('nope')).toBe('invalid_email');
  });
});

describe('subject, body, query', () => {
  it('subject is one line and capped', () => {
    expect(validateGmailSubject('')).toBeNull();
    expect(validateGmailSubject('s'.repeat(GMAIL_SUBJECT_MAX))).toBeNull();
    expect(validateGmailSubject('s'.repeat(GMAIL_SUBJECT_MAX + 1))).toBe('too_long');
    expect(validateGmailSubject('Hi\r\nBcc: evil@x.com')).toBe('control_chars');
    expect(validateGmailSubject('a\tb')).toBe('control_chars');
  });

  it('body is not blank, keeps line breaks, max 1 MB of UTF-8', () => {
    expect(validateGmailBody('Line 1\n\tLine 2\r\n')).toBeNull();
    expect(validateGmailBody(' \n ')).toBe('required');
    expect(validateGmailBody('a\u0000b')).toBe('control_chars');
    expect(validateGmailBody('x'.repeat(GMAIL_BODY_MAX_BYTES))).toBeNull();
    expect(validateGmailBody('x'.repeat(GMAIL_BODY_MAX_BYTES + 1))).toBe('too_long');
    expect(validateGmailBody('я'.repeat(500_001))).toBe('too_long'); // 1 000 002 bytes
  });

  it('query passes Gmail syntax, refuses control chars and long input', () => {
    expect(validateGmailQuery('from:bob "big order" -is:spam (a OR b) newer_than:7d')).toBeNull();
    expect(validateGmailQuery('q'.repeat(GMAIL_QUERY_MAX))).toBeNull();
    expect(validateGmailQuery('q'.repeat(GMAIL_QUERY_MAX + 1))).toBe('too_long');
    expect(validateGmailQuery('a\nb')).toBe('control_chars');
  });
});

describe('compose form', () => {
  const ok = { to: 'a@x.com', cc: '', bcc: '', subject: 'Hi', body: 'Text' };

  it('valid form', () => {
    expect(isGmailComposeValid(ok)).toBe(true);
  });

  it('counts recipients once across To, Cc and Bcc', () => {
    expect(validateGmailCompose({ ...ok, to: many(30), cc: many(30) }).to).toBeNull(); // same people
    expect(validateGmailCompose({ ...ok, to: many(30), cc: many(21, 'y.com') }).to).toBe('gmail_too_many_recipients');
  });

  it('reports each field', () => {
    expect(validateGmailCompose({ to: 'x', cc: 'y', bcc: '', subject: 'a\nb', body: '' })).toEqual({
      to: 'invalid_email',
      cc: 'invalid_email',
      bcc: null,
      subject: 'control_chars',
      body: 'required',
    });
  });

  it('maps server 422 fields', () => {
    expect(gmailServerErrors({ to: 'invalid_email', body: 'too_long', thread_id: 'x' })).toEqual({
      to: 'invalid_email',
      body: 'too_long',
    });
    expect(gmailServerErrors(null)).toEqual({});
  });
});
