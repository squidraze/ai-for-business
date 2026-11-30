import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { HttpRequest } from '@/bridge/protocol';
import {
  resetThread,
  setConversationUuid,
  setHistoryError,
  setHistoryLoading,
  setHistoryReady,
} from '@/chat/store';
import type { AssistantMessage, ChatMessage, UserMessage } from '@/chat/types';
import { t } from '@/i18n';
import { configureApi } from '@/lib/api/client';
import { installNativeHost } from '@/test/bridge';
import { ToastProvider } from '@/ui/primitives';

import { MessageList } from './MessageList';

let host: ReturnType<typeof installNativeHost>;

beforeEach(() => {
  host = installNativeHost();
  configureApi();
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

const user = (id: string, text: string): UserMessage => ({
  id,
  uuid: id,
  role: 'user',
  text,
  attachments: [],
  createdAt: '2026-11-30T10:00:00Z',
  status: 'sent',
});

const assistant = (id: string, text: string): AssistantMessage => ({
  id,
  uuid: id,
  role: 'assistant',
  parts: [{ type: 'text', text }],
  attachments: [],
  createdAt: '2026-11-30T10:00:01Z',
  status: 'complete',
});

function renderList() {
  return render(
    <ToastProvider>
      <MessageList />
    </ToastProvider>,
  );
}

function openConversation(uuid = 'conv-1') {
  act(() => {
    resetThread(uuid);
    setConversationUuid(uuid);
  });
}

describe('MessageList states', () => {
  it('loading: shows the chat skeleton, not a spinner', () => {
    openConversation();
    act(() => setHistoryLoading());
    renderList();
    expect(screen.getByRole('status', { name: t('chat.loading') })).toBeInTheDocument();
  });

  it('error: shows the backend message and a retry that re-requests history over the bridge', async () => {
    openConversation('conv-err');
    act(() =>
      setHistoryError(Object.assign(new Error('History is unavailable'), { name: 'Error' })),
    );
    renderList();

    expect(screen.getByText('History is unavailable')).toBeInTheDocument();
    // A failed load must never look like an empty conversation.
    expect(screen.queryByText(t('emptyThread.greeting'))).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: t('common.tryAgain') }));

    await waitFor(() => {
      const history = (host.messages('http.request') as HttpRequest[]).filter((r) =>
        r.url.endsWith('/conversations/conv-err/messages/history'),
      );
      expect(history).toHaveLength(1);
    });
    // Back to the skeleton while the retry is in flight.
    expect(screen.getByRole('status', { name: t('chat.loading') })).toBeInTheDocument();
  });

  it('empty: a loaded thread with no messages shows the new-chat screen', () => {
    act(() => {
      resetThread('new');
    });
    renderList();
    expect(screen.getByText(t('emptyThread.greeting'))).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: t('chat.loading') })).toBeNull();
  });

  it('content: renders the transcript', () => {
    openConversation();
    act(() => setHistoryReady([user('u1', 'Any unread Telegram chats?'), assistant('a1', 'Two from Aziz.')]));
    renderList();
    expect(screen.getByText('Any unread Telegram chats?')).toBeInTheDocument();
    expect(screen.getByText('Two from Aziz.')).toBeInTheDocument();
  });
});

describe('MessageList per-message error boundary', () => {
  it('one malformed message degrades to an error card; the rest of the list survives', () => {
    // An API field the types swear exists arrives missing: `parts` is undefined.
    const broken = { ...assistant('a-broken', ''), parts: undefined } as unknown as ChatMessage;
    openConversation();
    act(() =>
      setHistoryReady([
        user('u1', 'First question'),
        broken,
        user('u2', 'Second question'),
        assistant('a2', 'Still rendered fine.'),
      ]),
    );
    renderList();

    expect(screen.getByText('First question')).toBeInTheDocument();
    expect(screen.getByText('Second question')).toBeInTheDocument();
    expect(screen.getByText('Still rendered fine.')).toBeInTheDocument();
    expect(screen.getAllByText(t('errors.somethingWentWrong'))).toHaveLength(1);
    // Reported with the boundary name so it can be found in the native log.
    expect(host.messages('error')).toContainEqual(
      expect.objectContaining({ context: { boundary: 'chat/message' } }),
    );
  });
});
