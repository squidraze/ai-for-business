import {
  STATUS_POLL_MS,
  STATUS_POLL_WINDOW_MS,
  isPollWindowOpen,
  shouldOfferCheckAgain,
  statusPollInterval,
} from './telegram_bot.polling';

const T0 = 1_000_000;

describe('telegram bot status polling', () => {
  it('does not poll before the user pressed "Open Telegram"', () => {
    expect(statusPollInterval('not_linked', null, T0)).toBe(false);
    expect(shouldOfferCheckAgain('not_linked', null, T0)).toBe(false);
  });

  it('polls while setting up and the window is open', () => {
    expect(statusPollInterval('not_linked', T0, T0 + 1_000)).toBe(STATUS_POLL_MS);
    expect(statusPollInterval('linked', T0, T0 + STATUS_POLL_WINDOW_MS - 1)).toBe(STATUS_POLL_MS);
  });

  it('stops after the window and offers "Check again"', () => {
    const later = T0 + STATUS_POLL_WINDOW_MS;
    expect(isPollWindowOpen(T0, later)).toBe(false);
    expect(statusPollInterval('linked', T0, later)).toBe(false);
    expect(shouldOfferCheckAgain('linked', T0, later)).toBe(true);
  });

  it('never polls in final states', () => {
    for (const state of ['connected', 'disabled', 'not_configured'] as const) {
      expect(statusPollInterval(state, T0, T0 + 1)).toBe(false);
      expect(shouldOfferCheckAgain(state, T0, T0 + STATUS_POLL_WINDOW_MS)).toBe(false);
    }
  });
});
