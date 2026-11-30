import { httpError } from '@/test/apiMock';

import { isNotConnectedError } from './errors';

describe('isNotConnectedError', () => {
  it('is true for a 409 whatever the body', () => {
    expect(isNotConnectedError(httpError(409))).toBe(true);
    expect(isNotConnectedError(httpError(409, { detail: { code: 'something_else' } }))).toBe(true);
  });

  it.each(['not_connected', 'telegram_not_connected', 'gmail_not_connected', 'google_sheets_not_connected'])(
    'is true for the %s code',
    (code) => {
      expect(isNotConnectedError(httpError(400, { detail: { code } }))).toBe(true);
    },
  );

  it('is false for other failures', () => {
    expect(isNotConnectedError(httpError(503, { detail: { code: 'telegram_unavailable' } }))).toBe(false);
    expect(isNotConnectedError(httpError(404, { detail: { code: 'not_found' } }))).toBe(false);
    expect(isNotConnectedError(httpError(500))).toBe(false);
    expect(isNotConnectedError(new Error('boom'))).toBe(false);
    expect(isNotConnectedError(null)).toBe(false);
  });
});
