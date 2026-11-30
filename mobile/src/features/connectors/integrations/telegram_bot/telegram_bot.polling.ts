import type { TelegramBotState } from './telegram_bot.api';

/** How often the connect screen re-reads the status while the user sets up the bot. */
export const STATUS_POLL_MS = 3_000;
/** Polling stops this long after the last "Open Telegram" press; then "Check again". */
export const STATUS_POLL_WINDOW_MS = 3 * 60_000;

/** States in which the user is still setting the bot up in Telegram. */
export function isAwaitingSetup(state: TelegramBotState | undefined): boolean {
  return state === 'not_linked' || state === 'linked';
}

/**
 * Whether the polling window opened by a link press at `startedAt` is still open
 * at `now`. No press yet → closed.
 */
export function isPollWindowOpen(startedAt: number | null, now: number): boolean {
  return startedAt !== null && now - startedAt >= 0 && now - startedAt < STATUS_POLL_WINDOW_MS;
}

/**
 * `refetchInterval` for the status query: poll only while the user is setting
 * the bot up *and* the window after the last link press is open. Never endless.
 */
export function statusPollInterval(
  state: TelegramBotState | undefined,
  startedAt: number | null,
  now: number,
): number | false {
  return isAwaitingSetup(state) && isPollWindowOpen(startedAt, now) ? STATUS_POLL_MS : false;
}

/**
 * The window ran out while the user still hasn't finished: show "Check again"
 * instead of polling further.
 */
export function shouldOfferCheckAgain(
  state: TelegramBotState | undefined,
  startedAt: number | null,
  now: number,
): boolean {
  return isAwaitingSetup(state) && startedAt !== null && !isPollWindowOpen(startedAt, now);
}
