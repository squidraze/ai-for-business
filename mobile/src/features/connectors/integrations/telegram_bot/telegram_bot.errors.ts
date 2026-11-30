import { parseApiError } from '@/lib/api';

/** Telegram won't let the bot answer in this chat (window closed or no reply right). */
export function isReplyBlockedError(error: unknown): boolean {
  const { code } = parseApiError(error);
  return code === 'telegram_bot_reply_window_closed' || code === 'telegram_bot_no_reply_right';
}

/** The server has no bot token configured. */
export function isNotConfiguredError(error: unknown): boolean {
  return parseApiError(error).code === 'telegram_bot_not_configured';
}
