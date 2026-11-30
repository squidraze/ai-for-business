import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { router } from 'expo-router';
import * as WebBrowser from 'expo-web-browser';
import { Alert, type AlertButton } from 'react-native';

import { formatMoney } from '@/lib/format';
import i18n from '@/lib/i18n';
import { httpError, mockApi } from '@/test/apiMock';
import { renderWithClient } from '@/test/render';

import type { ConnectorStatus } from './connectors.api';
import { CONNECTORS_KEY } from './connectors.hooks';
import { CONNECTORS } from './registry';

const api = mockApi();
const t = (key: string, options: Record<string, unknown> = {}) => i18n.t(key, options);

function cardFor(id: string) {
  const definition = CONNECTORS.find((c) => c.id === id);
  if (!definition) throw new Error(`${id} is not in the registry`);
  return definition.Card;
}

async function renderCard(id: string, status: ConnectorStatus | undefined) {
  const Card = cardFor(id);
  const rendered = await renderWithClient(<Card status={status} />);
  const invalidate = jest.spyOn(rendered.queryClient, 'invalidateQueries');
  return { ...rendered, invalidate };
}

const connected = (id: string, account: Record<string, unknown> | null): ConnectorStatus => ({
  id,
  connected: true,
  account,
});

let alert: jest.SpyInstance;
beforeEach(() => {
  alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
});
afterEach(() => alert.mockRestore());

type Case = {
  id: string;
  /** Translation namespace of the card (`<ns>.card.*`). */
  ns: string;
  route: string;
  disconnectPath: string;
  account: Record<string, unknown>;
  shows: () => string[];
};

const CASES: Case[] = [
  {
    id: 'telegram',
    ns: 'telegram',
    route: '/telegram',
    disconnectPath: '/api/v1/connectors/telegram/logout',
    account: { id: 1, first_name: 'Ali', last_name: 'Valiyev', username: 'ali', phone: '998901234567' },
    shows: () => ['Ali Valiyev', '@ali', '+998901234567'],
  },
  {
    id: 'gmail',
    ns: 'gmail',
    route: '/gmail',
    disconnectPath: '/api/v1/connectors/gmail/disconnect',
    account: { email: 'owner@shop.uz' },
    shows: () => ['owner@shop.uz'],
  },
  {
    id: 'google_sheets',
    ns: 'sheets',
    route: '/sheets',
    disconnectPath: '/api/v1/connectors/google_sheets/disconnect',
    account: { email: 'owner@shop.uz' },
    shows: () => ['owner@shop.uz'],
  },
  {
    id: 'bitrix24',
    ns: 'bitrix',
    route: '/bitrix',
    disconnectPath: '/api/v1/connectors/bitrix24/disconnect',
    account: { portal: 'shop.bitrix24.ru', user_name: 'Ali Valiyev', user_id: '1' },
    shows: () => ['shop.bitrix24.ru', 'Ali Valiyev'],
  },
  {
    id: 'retailcrm',
    ns: 'retailcrm',
    route: '/retailcrm',
    disconnectPath: '/api/v1/connectors/retailcrm/disconnect',
    account: { host: 'shop.retailcrm.ru', sites: ['main', 42, 'outlet'] },
    shows: () => ['shop.retailcrm.ru', t('retailcrm.card.stores', { stores: 'main, outlet' })],
  },
  {
    id: 'billz',
    ns: 'billz',
    route: '/billz',
    disconnectPath: '/api/v1/connectors/billz/disconnect',
    account: { company_name: 'Shop LLC', shops_count: 3 },
    shows: () => ['Shop LLC', '3 shops'],
  },
  {
    id: 'moysklad',
    ns: 'moysklad',
    route: '/moysklad',
    disconnectPath: '/api/v1/connectors/moysklad/disconnect',
    account: { organization: 'OOO Shop', user_name: 'Ali', login: 'admin@shop', currency: 'UZS' },
    shows: () => ['OOO Shop', 'Ali', 'admin@shop'],
  },
  {
    id: 'eskiz',
    ns: 'eskiz',
    route: '/eskiz',
    disconnectPath: '/api/v1/connectors/eskiz/disconnect',
    account: { email: 'owner@shop.uz', name: 'Shop', status: 'active', balance: 12000 },
    shows: () => ['owner@shop.uz', 'Shop', t('eskiz.card.balance', { amount: formatMoney(12000, 'UZS') })],
  },
];

describe.each(CASES)('$id card', ({ id, ns, route, disconnectPath, account, shows }) => {
  it.each([
    ['no status row', undefined],
    ['connected: false', { id, connected: false, account: null }],
  ])('not connected (%s): status pill and description, no disconnect', async (_name, status) => {
    await renderCard(id, status as ConnectorStatus | undefined);
    expect(screen.getByText(t('connectors.notConnected'))).toBeOnTheScreen();
    expect(screen.getByText(t(`${ns}.card.description`))).toBeOnTheScreen();
    expect(screen.queryByText(t('connectors.connected'))).not.toBeOnTheScreen();
    expect(screen.queryByRole('button', { name: t('connectors.disconnect') })).not.toBeOnTheScreen();
  });

  it('connected: shows the account and opens the integration', async () => {
    await renderCard(id, connected(id, account));
    expect(screen.getByText(t('connectors.connected'))).toBeOnTheScreen();
    for (const text of shows()) expect(screen.getByText(text)).toBeOnTheScreen();
    expect(screen.queryByText(t(`${ns}.card.description`))).not.toBeOnTheScreen();
    await fireEvent.press(screen.getByRole('button', { name: t(`${ns}.card.open`) }));
    expect(router.push).toHaveBeenCalledWith(route);
  });

  it.each([
    ['null', null],
    ['empty', {}],
    [
      'garbage',
      {
        email: 42,
        username: {},
        phone: [],
        first_name: {},
        portal: 7,
        user_name: { first: 'Ali' },
        host: null,
        sites: 'x',
        company_name: {},
        shops_count: '3',
        organization: [],
        login: {},
        name: {},
        balance: '9',
      },
    ],
  ])('connected with a %s account: does not crash and falls back to the generic title', async (_name, value) => {
    await renderCard(id, connected(id, value as Record<string, unknown> | null));
    expect(screen.getByText(t('connectors.connected'))).toBeOnTheScreen();
    expect(screen.getByText(t(`${ns}.card.account`))).toBeOnTheScreen();
  });

  it('disconnect asks first, then calls the backend and re-reads the status', async () => {
    const { invalidate } = await renderCard(id, connected(id, account));
    await fireEvent.press(screen.getByRole('button', { name: t('connectors.disconnect') }));
    expect(api.post).not.toHaveBeenCalled();
    expect(alert).toHaveBeenCalledTimes(1);
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    expect(buttons.map((b) => b.style)).toEqual(['cancel', 'destructive']);
    buttons[1].onPress?.();
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(disconnectPath));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: CONNECTORS_KEY }));
  });

  it('a failed disconnect is reported in an alert', async () => {
    api.post.mockRejectedValueOnce(httpError(503, { detail: { code: 'internal_error' } }));
    await renderCard(id, connected(id, account));
    await fireEvent.press(screen.getByRole('button', { name: t('connectors.disconnect') }));
    (alert.mock.calls[0][2] as AlertButton[])[1].onPress?.();
    await waitFor(() =>
      expect(alert).toHaveBeenLastCalledWith(t('connectors.disconnectFailed'), t('errors.internal_error')),
    );
  });
});

describe('Telegram card: connect', () => {
  it('opens the sign-in screen', async () => {
    await renderCard('telegram', undefined);
    await fireEvent.press(screen.getByRole('button', { name: t('telegram.card.connect') }));
    expect(router.push).toHaveBeenCalledWith('/telegram/connect');
  });
});

describe.each([
  { id: 'gmail', ns: 'gmail', base: '/api/v1/connectors/gmail', name: 'Gmail' },
  { id: 'google_sheets', ns: 'sheets', base: '/api/v1/connectors/google_sheets', name: 'Google Sheets' },
])('$name card: Google OAuth', ({ id, ns, base, name }) => {
  const openAuthSessionAsync = WebBrowser.openAuthSessionAsync as jest.Mock;

  it('fetches the auth URL, opens it and re-reads the status', async () => {
    api.getData({ url: 'https://accounts.google.com/auth?x=1' });
    const { invalidate } = await renderCard(id, undefined);
    await fireEvent.press(screen.getByRole('button', { name: t(`${ns}.card.connect`) }));
    await waitFor(() =>
      expect(openAuthSessionAsync).toHaveBeenCalledWith('https://accounts.google.com/auth?x=1', 'forbusiness://connectors'),
    );
    expect(api.get).toHaveBeenCalledWith(`${base}/auth-url`);
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: CONNECTORS_KEY }));
  });

  it('shows an alert when the auth URL cannot be fetched', async () => {
    const { AxiosError } = jest.requireActual('axios');
    api.get.mockRejectedValueOnce(new AxiosError('Network Error', 'ERR_NETWORK'));
    await renderCard(id, undefined);
    await fireEvent.press(screen.getByRole('button', { name: t(`${ns}.card.connect`) }));
    await waitFor(() => expect(alert).toHaveBeenCalledWith(name, t('errors.network')));
    expect(openAuthSessionAsync).not.toHaveBeenCalled();
  });
});

describe.each([
  {
    id: 'bitrix24',
    placeholder: 'bitrix.card.webhookPlaceholder',
    path: '/api/v1/connectors/bitrix24/connect',
    field: 'webhook_url',
    value: 'https://shop.bitrix24.ru/rest/1/abcd1234efgh5678/',
    name: 'Bitrix24',
    failed: 'bitrix.card.connectFailed',
  },
  {
    id: 'billz',
    placeholder: 'billz.card.keyPlaceholder',
    path: '/api/v1/connectors/billz/connect',
    field: 'secret_key',
    value: 'sk_live_1234567890',
    name: 'BILLZ',
    failed: 'billz.card.connectFailed',
  },
  {
    id: 'moysklad',
    placeholder: 'moysklad.card.tokenPlaceholder',
    path: '/api/v1/connectors/moysklad/connect',
    field: 'token',
    value: '0cbfc512618efa7d5fa306250bca064c1169b37c',
    name: 'МойСклад',
    failed: 'moysklad.card.connectFailed',
  },
])('$name card: connect with a pasted value', ({ id, placeholder, path, field, value, name, failed }) => {
  const connectButton = () => screen.getByRole('button', { name: t('connectors.connect') });

  it('keeps Connect disabled until something is typed', async () => {
    await renderCard(id, undefined);
    expect(connectButton()).toBeDisabled();
    await fireEvent.changeText(screen.getByPlaceholderText(t(placeholder)), '   ');
    expect(connectButton()).toBeDisabled();
  });

  it('posts the trimmed value, clears the field and re-reads the status', async () => {
    api.postData({ status: 'ok', account: {} });
    const { invalidate } = await renderCard(id, undefined);
    const input = screen.getByPlaceholderText(t(placeholder));
    await fireEvent.changeText(input, `  ${value}  `);
    expect(connectButton()).toBeEnabled();
    await fireEvent.press(connectButton());
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(path, { [field]: value }));
    await waitFor(() => expect(screen.getByPlaceholderText(t(placeholder))).toHaveDisplayValue(''));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: CONNECTORS_KEY });
    expect(alert).not.toHaveBeenCalled();
  });

  it('submits from the keyboard too', async () => {
    await renderCard(id, undefined);
    const input = screen.getByPlaceholderText(t(placeholder));
    await fireEvent.changeText(input, value);
    await fireEvent(input, 'submitEditing');
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(path, { [field]: value }));
  });

  it('shows the backend error by code and keeps the typed value', async () => {
    api.post.mockRejectedValueOnce(httpError(400, { detail: { code: 'billz_invalid_key' } }));
    await renderCard(id, undefined);
    await fireEvent.changeText(screen.getByPlaceholderText(t(placeholder)), value);
    await fireEvent.press(connectButton());
    await waitFor(() => expect(alert).toHaveBeenCalledWith(name, t('errors.billz_invalid_key')));
    expect(screen.getByPlaceholderText(t(placeholder))).toHaveDisplayValue(value);
  });

  it('falls back to the card text for an unknown error', async () => {
    api.post.mockRejectedValueOnce(httpError(400, { detail: { code: 'weird' } }));
    await renderCard(id, undefined);
    await fireEvent.changeText(screen.getByPlaceholderText(t(placeholder)), value);
    await fireEvent.press(connectButton());
    await waitFor(() => expect(alert).toHaveBeenCalledWith(name, t(failed)));
  });
});

describe('RetailCRM card: connect', () => {
  const connectButton = () => screen.getByRole('button', { name: t('connectors.connect') });

  it('needs both the address and the API key', async () => {
    await renderCard('retailcrm', undefined);
    expect(connectButton()).toBeDisabled();
    await fireEvent.changeText(screen.getByLabelText(t('retailcrm.card.urlLabel')), 'https://shop.retailcrm.ru');
    expect(connectButton()).toBeDisabled();
    await fireEvent.changeText(screen.getByLabelText(t('retailcrm.card.keyLabel')), 'testApiKey1234567890');
    expect(connectButton()).toBeEnabled();
  });

  it('posts url and api_key trimmed, then clears both fields', async () => {
    await renderCard('retailcrm', undefined);
    await fireEvent.changeText(screen.getByLabelText(t('retailcrm.card.urlLabel')), ' https://shop.retailcrm.ru ');
    await fireEvent.changeText(screen.getByLabelText(t('retailcrm.card.keyLabel')), ' testApiKey1234567890 ');
    await fireEvent.press(connectButton());
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/v1/connectors/retailcrm/connect', {
        url: 'https://shop.retailcrm.ru',
        api_key: 'testApiKey1234567890',
      }),
    );
    await waitFor(() => expect(screen.getByLabelText(t('retailcrm.card.urlLabel'))).toHaveDisplayValue(''));
    expect(screen.getByLabelText(t('retailcrm.card.keyLabel'))).toHaveDisplayValue('');
  });

  it('alerts on failure', async () => {
    api.post.mockRejectedValueOnce(httpError(400, { detail: {} }));
    await renderCard('retailcrm', undefined);
    await fireEvent.changeText(screen.getByLabelText(t('retailcrm.card.urlLabel')), 'https://shop.retailcrm.ru');
    await fireEvent.changeText(screen.getByLabelText(t('retailcrm.card.keyLabel')), 'testApiKey1234567890');
    await fireEvent.press(connectButton());
    await waitFor(() => expect(alert).toHaveBeenCalledWith('RetailCRM', t('retailcrm.card.connectFailed')));
  });
});

describe('Eskiz card: connect', () => {
  const connectButton = () => screen.getByRole('button', { name: t('connectors.connect') });
  const email = () => screen.getByPlaceholderText(t('eskiz.card.emailPlaceholder'));
  const password = () => screen.getByPlaceholderText(t('eskiz.card.passwordPlaceholder'));

  it('needs both email and password', async () => {
    await renderCard('eskiz', undefined);
    expect(connectButton()).toBeDisabled();
    await fireEvent.changeText(email(), 'owner@shop.uz');
    expect(connectButton()).toBeDisabled();
    await fireEvent.changeText(password(), 'secret');
    expect(connectButton()).toBeEnabled();
  });

  it('trims the email but sends the password exactly as typed', async () => {
    await renderCard('eskiz', undefined);
    await fireEvent.changeText(email(), ' owner@shop.uz ');
    await fireEvent.changeText(password(), ' pass with spaces ');
    await fireEvent.press(connectButton());
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/v1/connectors/eskiz/connect', {
        email: 'owner@shop.uz',
        password: ' pass with spaces ',
      }),
    );
    await waitFor(() => expect(email()).toHaveDisplayValue(''));
    expect(password()).toHaveDisplayValue('');
  });
});

describe('every registered card', () => {
  it.each(CONNECTORS.map((c) => [c.id] as const))('%s renders in both states', async (id) => {
    await renderCard(id, undefined);
    expect(screen.getByText(t('connectors.notConnected'))).toBeOnTheScreen();
    await renderCard(id, connected(id, {}));
    expect(screen.getByText(t('connectors.connected'))).toBeOnTheScreen();
  });
});
