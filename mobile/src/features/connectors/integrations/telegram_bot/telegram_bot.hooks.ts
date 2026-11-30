import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';

import { invalidateConnectors } from '../../connectors.hooks';
import { telegramBotApi, type TelegramBotMessage } from './telegram_bot.api';
import { STATUS_POLL_WINDOW_MS, statusPollInterval } from './telegram_bot.polling';

const CHATS_LIMIT = 50;
const MESSAGES_PAGE = 50;
/** The lists refresh while their screen is open (the query stops on unmount). */
const CHATS_POLL_MS = 15_000;
const MESSAGES_POLL_MS = 5_000;

export const telegramBotKeys = {
  all: ['telegram_bot'] as const,
  status: () => [...telegramBotKeys.all, 'status'] as const,
  chats: () => [...telegramBotKeys.all, 'chats'] as const,
  chatList: (q: string) => [...telegramBotKeys.chats(), q] as const,
  messages: (chatId: string) => [...telegramBotKeys.all, 'messages', chatId] as const,
};

/**
 * The polling window opened by the last "Open Telegram" press. `startedAt` is
 * null before the first press; the hook re-renders once when the window closes,
 * so the status query drops its `refetchInterval` and the screen can offer
 * "Check again".
 */
export function useStatusPollWindow() {
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [, setTick] = useState(0);

  useEffect(() => {
    if (startedAt === null) return undefined;
    const remaining = startedAt + STATUS_POLL_WINDOW_MS - Date.now();
    if (remaining <= 0) return undefined;
    const timer = setTimeout(() => setTick((n) => n + 1), remaining + 50);
    return () => clearTimeout(timer);
  }, [startedAt]);

  const start = useCallback(() => setStartedAt(Date.now()), []);
  return { startedAt, start };
}

/**
 * Bot connection status. Re-read when the app comes back from Telegram, and
 * every few seconds only inside the polling window (see `telegram_bot.polling`).
 * Reaching "connected" refreshes the Connectors tab.
 */
export function useTelegramBotStatus(pollStartedAt: number | null) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: telegramBotKeys.status(),
    queryFn: telegramBotApi.status,
    refetchInterval: (q) => statusPollInterval(q.state.data?.state, pollStartedAt, Date.now()),
  });
  const { refetch } = query;

  useEffect(() => {
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') void refetch();
    });
    return () => sub.remove();
  }, [refetch]);

  const state = query.data?.state;
  const previous = useRef(state);
  useEffect(() => {
    if (state && previous.current && state !== previous.current) void invalidateConnectors(queryClient);
    previous.current = state;
  }, [state, queryClient]);

  return query;
}

/** Creates a one-time deep link to the bot (`POST /link`). */
export function useTelegramBotLink() {
  return useMutation({ mutationFn: telegramBotApi.link });
}

/** Private chats the bot has seen, optionally filtered by `q`. */
export function useTelegramBotChats(q: string) {
  return useQuery({
    queryKey: telegramBotKeys.chatList(q),
    queryFn: () => telegramBotApi.chats({ limit: CHATS_LIMIT, q: q || undefined }),
    refetchInterval: CHATS_POLL_MS,
  });
}

function compareIds(a: number | string, b: number | string): number {
  const na = Number(a);
  const nb = Number(b);
  if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  return String(a).localeCompare(String(b));
}

/** Messages from several pages, de-duplicated by id, newest first. */
export function mergeMessages(...lists: TelegramBotMessage[][]): TelegramBotMessage[] {
  const byId = new Map<string, TelegramBotMessage>();
  for (const list of lists)
    for (const m of list) {
      if (m && (typeof m.id === 'number' || typeof m.id === 'string')) byId.set(String(m.id), m);
    }
  return [...byId.values()].sort((a, b) => compareIds(b.id, a.id));
}

/**
 * One chat: the newest page (refreshed while open), older pages loaded on
 * scroll via `before_id`, messages just sent, and send.
 */
export function useTelegramBotChat(chatId: string) {
  const queryClient = useQueryClient();

  const latest = useQuery({
    queryKey: telegramBotKeys.messages(chatId),
    queryFn: () => telegramBotApi.messages(chatId, { limit: MESSAGES_PAGE }),
    enabled: !!chatId,
    refetchInterval: MESSAGES_POLL_MS,
  });

  const [older, setOlder] = useState<TelegramBotMessage[]>([]);
  const [sent, setSent] = useState<TelegramBotMessage[]>([]);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [reachedStart, setReachedStart] = useState(false);

  const messages = useMemo(() => mergeMessages(older, latest.data ?? [], sent), [older, latest.data, sent]);

  const loadOlder = useCallback(async () => {
    if (loadingOlder || reachedStart || messages.length === 0) return;
    setLoadingOlder(true);
    try {
      const oldest = messages[messages.length - 1].id;
      const data = await telegramBotApi.messages(chatId, { limit: MESSAGES_PAGE, before_id: oldest });
      if (data.length === 0) setReachedStart(true);
      setOlder((prev) => mergeMessages(prev, data));
    } catch {
      // ignore; scrolling up again retries
    } finally {
      setLoadingOlder(false);
    }
  }, [chatId, loadingOlder, reachedStart, messages]);

  const sendMutation = useMutation({
    mutationFn: (text: string) => telegramBotApi.send(chatId, { text }),
    onSuccess: (data) => {
      if (data && (typeof data.id === 'number' || typeof data.id === 'string')) setSent((prev) => [...prev, data]);
      void latest.refetch();
      void queryClient.invalidateQueries({ queryKey: telegramBotKeys.chats() });
    },
  });

  return { latest, messages, loadOlder, loadingOlder, send: sendMutation };
}
