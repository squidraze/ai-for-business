import { AxiosError, AxiosHeaders, CanceledError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios';
import * as SecureStore from 'expo-secure-store';

import {
  ClientError,
  RETRY_DELAY_MS,
  api,
  apiErrorCode,
  errorCodeMessage,
  errorMessage,
  getToken,
  isAbortError,
  loadToken,
  parseApiError,
  saveToken,
  setOnUnauthorized,
  shouldRetryRequest,
} from './api';
import { API_TIMEOUT_MS, API_URL, COMPANY_ID } from './config';
import i18n from './i18n';

function config(url = '/x'): InternalAxiosRequestConfig {
  return { url, headers: new AxiosHeaders() } as InternalAxiosRequestConfig;
}

/** An axios error with a server response. */
function httpError(status: number, data?: unknown, url = '/x'): AxiosError {
  const cfg = config(url);
  const response = { status, statusText: '', data, headers: {}, config: cfg } as AxiosResponse;
  return new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_RESPONSE', cfg, {}, response);
}

/** An axios error without a response (dropped connection, timeout). */
function noResponseError(code: string, message = 'boom'): AxiosError {
  return new AxiosError(message, code, config(), {});
}

describe('parseApiError', () => {
  it('reads the unified {detail: {code, message, field}} shape and keeps extra keys', () => {
    const parsed = parseApiError(
      httpError(400, {
        detail: { code: 'invalid_code', message: 'Wrong code', field: 'code', attempts_left: 2 },
      }),
    );
    expect(parsed).toEqual({
      status: 400,
      code: 'invalid_code',
      message: 'Wrong code',
      field: 'code',
      fields: {},
      extra: { attempts_left: 2 },
    });
  });

  it('keeps per-field codes of validation_error', () => {
    const parsed = parseApiError(
      httpError(422, { detail: { code: 'validation_error', fields: { email: 'invalid', title: 'too_long' } } }),
    );
    expect(parsed.code).toBe('validation_error');
    expect(parsed.fields).toEqual({ email: 'invalid', title: 'too_long' });
  });

  it('maps a raw FastAPI 422 list to validation_error with field names', () => {
    const parsed = parseApiError(
      httpError(422, {
        detail: [
          { loc: ['body', 'email'], msg: 'field required' },
          { loc: ['body', 'password'], msg: 'too short' },
          { loc: 'garbage' },
        ],
      }),
    );
    expect(parsed).toMatchObject({
      status: 422,
      code: 'validation_error',
      message: 'field required',
      fields: { email: 'invalid', password: 'invalid' },
    });
  });

  it('falls back to internal_error for a 5xx without a code', () => {
    expect(parseApiError(httpError(500, { detail: {} })).code).toBe('internal_error');
    expect(parseApiError(httpError(502, undefined)).code).toBe('internal_error');
    expect(parseApiError(httpError(503, '<html>bad gateway</html>')).code).toBe('internal_error');
  });

  it('handles an old-style string detail', () => {
    expect(parseApiError(httpError(401, { detail: 'Not authenticated' }))).toMatchObject({
      status: 401,
      code: 'unauthorized',
      message: 'Not authenticated',
    });
    expect(parseApiError(httpError(404, { detail: 'Not found' }))).toMatchObject({
      status: 404,
      code: 'unknown',
      message: 'Not found',
    });
  });

  it('ignores non-string code/message/field values', () => {
    const parsed = parseApiError(httpError(400, { detail: { code: 42, message: {}, field: [] } }));
    expect(parsed).toMatchObject({ code: 'unknown', message: null, field: null });
  });

  it('tells a network failure from a timeout', () => {
    expect(parseApiError(noResponseError('ERR_NETWORK', 'Network Error'))).toMatchObject({
      status: null,
      code: 'network',
      message: 'Network Error',
    });
    expect(parseApiError(noResponseError('ECONNABORTED')).code).toBe('timeout');
    expect(parseApiError(noResponseError('ETIMEDOUT')).code).toBe('timeout');
  });

  it('handles client errors, plain errors and garbage', () => {
    expect(parseApiError(new ClientError('google_failed'))).toMatchObject({ code: 'google_failed', status: null });
    expect(parseApiError(new Error('oops'))).toMatchObject({ code: 'unknown', message: 'oops' });
    for (const value of [null, undefined, 'string', 42, {}]) {
      expect(parseApiError(value)).toEqual({
        status: null,
        code: 'unknown',
        message: null,
        field: null,
        fields: {},
        extra: {},
      });
    }
  });

  it('apiErrorCode returns just the code', () => {
    expect(apiErrorCode(httpError(409, { detail: { code: 'telegram_not_connected' } }))).toBe(
      'telegram_not_connected',
    );
  });
});

describe('errorCodeMessage / errorMessage', () => {
  it('translates a known code', () => {
    expect(errorCodeMessage('network')).toBe(i18n.t('errors.network'));
    expect(errorCodeMessage('telegram_not_connected')).toBe("Telegram isn't connected");
  });

  it('returns null for an unknown code', () => {
    expect(errorCodeMessage('definitely_not_a_code')).toBeNull();
  });

  it('interpolates numbers from extra', () => {
    expect(errorCodeMessage('invalid_code', { attempts_left: 2 })).toBe('Wrong code. Attempts left: 2.');
    expect(errorCodeMessage('resend_cooldown', { retry_after: 4.2 })).toBe('You can request a new code in 5 s.');
    expect(errorCodeMessage('schedule_limit_reached', { limit: 3 })).toContain('3');
    // Without the number the plain message is used.
    expect(errorCodeMessage('invalid_code', {})).toBe('Wrong code.');
    expect(errorCodeMessage('invalid_code', { attempts_left: '2' })).toBe('Wrong code.');
  });

  it('picks translated code → server message → fallback → generic', () => {
    expect(errorMessage(noResponseError('ECONNABORTED'))).toBe(i18n.t('errors.timeout'));
    expect(errorMessage(httpError(400, { detail: { code: 'weird_code', message: 'Server says no' } }))).toBe(
      'Server says no',
    );
    expect(errorMessage(httpError(400, { detail: { code: 'weird_code' } }), 'Fallback')).toBe('Fallback');
    expect(errorMessage({})).toBe(i18n.t('errors.generic'));
  });

  it('follows the current language', async () => {
    await i18n.changeLanguage('ru');
    try {
      const ru = errorMessage(noResponseError('ERR_NETWORK'));
      expect(ru).not.toBe('');
      expect(ru).not.toBe("Can't reach the server. Check your internet connection.");
    } finally {
      await i18n.changeLanguage('en');
    }
  });
});

describe('isAbortError', () => {
  it('recognises cancellations', () => {
    expect(isAbortError(new CanceledError())).toBe(true);
    const abort = new Error('aborted');
    abort.name = 'AbortError';
    expect(isAbortError(abort)).toBe(true);
    expect(isAbortError(new Error('x'))).toBe(false);
    expect(isAbortError(null)).toBe(false);
  });
});

describe('shouldRetryRequest', () => {
  it('retries once on a dropped connection or a 502/503', () => {
    expect(shouldRetryRequest(0, noResponseError('ERR_NETWORK'))).toBe(true);
    expect(shouldRetryRequest(0, httpError(502))).toBe(true);
    expect(shouldRetryRequest(0, httpError(503))).toBe(true);
  });

  it('never retries a second time', () => {
    expect(shouldRetryRequest(1, noResponseError('ERR_NETWORK'))).toBe(false);
    expect(shouldRetryRequest(1, httpError(503))).toBe(false);
    expect(shouldRetryRequest(5, httpError(502))).toBe(false);
  });

  it('never retries a timeout', () => {
    expect(shouldRetryRequest(0, noResponseError('ECONNABORTED'))).toBe(false);
    expect(shouldRetryRequest(0, noResponseError('ETIMEDOUT'))).toBe(false);
  });

  it.each([400, 401, 403, 404, 409, 422, 429, 500, 504])('never retries a %i', (status) => {
    expect(shouldRetryRequest(0, httpError(status, { detail: { code: 'x' } }))).toBe(false);
  });

  it('never retries a cancelled request', () => {
    expect(shouldRetryRequest(0, new CanceledError())).toBe(false);
  });

  it('waits a short fixed delay', () => {
    expect(RETRY_DELAY_MS).toBeGreaterThan(0);
    expect(RETRY_DELAY_MS).toBeLessThanOrEqual(2_000);
  });
});

describe('api client', () => {
  const realAdapter = api.defaults.adapter;
  let seen: InternalAxiosRequestConfig[];

  const okAdapter: AxiosAdapter = async (cfg) => {
    seen.push(cfg);
    return { status: 200, statusText: 'OK', data: { ok: true }, headers: {}, config: cfg };
  };

  beforeEach(() => {
    seen = [];
    api.defaults.adapter = okAdapter;
  });

  afterEach(async () => {
    api.defaults.adapter = realAdapter;
    setOnUnauthorized(null);
    await saveToken(null);
  });

  it('uses the configured base URL and a finite timeout', () => {
    expect(api.defaults.baseURL).toBe(API_URL);
    expect(api.defaults.timeout).toBe(API_TIMEOUT_MS);
    expect(api.defaults.timeout).toBeGreaterThan(0);
  });

  it('sends the company, language and bearer headers', async () => {
    await saveToken('tok-123');
    await api.get('/api/v1/connectors');
    const headers = seen[0].headers;
    expect(headers.Authorization).toBe('Bearer tok-123');
    expect(headers['X-Company-ID']).toBe(COMPANY_ID);
    expect(headers['Accept-Language']).toBe('en');
  });

  it('sends no Authorization header when signed out, and keeps an explicit one', async () => {
    await api.get('/a');
    expect(seen[0].headers.Authorization).toBeUndefined();
    await saveToken('tok');
    await api.get('/b', { headers: { Authorization: 'Bearer other' } });
    expect(seen[1].headers.Authorization).toBe('Bearer other');
  });

  it('calls the sign-out handler on a 401 from a protected endpoint', async () => {
    const onUnauthorized = jest.fn();
    setOnUnauthorized(onUnauthorized);
    await saveToken('tok');
    api.defaults.adapter = async (cfg) => Promise.reject(httpError(401, { detail: 'expired' }, cfg.url));
    await expect(api.get('/api/v1/connectors')).rejects.toBeInstanceOf(AxiosError);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    await expect(api.get('/auth/me')).rejects.toBeInstanceOf(AxiosError);
    expect(onUnauthorized).toHaveBeenCalledTimes(2);
  });

  it('does not sign out on a 401 from login/register, or when there is no token', async () => {
    const onUnauthorized = jest.fn();
    setOnUnauthorized(onUnauthorized);
    api.defaults.adapter = async (cfg) => Promise.reject(httpError(401, { detail: 'bad' }, cfg.url));
    await expect(api.get('/api/v1/connectors')).rejects.toBeTruthy();
    await saveToken('tok');
    await expect(api.post('/api/v1/auth/login')).rejects.toBeTruthy();
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it('does not sign out on other errors', async () => {
    const onUnauthorized = jest.fn();
    setOnUnauthorized(onUnauthorized);
    await saveToken('tok');
    api.defaults.adapter = async (cfg) => Promise.reject(httpError(403, {}, cfg.url));
    await expect(api.get('/x')).rejects.toBeTruthy();
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});

describe('token storage', () => {
  it('saves, loads and clears the token in the secure store', async () => {
    await saveToken('abc');
    expect(getToken()).toBe('abc');
    expect(SecureStore.setItemAsync).toHaveBeenCalledWith(expect.any(String), 'abc');
    await expect(loadToken()).resolves.toBe('abc');
    await saveToken(null);
    expect(getToken()).toBeNull();
    await expect(loadToken()).resolves.toBeNull();
  });

  it('keeps working in memory when the secure store fails', async () => {
    (SecureStore.setItemAsync as jest.Mock).mockRejectedValueOnce(new Error('keystore'));
    await expect(saveToken('mem')).resolves.toBeUndefined();
    expect(getToken()).toBe('mem');
    (SecureStore.getItemAsync as jest.Mock).mockRejectedValueOnce(new Error('keystore'));
    await expect(loadToken()).resolves.toBeNull();
  });
});
