import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { HttpRequest } from '@/bridge/protocol';
import { resetThread, setConversationUuid } from '@/chat/store';
import { t } from '@/i18n';
import { configureApi } from '@/lib/api/client';
import { HITL_PENDING_TOOL_NAME } from '@/realtime/aiEvents';
import { installNativeHost } from '@/test/bridge';

import { PendingActionCard } from './PendingActionCard';
import { renderToolBlock } from './registry';

/**
 * The card is wired end to end here: a button press goes through the real
 * `resumeAction` → axios bridge adapter → `http.request` envelope, and the test
 * plays the host by answering with `http.response`.
 */
let host: ReturnType<typeof installNativeHost>;

const CONVERSATION = 'conv-1';
const PENDING = 'pend-1';
const RESUME_URL = `/api/v1/ai/conversations/${CONVERSATION}/pending/${PENDING}/resume`;

beforeEach(() => {
  host = installNativeHost();
  configureApi();
  resetThread(CONVERSATION);
  setConversationUuid(CONVERSATION);
});

const httpRequests = () => host.messages('http.request') as HttpRequest[];

/** The latest request; axios posts it a few microtasks after the click. */
async function nextRequest(): Promise<HttpRequest> {
  await waitFor(() => expect(httpRequests().length).toBeGreaterThan(0));
  return httpRequests()[httpRequests().length - 1];
}

function answer(request: HttpRequest, data: unknown) {
  act(() => {
    host.deliver({
      type: 'http.response',
      payload: { requestId: request.requestId, ok: true, status: 202, data },
    });
  });
}

function fail(request: HttpRequest, status: number, detail: string) {
  act(() => {
    host.deliver({
      type: 'http.response',
      payload: { requestId: request.requestId, ok: false, status, message: 'failed', data: { detail } },
    });
  });
}

const sendMessageAction = {
  tool: 'telegram_send_message',
  summary: 'Send "See you at 5" to Aziz',
};

function renderCard(props: Partial<Parameters<typeof PendingActionCard>[0]> = {}) {
  return render(
    <PendingActionCard
      pendingUuid={PENDING}
      conversationUuid={CONVERSATION}
      actions={[sendMessageAction]}
      {...props}
    />,
  );
}

const button = (name: string) => screen.getByRole('button', { name });

describe('PendingActionCard rendering', () => {
  it('shows the title, the action row and approve/reject', () => {
    renderCard();
    expect(screen.getByText(t('approval.title'))).toBeInTheDocument();
    expect(screen.getByText(t('approval.message'))).toBeInTheDocument();
    expect(screen.getByText('telegram_send_message')).toBeInTheDocument();
    expect(screen.getByText('Send "See you at 5" to Aziz')).toBeInTheDocument();
    expect(button(t('approval.approve'))).toBeEnabled();
    expect(button(t('approval.reject'))).toBeEnabled();
  });

  it('normalises odd action payloads defensively', () => {
    renderCard({
      actions: [
        'Plain string action',
        { name: 'gmail_send', description: 'Reply to boss' },
        { unknown: true },
        null,
        '   ',
      ],
    });
    expect(screen.getByText('Plain string action')).toBeInTheDocument();
    expect(screen.getByText('gmail_send')).toBeInTheDocument();
    expect(screen.getByText('Reply to boss')).toBeInTheDocument();
    expect(screen.getByText(t('approval.actionFallback'))).toBeInTheDocument();
  });

  it('accepts a single action object instead of an array', () => {
    renderCard({ actions: { title: 'Move deal', detail: 'to "Won"' } });
    expect(screen.getByText('Move deal')).toBeInTheDocument();
    expect(screen.getByText('to "Won"')).toBeInTheDocument();
  });

  it('offers standing approvals only when every tool accepts them', () => {
    renderCard({ allowOptions: { telegram_send_message: ['session', 'always'] } });
    expect(button(t('approval.allowSession'))).toBeInTheDocument();
    expect(button(t('approval.alwaysAllow'))).toBeInTheDocument();
  });

  it('hides "always" when one tool only accepts session', () => {
    renderCard({ allowOptions: { a: ['session', 'always'], b: ['session'] } });
    expect(button(t('approval.allowSession'))).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: t('approval.alwaysAllow') })).toBeNull();
  });

  it('offers no standing approvals for garbage allow_options', () => {
    renderCard({ allowOptions: { a: ['forever'] } });
    expect(screen.queryByRole('button', { name: t('approval.allowSession') })).toBeNull();
    expect(screen.queryByRole('button', { name: t('approval.alwaysAllow') })).toBeNull();
  });
});

describe('PendingActionCard decisions', () => {
  it('approve posts the decision over the bridge and shows the confirmation', async () => {
    renderCard();
    await userEvent.click(button(t('approval.approve')));

    expect(host.messages('haptic')).toContainEqual({ style: 'tap' });
    const request = await nextRequest();
    expect(request).toMatchObject({ method: 'post', url: RESUME_URL, body: { decision: 'approve' } });
    // Busy while waiting: no double submit.
    expect(button(t('approval.reject'))).toBeDisabled();

    answer(request, { allowed: {} });
    expect(await screen.findByText(t('approval.approved'))).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: t('approval.approve') })).toBeNull();
  });

  it('reject posts decision=reject without an allow scope', async () => {
    renderCard({ allowOptions: { telegram_send_message: ['session', 'always'] } });
    await userEvent.click(button(t('approval.reject')));

    const request = await nextRequest();
    expect(request.body).toEqual({ decision: 'reject' });
    answer(request, {});
    expect(await screen.findByText(t('approval.rejected'))).toBeInTheDocument();
  });

  it('"Allow for this session" approves with allow=session', async () => {
    renderCard({ allowOptions: { telegram_send_message: ['session', 'always'] } });
    await userEvent.click(button(t('approval.allowSession')));

    const request = await nextRequest();
    expect(request.body).toEqual({ decision: 'approve', allow: 'session' });
    answer(request, { allowed: { telegram_send_message: 'session' } });
    expect(await screen.findByText(t('approval.approvedSession'))).toBeInTheDocument();
  });

  it('"Always allow" approves with allow=always', async () => {
    renderCard({ allowOptions: { telegram_send_message: ['session', 'always'] } });
    await userEvent.click(button(t('approval.alwaysAllow')));

    const request = await nextRequest();
    expect(request.body).toEqual({ decision: 'approve', allow: 'always' });
    answer(request, { allowed: { telegram_send_message: 'always' } });
    expect(await screen.findByText(t('approval.approvedAlways'))).toBeInTheDocument();
  });

  it('reports what the backend recorded, not what was asked (always downgraded to session)', async () => {
    renderCard({ allowOptions: { telegram_send_message: ['session', 'always'] } });
    await userEvent.click(button(t('approval.alwaysAllow')));

    answer(await nextRequest(), { allowed: { telegram_send_message: 'session' } });
    expect(await screen.findByText(t('approval.approvedSession'))).toBeInTheDocument();
    expect(screen.queryByText(t('approval.approvedAlways'))).toBeNull();
  });

  it('a failed resume keeps the buttons, shows the error, and retry resends the same choice', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    renderCard({ allowOptions: { telegram_send_message: ['session'] } });
    await userEvent.click(button(t('approval.allowSession')));
    fail(await nextRequest(), 500, 'Backend is down');

    expect(await screen.findByText('Backend is down')).toBeInTheDocument();
    expect(screen.getByText(t('approval.submitFailedTitle'))).toBeInTheDocument();
    expect(button(t('approval.approve'))).toBeEnabled();

    await userEvent.click(button(t('common.tryAgain')));
    await waitFor(() => expect(httpRequests()).toHaveLength(2));
    expect(httpRequests()[1].body).toEqual({ decision: 'approve', allow: 'session' });
    answer(httpRequests()[1], { allowed: { telegram_send_message: 'session' } });
    expect(await screen.findByText(t('approval.approvedSession'))).toBeInTheDocument();
  });

  it('without a conversation the resume fails visibly instead of hanging', async () => {
    resetThread('new');
    renderCard();
    await userEvent.click(button(t('approval.approve')));

    expect(await screen.findByText(t('approval.submitFailedTitle'))).toBeInTheDocument();
    expect(httpRequests()).toHaveLength(0);
  });
});

describe('PendingActionCard stranded', () => {
  it('a card restored in "resolving" only offers to free it, via the release endpoint', async () => {
    renderCard({ status: 'resolving' });
    expect(screen.getByText(t('approval.strandedTitle'))).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: t('approval.approve') })).toBeNull();

    await userEvent.click(button(t('approval.free')));
    const request = await nextRequest();
    expect(request).toMatchObject({
      method: 'post',
      url: `/api/v1/ai/conversations/${CONVERSATION}/pending/${PENDING}/release`,
    });
    answer(request, null);

    // Back to an ordinary card that can be answered again.
    expect(await screen.findByRole('button', { name: t('approval.approve') })).toBeInTheDocument();
  });
});

describe('registry wiring', () => {
  it('renderToolBlock draws the approval card for the HITL tool part', () => {
    render(
      <>
        {renderToolBlock({
          type: 'tool-call',
          toolCallId: 'x',
          toolName: HITL_PENDING_TOOL_NAME,
          args: { pendingUuid: PENDING, conversationUuid: CONVERSATION, actions: [sendMessageAction] },
        })}
      </>,
    );
    expect(screen.getByText(t('approval.title'))).toBeInTheDocument();
  });

  it('renderToolBlock returns null for an unknown tool', () => {
    expect(
      renderToolBlock({ type: 'tool-call', toolCallId: 'x', toolName: 'nope_tool', args: {} }),
    ).toBeNull();
  });
});
