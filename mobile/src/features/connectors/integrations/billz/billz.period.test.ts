import { PERIOD_KEYS, periodRange } from './billz.period';

describe('periodRange', () => {
  const now = new Date(2025, 5, 18, 23, 30); // 18 Jun 2025, late evening local time

  it('lists the three periods in order', () => {
    expect(PERIOD_KEYS).toEqual(['today', 'week', 'month']);
  });

  it('today is a single local day', () => {
    expect(periodRange('today', now)).toEqual({ start_date: '2025-06-18', end_date: '2025-06-18' });
  });

  it('week is the last 7 days including today', () => {
    expect(periodRange('week', now)).toEqual({ start_date: '2025-06-12', end_date: '2025-06-18' });
  });

  it('month is the last 30 days including today', () => {
    expect(periodRange('month', now)).toEqual({ start_date: '2025-05-20', end_date: '2025-06-18' });
  });

  it('crosses month and year boundaries', () => {
    expect(periodRange('week', new Date(2025, 0, 3, 10))).toEqual({ start_date: '2024-12-28', end_date: '2025-01-03' });
    expect(periodRange('month', new Date(2024, 2, 1, 10))).toEqual({ start_date: '2024-02-01', end_date: '2024-03-01' });
  });

  it('pads month and day', () => {
    expect(periodRange('today', new Date(2025, 0, 5, 9))).toEqual({ start_date: '2025-01-05', end_date: '2025-01-05' });
  });

  it('does not mutate the passed date', () => {
    const date = new Date(2025, 5, 18, 12);
    const copy = date.getTime();
    periodRange('month', date);
    expect(date.getTime()).toBe(copy);
  });
});
