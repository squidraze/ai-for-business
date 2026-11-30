import {
  displayFrom,
  formatMoney,
  formatPhone,
  fullDate,
  initials,
  joinParts,
  relativeTime,
  timeOfDay,
} from './format';

// The helpers format with the device locale (`undefined`), so expectations that
// depend on it are built with the same Intl call instead of a hard-coded string.
const GARBAGE: unknown[] = [null, undefined, '', 'not a date', '2024-13-45T99:99', {}, [], NaN];

describe('relativeTime', () => {
  const NOW = new Date(2025, 5, 18, 15, 30, 0); // Wed 18 Jun 2025, 15:30 local

  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(NOW);
  });
  afterEach(() => jest.useRealTimers());

  const ago = (ms: number) => new Date(NOW.getTime() - ms).toISOString();

  it.each(GARBAGE)('returns "" for %p', (value) => {
    expect(relativeTime(value as string)).toBe('');
  });

  it('says "now" under a minute, and for dates slightly in the future', () => {
    expect(relativeTime(ago(0))).toBe('now');
    expect(relativeTime(ago(59_000))).toBe('now');
    expect(relativeTime(ago(-5 * 60_000))).toBe('now');
  });

  it('counts minutes under an hour', () => {
    expect(relativeTime(ago(60_000))).toBe('1m');
    expect(relativeTime(ago(5 * 60_000))).toBe('5m');
    expect(relativeTime(ago(59 * 60_000))).toBe('59m');
  });

  it('shows the time of day earlier today', () => {
    const date = new Date(2025, 5, 18, 9, 5);
    expect(relativeTime(date.toISOString())).toBe(
      date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }),
    );
  });

  it('says "Yesterday" for any time yesterday', () => {
    expect(relativeTime(new Date(2025, 5, 17, 23, 59).toISOString())).toBe('Yesterday');
    expect(relativeTime(new Date(2025, 5, 17, 0, 1).toISOString())).toBe('Yesterday');
  });

  it('shows the weekday within the last 6 days', () => {
    const date = new Date(2025, 5, 14, 12, 0);
    expect(relativeTime(date.toISOString())).toBe(date.toLocaleDateString(undefined, { weekday: 'short' }));
  });

  it('shows month and day earlier this year, and the year for older dates', () => {
    const thisYear = new Date(2025, 0, 4, 12, 0);
    expect(relativeTime(thisYear.toISOString())).toBe(
      thisYear.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
    );
    const lastYear = new Date(2024, 2, 4, 12, 0);
    const text = relativeTime(lastYear.toISOString());
    expect(text).toBe(lastYear.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }));
    expect(text).toContain('2024');
  });
});

describe('timeOfDay / fullDate', () => {
  it.each(GARBAGE)('return "" for %p', (value) => {
    expect(timeOfDay(value as string)).toBe('');
    expect(fullDate(value as string)).toBe('');
  });

  it('format a valid ISO date', () => {
    const date = new Date(2024, 2, 4, 9, 7);
    expect(timeOfDay(date.toISOString())).toBe(
      date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }),
    );
    const full = fullDate(date.toISOString());
    expect(full).toContain('2024');
    expect(full).not.toBe('');
  });
});

describe('formatMoney', () => {
  it.each([null, undefined, NaN, 'abc', {}])('returns "" for %p', (value) => {
    expect(formatMoney(value as number, 'USD')).toBe('');
  });

  it('formats an ISO currency without decimals for whole amounts', () => {
    const text = formatMoney(12500, 'USD');
    expect(text).toBe(
      (12500).toLocaleString(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }),
    );
    expect(text).toMatch(/12\D?500/);
    expect(text).toContain('$');
  });

  it('keeps up to two decimals for fractional amounts', () => {
    expect(formatMoney(10.5, 'USD')).toBe(
      (10.5).toLocaleString(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 2 }),
    );
  });

  it('appends an unknown currency code instead of throwing', () => {
    const plain = (12500).toLocaleString(undefined, { maximumFractionDigits: 2 });
    expect(formatMoney(12500, 'XYZW')).toBe(`${plain} XYZW`);
  });

  it('formats a plain number without currency, and zero is not empty', () => {
    expect(formatMoney(1234.567)).toBe((1234.567).toLocaleString(undefined, { maximumFractionDigits: 2 }));
    expect(formatMoney(0)).toBe('0');
    expect(formatMoney(0, null)).toBe('0');
  });

  it('accepts a numeric string from the API', () => {
    expect(formatMoney('42' as unknown as number)).toBe('42');
  });
});

describe('initials', () => {
  it.each([null, undefined, '', '   ', 42, {}, []])('falls back to "?" for %p', (value) => {
    expect(initials(value as string)).toBe('?');
  });

  it('takes the first letters of the first and last word, upper-cased', () => {
    expect(initials('jane')).toBe('J');
    expect(initials('Jane Doe')).toBe('JD');
    expect(initials('  jane   maria   doe ')).toBe('JD');
    expect(initials('Шерзод Алиев')).toBe('ША');
  });
});

describe('displayFrom', () => {
  it.each([null, undefined, '', 42, {}])('returns "" for %p', (value) => {
    expect(displayFrom(value as string)).toBe('');
  });

  it('extracts the display name', () => {
    expect(displayFrom('Jane Doe <jane@x.com>')).toBe('Jane Doe');
    expect(displayFrom('"Doe, Jane" <jane@x.com>')).toBe('Doe, Jane');
  });

  it('falls back to the bare address without angle brackets', () => {
    expect(displayFrom('<jane@x.com>')).toBe('jane@x.com');
    expect(displayFrom('jane@x.com')).toBe('jane@x.com');
  });
});

describe('formatPhone', () => {
  it.each([null, undefined, '', '   ', 998901234567, {}, []])('returns "" for %p', (value) => {
    expect(formatPhone(value)).toBe('');
  });

  it('adds a leading + once', () => {
    expect(formatPhone('998901234567')).toBe('+998901234567');
    expect(formatPhone(' +998901234567 ')).toBe('+998901234567');
  });
});

describe('joinParts', () => {
  it('skips empty and non-string parts', () => {
    expect(joinParts(['Jane', null, undefined, '', '  ', 42, {}, 'Doe'])).toBe('Jane Doe');
    expect(joinParts([null, undefined])).toBe('');
    expect(joinParts([])).toBe('');
  });

  it('uses the separator', () => {
    expect(joinParts(['a', 'b', null, 'c'], ' · ')).toBe('a · b · c');
  });
});
