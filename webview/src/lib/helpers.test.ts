import { AxiosError, AxiosHeaders, CanceledError, type InternalAxiosRequestConfig } from 'axios';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { applyLocale, i18n, t } from '@/i18n';
import { formatMessageTimestamp } from '@/ui/chat/messageTime';

import { getErrorMessage, isAbortError } from './api/errors';
import { isVerbose, setVerbose, verbatim } from './verbose';

const config = { headers: new AxiosHeaders() } as InternalAxiosRequestConfig;

function axiosError(options: { status?: number; data?: unknown; code?: string; message?: string }) {
  const response =
    options.status === undefined
      ? undefined
      : { status: options.status, data: options.data, statusText: '', headers: new AxiosHeaders(), config };
  return new AxiosError(options.message ?? 'boom', options.code, config, undefined, response);
}

describe('getErrorMessage', () => {
  it('prefers a string detail from the backend', () => {
    expect(getErrorMessage(axiosError({ status: 400, data: { detail: 'Bad chat id' } }), 'fallback')).toBe(
      'Bad chat id',
    );
  });

  it('reads the first msg of a validation detail list', () => {
    const error = axiosError({ status: 422, data: { detail: [{ msg: 'field required' }, { msg: 'x' }] } });
    expect(getErrorMessage(error, 'fallback')).toBe('field required');
  });

  it('says "timed out" for ECONNABORTED', () => {
    expect(getErrorMessage(axiosError({ code: 'ECONNABORTED' }), 'fallback')).toBe(t('errors.timedOut'));
  });

  it('says "offline" when there was no response', () => {
    expect(getErrorMessage(axiosError({ code: 'ERR_NETWORK' }), 'fallback')).toBe(t('errors.offline'));
  });

  it('falls back to the error message when a response had no usable detail', () => {
    const error = axiosError({ status: 500, data: { detail: '   ' }, message: 'Request failed with 500' });
    expect(getErrorMessage(error, 'fallback')).toBe('Request failed with 500');
  });

  it('handles plain errors and unknown values', () => {
    expect(getErrorMessage(new Error('plain'), 'fallback')).toBe('plain');
    expect(getErrorMessage(new Error('   '), 'fallback')).toBe('fallback');
    expect(getErrorMessage('a string', 'fallback')).toBe('fallback');
    expect(getErrorMessage(undefined, 'fallback')).toBe('fallback');
  });
});

describe('isAbortError', () => {
  it('recognises axios cancellation', () => {
    expect(isAbortError(new CanceledError(undefined, config))).toBe(true);
    expect(isAbortError(axiosError({ code: 'ERR_CANCELED' }))).toBe(true);
  });

  it('recognises a network error caused by an aborted signal', () => {
    const controller = new AbortController();
    controller.abort();
    const error = new AxiosError('x', 'ERR_NETWORK', { ...config, signal: controller.signal });
    expect(isAbortError(error)).toBe(true);
    expect(isAbortError(axiosError({ code: 'ERR_NETWORK' }))).toBe(false);
  });

  it('recognises a DOM AbortError and nothing else', () => {
    expect(isAbortError(new DOMException('aborted', 'AbortError'))).toBe(true);
    expect(isAbortError(new DOMException('x', 'NotFoundError'))).toBe(false);
    expect(isAbortError(new Error('AbortError'))).toBe(false);
    expect(isAbortError(axiosError({ status: 500 }))).toBe(false);
  });
});

describe('verbose', () => {
  afterEach(() => setVerbose(false));

  it('toggles', () => {
    expect(isVerbose()).toBe(false);
    setVerbose(true);
    expect(isVerbose()).toBe(true);
  });

  it('verbatim stringifies and caps long values, naming the overflow', () => {
    expect(verbatim(null)).toBeNull();
    expect(verbatim(undefined)).toBeNull();
    expect(verbatim(() => 1)).toBeNull();
    expect(verbatim('abc')).toBe('abc');
    expect(verbatim({ a: 1 })).toBe('{"a":1}');
    const long = 'x'.repeat(4010);
    expect(verbatim(long)).toBe(`${'x'.repeat(4000)}… [+10 more chars]`);
    expect(verbatim('y'.repeat(4000))).toBe('y'.repeat(4000));
  });
});

describe('formatMessageTimestamp', () => {
  afterEach(async () => {
    vi.useRealTimers();
    applyLocale('en-US');
    await i18n.changeLanguage('en');
  });

  it('renders an em dash for an unparseable date', () => {
    expect(formatMessageTimestamp('not a date')).toBe('—');
    expect(formatMessageTimestamp('')).toBe('—');
  });

  it('says Today / Yesterday / a day', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 10, 30, 15, 0));
    applyLocale('en-GB');

    expect(formatMessageTimestamp(new Date(2026, 10, 30, 14, 10).toISOString())).toBe('Today, 14:10');
    expect(formatMessageTimestamp(new Date(2026, 10, 29, 9, 5).toISOString())).toBe('Yesterday, 09:05');
    expect(formatMessageTimestamp(new Date(2026, 7, 12, 14, 10).toISOString())).toBe('12 Aug, 14:10');
  });

  it('survives a malformed host locale', () => {
    applyLocale('!!not-a-locale!!');
    expect(formatMessageTimestamp(new Date(2026, 0, 1, 8, 0).toISOString())).not.toBe('—');
  });
});
