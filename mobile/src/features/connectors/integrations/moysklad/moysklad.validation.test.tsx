import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import i18n from '@/lib/i18n';
import { httpError, mockApi } from '@/test/apiMock';
import { renderWithClient } from '@/test/render';

import { MoySkladConnectorCard } from './components/MoySkladConnectorCard';
import { checkToken, normalizeSearch, SEARCH_MAX, TOKEN_MAX, TOKEN_MIN } from './moysklad.validation';

const HEX40 = '0cbfc512618efa7d5fa306250bca064c1169b37c'; // the docs' example token
const t = (key: string) => i18n.t(key);

describe('checkToken (mirrors schemas.check_token)', () => {
  it.each([
    [HEX40, HEX40],
    [`  ${HEX40}  `, HEX40],
    [`Bearer ${HEX40}`, HEX40],
    [`bearer   ${HEX40}`, HEX40],
    ['a'.repeat(TOKEN_MIN), 'a'.repeat(TOKEN_MIN)],
    ['A-b_c.d' + '9'.repeat(TOKEN_MAX - 7), 'A-b_c.d' + '9'.repeat(TOKEN_MAX - 7)],
  ])('accepts %p', (raw, value) => {
    expect(checkToken(raw)).toEqual({ value, error: null });
  });

  it.each([
    ['', 'required'],
    ['   ', 'required'],
    [null, 'required'],
    [undefined, 'required'],
    ['a'.repeat(TOKEN_MIN - 1), 'moysklad_invalid_token'],
    ['a'.repeat(TOKEN_MAX + 1), 'moysklad_invalid_token'],
    [`${HEX40.slice(0, 20)} ${HEX40.slice(20)}`, 'moysklad_invalid_token'],
    [`${HEX40}/../x`, 'moysklad_invalid_token'],
    ['токен'.repeat(8), 'moysklad_invalid_token'],
    ['Bearer', 'moysklad_invalid_token'],
    [`${HEX40}\u0000`, 'control_chars'],
    [`${HEX40.slice(0, 20)}\n${HEX40.slice(20)}`, 'control_chars'],
  ])('rejects %p as %s', (raw, error) => {
    expect(checkToken(raw as string).error).toBe(error);
  });
});

describe('normalizeSearch (fits the backend `q`)', () => {
  it.each([
    ['', ''],
    [null, ''],
    ['  cola  ', 'cola'],
    ['co;la', 'co;la'], // `;` is escaped by the backend, not here
    ['co\nla\t', 'co la'],
    ['a\u0000b', 'a b'],
    ['x'.repeat(SEARCH_MAX + 50), 'x'.repeat(SEARCH_MAX)],
  ])('%p → %p', (raw, expected) => {
    expect(normalizeSearch(raw as string)).toBe(expected);
  });
});

describe('MoySkladConnectorCard token field', () => {
  const api = mockApi();
  let alert: jest.SpyInstance;
  beforeEach(() => {
    alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  });
  afterEach(() => alert.mockRestore());

  const input = () => screen.getByPlaceholderText(t('moysklad.card.tokenPlaceholder'));
  const connect = () => screen.getByRole('button', { name: t('connectors.connect') });

  it('keeps Connect disabled and shows the rule while the token is malformed', async () => {
    await renderWithClient(<MoySkladConnectorCard status={undefined} />);
    expect(connect()).toBeDisabled();
    expect(screen.queryByRole('alert')).toBeNull(); // untouched: no error yet
    await fireEvent.changeText(input(), 'short');
    expect(connect()).toBeDisabled();
    expect(screen.getByRole('alert')).toBeOnTheScreen();
    await fireEvent(input(), 'submitEditing');
    expect(api.post).not.toHaveBeenCalled();
    await fireEvent.changeText(input(), `Bearer ${HEX40}`);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connect()).toBeEnabled();
  });

  it('sends the token without the Bearer prefix', async () => {
    api.postData({ status: 'ok', account: {} });
    await renderWithClient(<MoySkladConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), ` Bearer ${HEX40} `);
    await fireEvent.press(connect());
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/v1/connectors/moysklad/connect', { token: HEX40 }),
    );
  });

  it('shows a server 422 token code under the field, not in an alert, until edited', async () => {
    api.post.mockRejectedValueOnce(
      httpError(422, {
        detail: { code: 'validation_error', field: 'token', fields: { token: 'moysklad_invalid_token' } },
      }),
    );
    await renderWithClient(<MoySkladConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), HEX40);
    await fireEvent.press(connect());
    await waitFor(() => expect(screen.getByRole('alert')).toBeOnTheScreen());
    expect(alert).not.toHaveBeenCalled();
    expect(connect()).toBeDisabled();
    await fireEvent.changeText(input(), HEX40.replace('0', '1'));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connect()).toBeEnabled();
  });
});
