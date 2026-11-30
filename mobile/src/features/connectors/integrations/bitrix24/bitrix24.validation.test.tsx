import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import i18n from '@/lib/i18n';
import { httpError, mockApi } from '@/test/apiMock';
import { renderWithClient } from '@/test/render';

import {
  checkComment,
  checkWebhook,
  COMMENT_MAX,
  isBitrixId,
  normalizeSearch,
  SEARCH_MAX,
} from './bitrix24.validation';
import { Bitrix24ConnectorCard } from './components/Bitrix24ConnectorCard';

const WEBHOOK = 'https://acme.bitrix24.ru/rest/7/secrettoken123/';
const t = (key: string) => i18n.t(key);

describe('checkWebhook (mirrors schemas.parse_webhook)', () => {
  it.each([
    [WEBHOOK, WEBHOOK],
    ['https://acme.bitrix24.ru/rest/7/secrettoken123', WEBHOOK],
    [`  ${WEBHOOK}  `, WEBHOOK],
    ['acme.bitrix24.ru/rest/7/secrettoken123/', WEBHOOK],
    [`${WEBHOOK}profile.json`, WEBHOOK],
    [`${WEBHOOK}crm.deal.list.json?start=0`, WEBHOOK],
    ['https://ACME.Bitrix24.ru:443/rest/7/secrettoken123/', WEBHOOK],
    ['https://crm.example.uz/rest/1/a_b-C9xyz/', 'https://crm.example.uz/rest/1/a_b-C9xyz/'],
    [`https://acme.bitrix24.kz/rest/1/${'a'.repeat(64)}/`, `https://acme.bitrix24.kz/rest/1/${'a'.repeat(64)}/`],
  ])('accepts %p', (raw, value) => {
    expect(checkWebhook(raw)).toEqual({ value, error: null });
  });

  it.each([
    ['', 'required'],
    ['   ', 'required'],
    [null, 'required'],
    [undefined, 'required'],
    ['http://localhost/rest/1/x/', 'bitrix24_invalid_webhook'],
    ['https://localhost/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['http://acme.bitrix24.ru/rest/7/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['ftp://acme.bitrix24.ru/rest/7/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://127.0.0.1/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://[::1]/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://2130706433/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://portal.local/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://acme.bitrix24.ru:8443/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://u:p@acme.bitrix24.ru/rest/1/secrettoken123/', 'bitrix24_invalid_webhook'],
    [`${WEBHOOK}?x=1`, 'bitrix24_invalid_webhook'],
    [`${WEBHOOK}#x`, 'bitrix24_invalid_webhook'],
    ['https://example.uz/bitrix/rest/12/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://acme.bitrix24.ru/rest/1/short/', 'bitrix24_invalid_webhook'],
    [`https://acme.bitrix24.ru/rest/1/${'a'.repeat(65)}/`, 'bitrix24_invalid_webhook'],
    ['https://acme.bitrix24.ru/rest/0/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://acme.bitrix24.ru/rest/abc/secrettoken123/', 'bitrix24_invalid_webhook'],
    ['https://acme.bitrix24.ru/rest/1/secret token/', 'bitrix24_invalid_webhook'],
    ['https://acme.bitrix24.ru/rest/1/secret%2e%2e/', 'bitrix24_invalid_webhook'],
    [`${WEBHOOK}extra/`, 'bitrix24_invalid_webhook'],
    ['javascript:alert(1)', 'bitrix24_invalid_webhook'],
    [`https://acme.bitrix24.ru/rest/1/secret\u0000token/`, 'bitrix24_invalid_webhook'],
  ])('rejects %p as %s', (raw, error) => {
    expect(checkWebhook(raw as string).error).toBe(error);
  });
});

describe('checkComment (mirrors CommentIn.text)', () => {
  it.each([
    ['', 'required'],
    ['  \n ', 'required'],
    ['x'.repeat(COMMENT_MAX + 1), 'too_long'],
    ['hi\u0000', 'control_chars'],
    ['bell\u0007', 'control_chars'],
  ])('rejects %p as %s', (raw, error) => {
    expect(checkComment(raw).error).toBe(error);
  });

  it('trims and allows line breaks, tabs and the exact limit', () => {
    expect(checkComment('  a\n\tb  ')).toEqual({ value: 'a\n\tb', error: null });
    expect(checkComment('x'.repeat(COMMENT_MAX)).error).toBeNull();
  });
});

describe('normalizeSearch (fits the backend `q`)', () => {
  it.each([
    ['', ''],
    [null, ''],
    ['  chairs  ', 'chairs'],
    ['ch\nai\trs', 'ch ai rs'],
    ['a\u0000b', 'a b'],
    ['x'.repeat(SEARCH_MAX + 50), 'x'.repeat(SEARCH_MAX)],
  ])('%p → %p', (raw, expected) => {
    expect(normalizeSearch(raw as string)).toBe(expected);
  });
});

describe('isBitrixId', () => {
  it.each([['1', true], ['42', true], ['9'.repeat(18), true], ['0', false], ['-1', false], ['1?x=1', false],
    ['../1', false], ['', false], [undefined, false], ['9'.repeat(19), false]])('%p → %p', (raw, ok) => {
    expect(isBitrixId(raw as string)).toBe(ok);
  });
});

describe('Bitrix24ConnectorCard webhook field', () => {
  const api = mockApi();
  let alert: jest.SpyInstance;
  beforeEach(() => {
    alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  });
  afterEach(() => alert.mockRestore());

  const input = () => screen.getByPlaceholderText(t('bitrix.card.webhookPlaceholder'));
  const connect = () => screen.getByRole('button', { name: t('connectors.connect') });

  it('keeps Connect disabled and shows the rule while the address is unsafe', async () => {
    await renderWithClient(<Bitrix24ConnectorCard status={undefined} />);
    expect(connect()).toBeDisabled();
    expect(screen.queryByRole('alert')).toBeNull(); // untouched: no error yet
    await fireEvent.changeText(input(), 'http://localhost/rest/1/x/');
    expect(connect()).toBeDisabled();
    expect(screen.getByRole('alert')).toBeOnTheScreen();
    await fireEvent(input(), 'submitEditing');
    expect(api.post).not.toHaveBeenCalled();
    await fireEvent.changeText(input(), WEBHOOK);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connect()).toBeEnabled();
  });

  it('sends the canonical webhook', async () => {
    api.postData({ status: 'ok', account: {} });
    await renderWithClient(<Bitrix24ConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), ` ${WEBHOOK}profile.json `);
    await fireEvent.press(connect());
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/v1/connectors/bitrix24/connect', { webhook_url: WEBHOOK }),
    );
  });

  it.each([
    [422, { code: 'validation_error', field: 'webhook_url', fields: { webhook_url: 'bitrix24_invalid_webhook' } }],
    [400, { code: 'bitrix24_invalid_webhook', field: 'webhook_url', message: 'This address points to a private network' }],
  ])('shows a server %s webhook error under the field, not in an alert, until edited', async (status, detail) => {
    api.post.mockRejectedValueOnce(httpError(status, { detail }));
    await renderWithClient(<Bitrix24ConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), WEBHOOK);
    await fireEvent.press(connect());
    await waitFor(() => expect(screen.getByRole('alert')).toBeOnTheScreen());
    expect(alert).not.toHaveBeenCalled();
    expect(connect()).toBeDisabled();
    await fireEvent.changeText(input(), WEBHOOK.replace('7', '8'));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connect()).toBeEnabled();
  });

  it('other connect errors still go to an alert', async () => {
    api.post.mockRejectedValueOnce(httpError(502, { detail: { code: 'bitrix24_unavailable', message: 'down' } }));
    await renderWithClient(<Bitrix24ConnectorCard status={undefined} />);
    await fireEvent.changeText(input(), WEBHOOK);
    await fireEvent.press(connect());
    await waitFor(() => expect(alert).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
