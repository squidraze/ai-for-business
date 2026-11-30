import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import i18n from '@/lib/i18n';
import { httpError, mockApi } from '@/test/apiMock';
import { renderWithClient } from '@/test/render';

import { PERIOD_KEYS, periodRange } from './billz.period';
import {
  checkPeriod,
  checkSecretKey,
  isBillzId,
  normalizeSearch,
  RANGE_MAX_DAYS,
  SEARCH_MAX,
  SECRET_MAX,
  SECRET_MIN,
} from './billz.validation';
import { BillzConnectorCard } from './components/BillzConnectorCard';

const KEY = 'billz-secret-key-123';
const UUID = '622c8993-9f82-45ae-a69d-63103d8506d5';
const NUL = String.fromCharCode(0);
const ZWSP = String.fromCharCode(0x200b);
const t = (key: string) => i18n.t(key);

describe('checkSecretKey (mirrors schemas.check_secret)', () => {
  it.each([
    [KEY, KEY],
    [`  ${KEY}\n`, KEY],
    ['a'.repeat(SECRET_MIN), 'a'.repeat(SECRET_MIN)],
    ['x'.repeat(SECRET_MAX), 'x'.repeat(SECRET_MAX)],
    ['Ab0.-_~+/=!@#$%^&*()', 'Ab0.-_~+/=!@#$%^&*()'],
  ])('accepts %p', (raw, value) => {
    expect(checkSecretKey(raw)).toEqual({ value, error: null });
  });

  it.each([
    ['', 'required'],
    ['   ', 'required'],
    [null, 'required'],
    [undefined, 'required'],
    ['k3y!x', 'too_short'],
    ['a'.repeat(SECRET_MAX + 1), 'too_long'],
    ['has space inside', 'billz_invalid_key'],
    ['ключ-ключ-ключ', 'billz_invalid_key'],
    [`tab\tkey12345`, 'control_chars'],
    [`key${NUL}key-key`, 'control_chars'],
    [`key${ZWSP}key-key`, 'control_chars'],
  ])('rejects %p as %s', (raw, error) => {
    expect(checkSecretKey(raw as string).error).toBe(error);
  });
});

describe('normalizeSearch (fits the backend `q`)', () => {
  it.each([
    ['', ''],
    [null, ''],
    ['  cola  ', 'cola'],
    ['co\nla\t', 'co la'],
    [`a${NUL}b`, 'a b'],
    ['я'.repeat(SEARCH_MAX + 50), 'я'.repeat(SEARCH_MAX)],
  ])('%p → %p', (raw, expected) => {
    expect(normalizeSearch(raw as string)).toBe(expected);
  });
});

describe('isBillzId', () => {
  it.each([UUID, UUID.toUpperCase(), '2489E9AD-2EE2-8E00-8EC9-32D5F69181C0'])('accepts %p', (id) => {
    expect(isBillzId(id)).toBe(true);
  });
  it.each(['', 'c1', `${UUID}x`, '../company', `${UUID}/debt`, null, 42])('rejects %p', (id) => {
    expect(isBillzId(id)).toBe(false);
  });
});

describe('checkPeriod (mirrors schemas._Period + report_date)', () => {
  const now = new Date(Date.UTC(2026, 10, 30, 12)); // 30 Nov 2026, Tashkent afternoon

  it('accepts every preset of the sales tab', () => {
    for (const key of PERIOD_KEYS) expect(checkPeriod(periodRange(key, now), now)).toBeNull();
  });

  it(`accepts exactly ${RANGE_MAX_DAYS} days ending tomorrow`, () => {
    expect(checkPeriod({ start_date: '2025-12-01', end_date: '2026-12-01' }, now)).toBeNull();
  });

  it.each([
    [{ start_date: '2026-11-10', end_date: '2026-11-01' }, 'end_date', 'billz_invalid_range'],
    [{ start_date: '2025-11-30', end_date: '2026-12-01' }, 'end_date', 'billz_range_too_long'],
    [{ start_date: '2026-02-30', end_date: '2026-03-01' }, 'start_date', 'invalid_date'],
    [{ start_date: '30.11.2026', end_date: '2026-11-30' }, 'start_date', 'invalid_date'],
    [{ start_date: '1999-12-31', end_date: '2000-01-01' }, 'start_date', 'out_of_range'],
    [{ start_date: '2026-11-30', end_date: '2026-12-02' }, 'end_date', 'out_of_range'],
  ])('rejects %p', (period, field, error) => {
    expect(checkPeriod(period, now)).toEqual({ field, error });
  });
});

describe('BillzConnectorCard key field', () => {
  const api = mockApi();
  let alert: jest.SpyInstance;
  beforeEach(() => {
    alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  });
  afterEach(() => alert.mockRestore());

  const input = () => screen.getByPlaceholderText(t('billz.card.keyPlaceholder'));
  const connect = () => screen.getByRole('button', { name: t('connectors.connect') });

  it('keeps Connect disabled and shows the rule while the key is malformed', async () => {
    await renderWithClient(<BillzConnectorCard status={undefined} />);
    expect(connect()).toBeDisabled();
    expect(screen.queryByRole('alert')).toBeNull(); // untouched: no error yet
    await fireEvent.changeText(input(), 'has space');
    expect(connect()).toBeDisabled();
    expect(screen.getByRole('alert')).toBeOnTheScreen();
    await fireEvent(input(), 'submitEditing');
    expect(api.post).not.toHaveBeenCalled();
    await fireEvent.changeText(input(), KEY);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connect()).toBeEnabled();
  });

  it('sends the trimmed key', async () => {
    api.postData({ status: 'ok', account: {} });
    await renderWithClient(<BillzConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), `  ${KEY}  `);
    await fireEvent.press(connect());
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/v1/connectors/billz/connect', { secret_key: KEY }),
    );
  });

  it('shows a server 422 key code under the field, not in an alert, until edited', async () => {
    api.post.mockRejectedValueOnce(
      httpError(422, {
        detail: { code: 'validation_error', field: 'secret_key', fields: { secret_key: 'billz_invalid_key' } },
      }),
    );
    await renderWithClient(<BillzConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), KEY);
    await fireEvent.press(connect());
    await waitFor(() => expect(screen.getByRole('alert')).toBeOnTheScreen());
    expect(alert).not.toHaveBeenCalled();
    expect(connect()).toBeDisabled();
    await fireEvent.changeText(input(), `${KEY}4`);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connect()).toBeEnabled();
  });

  it('a rejected key (400) still goes to the alert', async () => {
    api.post.mockRejectedValueOnce(httpError(400, { detail: { code: 'billz_invalid_key', message: 'nope' } }));
    await renderWithClient(<BillzConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), KEY);
    await fireEvent.press(connect());
    await waitFor(() => expect(alert).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
