import {
  ESKIZ_EMAIL_MAX,
  ESKIZ_PASSWORD_MAX,
  eskizConnectServerErrors,
  eskizHistoryParams,
  isEskizConnectValid,
  isEskizPeriod,
  normalizeEskizEmail,
  validateEskizDays,
  validateEskizEmail,
  validateEskizPassword,
} from './eskiz.validation';

/** A valid address of exactly `total` characters (labels of at most 63). */
function longEmail(total: number): string {
  const local = 'a'.repeat(64);
  let domain = '';
  let left = total - local.length - 1 - 3;
  const labels: string[] = [];
  while (left > 0) {
    let size = Math.min(63, left);
    if (left - size === 1) size -= 2;
    labels.push('b'.repeat(size));
    left -= size + 1;
  }
  domain = `${labels.join('.')}.uz`;
  return `${local}@${domain}`;
}

describe('validateEskizEmail', () => {
  it.each(['owner@shop.uz', '  owner@shop.uz  ', 'Owner.Name+tag@sub.shop.uz', longEmail(ESKIZ_EMAIL_MAX)])(
    'accepts %p',
    (email) => {
      expect(validateEskizEmail(email)).toBeNull();
    },
  );

  it.each(['', '   '])('requires a value (%p)', (email) => {
    expect(validateEskizEmail(email)).toBe('required');
  });

  it.each([
    'owner',
    'owner@',
    '@shop.uz',
    'owner@shop',
    'own er@shop.uz',
    'owner@@shop.uz',
    'owner@shop..uz',
    'own\u0000er@shop.uz',
    `${'a'.repeat(250)}@x.uz`,
  ])('rejects %p', (email) => {
    expect(validateEskizEmail(email)).toBe('invalid_email');
  });

  it('trims but keeps the case', () => {
    expect(normalizeEskizEmail('  Owner@Shop.uz ')).toBe('Owner@Shop.uz');
  });

  it('the long-email helper really hits the limit', () => {
    expect(longEmail(ESKIZ_EMAIL_MAX)).toHaveLength(ESKIZ_EMAIL_MAX);
  });
});

describe('validateEskizPassword', () => {
  it.each(['x', ' spaces kept ', 'пароль-123', 'p'.repeat(ESKIZ_PASSWORD_MAX)])('accepts %p', (password) => {
    expect(validateEskizPassword(password)).toBeNull();
  });

  it('requires a value', () => {
    expect(validateEskizPassword('')).toBe('required');
  });

  it('caps the length', () => {
    expect(validateEskizPassword('p'.repeat(ESKIZ_PASSWORD_MAX + 1))).toBe('too_long');
  });

  it.each(['pa\u0000ss', 'pa\nss', 'pa\tss', 'pa\u007fss'])('rejects control characters in %p', (password) => {
    expect(validateEskizPassword(password)).toBe('control_chars');
  });
});

describe('connect form', () => {
  it('is valid only when both fields are', () => {
    expect(isEskizConnectValid('owner@shop.uz', 'secret')).toBe(true);
    expect(isEskizConnectValid('owner@shop.uz', '')).toBe(false);
    expect(isEskizConnectValid('owner', 'secret')).toBe(false);
  });

  it('maps server 422 fields onto the form', () => {
    expect(eskizConnectServerErrors({ email: 'invalid_email', token: 'invalid' })).toEqual({
      email: 'invalid_email',
      password: null,
    });
    expect(eskizConnectServerErrors({ password: 'too_long' })).toEqual({ email: null, password: 'too_long' });
    expect(eskizConnectServerErrors(undefined)).toEqual({ email: null, password: null });
    expect(eskizConnectServerErrors({ email: '' })).toEqual({ email: null, password: null });
  });
});

describe('history period', () => {
  it.each(['7', '30', '90'])('%p is a period', (value) => {
    expect(isEskizPeriod(value)).toBe(true);
  });

  it.each(['0', '365', 7, null, undefined, ''])('%p is not', (value) => {
    expect(isEskizPeriod(value)).toBe(false);
  });

  it.each([
    [1, null],
    [366, null],
    [0, 'out_of_range'],
    [367, 'out_of_range'],
    [-5, 'out_of_range'],
    [1.5, 'invalid'],
    [Number.NaN, 'invalid'],
  ])('days %p → %p', (days, code) => {
    expect(validateEskizDays(days)).toBe(code);
  });

  it('keeps query params inside the server bounds', () => {
    expect(eskizHistoryParams(7, 1)).toEqual({ days: 7, page: 1 });
    expect(eskizHistoryParams(0, 0)).toEqual({ days: 1, page: 1 });
    expect(eskizHistoryParams(1000, 5000)).toEqual({ days: 366, page: 1000 });
    expect(eskizHistoryParams(Number.NaN, Number.POSITIVE_INFINITY)).toEqual({ days: 30, page: 1 });
    expect(eskizHistoryParams(7.9, 2.2)).toEqual({ days: 7, page: 2 });
  });
});
