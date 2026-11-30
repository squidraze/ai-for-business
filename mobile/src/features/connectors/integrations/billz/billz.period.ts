export type BillzPeriodKey = 'today' | 'week' | 'month';

export const PERIOD_KEYS: BillzPeriodKey[] = ['today', 'week', 'month'];

function localDay(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Today, the last 7 days or the last 30 days, in the device's calendar. */
export function periodRange(key: BillzPeriodKey, now = new Date()): { start_date: string; end_date: string } {
  const days = key === 'today' ? 1 : key === 'week' ? 7 : 30;
  const start = new Date(now);
  start.setDate(now.getDate() - (days - 1));
  return { start_date: localDay(start), end_date: localDay(now) };
}
