import { api } from '@/lib/api';

/** Where the bot connection is: from "the server has no bot" to "connected". */
export type TelegramBotState = 'not_configured' | 'not_linked' | 'linked' | 'connected' | 'disabled';

export type TelegramBotAccount = {
  id: number | string;
  first_name?: string | null;
  last_name?: string | null;
  username?: string | null;
};

export type TelegramBotStatus = {
  state: TelegramBotState;
  bot_username: string | null;
  account: TelegramBotAccount | null;
  /** The owner allowed the bot to reply in Telegram Business settings. */
  can_reply: boolean;
  connected_at: string | null;
};

export type TelegramBotLink = {
  /** `https://t.me/<bot>?start=<token>`, opened with `Linking.openURL`. */
  url: string;
  bot_username: string;
  expires_at: string;
};

export type TelegramBotChat = {
  id: string;
  title: string;
  username: string | null;
  last_message: { id: number | string; text: string; date: string; out: boolean } | null;
  unread_count: number;
  /** Telegram lets the bot reply in this chat right now. */
  can_reply: boolean;
  last_incoming_at: string | null;
};

export type TelegramBotMessage = {
  id: number | string;
  text: string;
  date: string;
  out: boolean;
  sender_name?: string | null;
  reply_to_id?: number | string | null;
  /** Media kind (`photo`, `video`, `document`…) or null for plain text. */
  media?: string | null;
  edited?: boolean;
};

const BASE = '/api/v1/connectors/telegram_bot';
const chatPath = (chatId: string) => `${BASE}/chats/${encodeURIComponent(chatId)}`;

const STATES: TelegramBotState[] = ['not_configured', 'not_linked', 'linked', 'connected', 'disabled'];

/** `{items: [...]}` → the array; anything else → []. */
function items<T>(data: unknown): T[] {
  const list = (data as { items?: unknown } | null | undefined)?.items;
  return Array.isArray(list) ? (list as T[]) : [];
}

/** A status the backend may have sent partially: unknown fields fall back to "not linked". */
export function normalizeStatus(data: unknown): TelegramBotStatus {
  const raw = (data ?? {}) as Partial<TelegramBotStatus>;
  return {
    state: STATES.includes(raw.state as TelegramBotState) ? (raw.state as TelegramBotState) : 'not_linked',
    bot_username: typeof raw.bot_username === 'string' && raw.bot_username ? raw.bot_username : null,
    account: raw.account && typeof raw.account === 'object' ? raw.account : null,
    can_reply: raw.can_reply === true,
    connected_at: typeof raw.connected_at === 'string' ? raw.connected_at : null,
  };
}

export const telegramBotApi = {
  status: async (): Promise<TelegramBotStatus> => normalizeStatus((await api.get(`${BASE}/status`)).data),
  link: async (): Promise<TelegramBotLink> => (await api.post<TelegramBotLink>(`${BASE}/link`)).data,
  disconnect: async (): Promise<void> => {
    await api.post(`${BASE}/disconnect`);
  },
  chats: async (params: { limit: number; q?: string }): Promise<TelegramBotChat[]> =>
    items<TelegramBotChat>(
      (await api.get(`${BASE}/chats`, { params: { limit: params.limit, ...(params.q ? { q: params.q } : {}) } }))
        .data,
    ),
  messages: async (
    chatId: string,
    params: { limit: number; before_id?: number | string },
  ): Promise<TelegramBotMessage[]> =>
    items<TelegramBotMessage>((await api.get(`${chatPath(chatId)}/messages`, { params })).data),
  send: async (
    chatId: string,
    body: { text: string; reply_to_id?: number | string },
  ): Promise<TelegramBotMessage> =>
    (await api.post<TelegramBotMessage>(`${chatPath(chatId)}/messages`, body)).data,
};

/** `https://t.me/<bot>` — opens the bot chat without a new start token. */
export function botChatUrl(botUsername: string | null | undefined): string | null {
  return typeof botUsername === 'string' && botUsername ? `https://t.me/${botUsername.replace(/^@/, '')}` : null;
}
