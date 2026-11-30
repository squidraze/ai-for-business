import { getCalendars } from 'expo-localization';

import { FALLBACK_TIME_ZONE, deviceTimeZone } from './timezone';

const mockGetCalendars = getCalendars as jest.Mock;

describe('deviceTimeZone', () => {
  const realDateTimeFormat = Intl.DateTimeFormat;
  afterEach(() => {
    Intl.DateTimeFormat = realDateTimeFormat;
    mockGetCalendars.mockImplementation(() => [{ timeZone: 'Asia/Tashkent' }]);
  });

  it('uses the zone from expo-localization', () => {
    mockGetCalendars.mockReturnValue([{ timeZone: 'Europe/Moscow' }]);
    expect(deviceTimeZone()).toBe('Europe/Moscow');
  });

  it('falls back to Intl when expo-localization has no zone or throws', () => {
    const intlZone = new realDateTimeFormat().resolvedOptions().timeZone;
    mockGetCalendars.mockReturnValue([{ timeZone: null }]);
    expect(deviceTimeZone()).toBe(intlZone);
    mockGetCalendars.mockReturnValue([]);
    expect(deviceTimeZone()).toBe(intlZone);
    mockGetCalendars.mockImplementation(() => {
      throw new Error('native module missing');
    });
    expect(deviceTimeZone()).toBe(intlZone);
  });

  it('falls back to Asia/Tashkent when nothing knows the zone', () => {
    mockGetCalendars.mockImplementation(() => {
      throw new Error('native module missing');
    });
    Intl.DateTimeFormat = jest.fn(() => {
      throw new Error('no Intl');
    }) as unknown as typeof Intl.DateTimeFormat;
    expect(deviceTimeZone()).toBe(FALLBACK_TIME_ZONE);
    expect(FALLBACK_TIME_ZONE).toBe('Asia/Tashkent');
  });
});
