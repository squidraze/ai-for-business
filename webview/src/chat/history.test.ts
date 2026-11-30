import { describe, expect, it } from 'vitest';

import { HISTORY_CONVERSATION_UUID, seedConversations, toHistoryPage } from '@/dev/fixtures';
import { t } from '@/i18n';
import type { AIAttachmentRead, AIMessageRead } from '@/lib/api/types';
import { AI_ARTIFACT_TOOL_NAME, AI_DELEGATION_TOOL_NAME } from '@/realtime/aiEvents';

import { toChatAttachment, toChatMessage, toTranscript } from './history';
import type { AssistantMessage, ChatMessage } from './types';

const at = (minute: number) => `2026-11-30T10:${String(minute).padStart(2, '0')}:00Z`;

function row(partial: Partial<AIMessageRead> & Pick<AIMessageRead, 'uuid' | 'role'>): AIMessageRead {
  return { content: null, created_at: at(0), attachments: [], ...partial } as AIMessageRead;
}

const asAssistant = (message: ChatMessage | undefined): AssistantMessage => {
  expect(message?.role).toBe('assistant');
  return message as AssistantMessage;
};

describe('toChatAttachment', () => {
  const base = {
    uuid: 'f1',
    filename: 'report.xlsx',
    content_type: 'application/vnd.ms-excel',
    file_size: 10,
    modality: 'file',
    status: 'ready',
    file_uuid: 'f1',
    download_url: 'https://cdn/report.xlsx',
  } as AIAttachmentRead;

  it('maps the wire shape', () => {
    expect(toChatAttachment(base)).toEqual({
      id: 'f1',
      name: 'report.xlsx',
      contentType: 'application/vnd.ms-excel',
      kind: 'file',
      url: 'https://cdn/report.xlsx',
      status: 'ready',
      error: null,
    });
  });

  it('decodes a percent-encoded Cyrillic filename', () => {
    const name = encodeURIComponent('Отчёт.pdf');
    expect(toChatAttachment({ ...base, filename: name }).name).toBe('Отчёт.pdf');
  });

  it('keeps a filename that is not valid percent-encoding', () => {
    expect(toChatAttachment({ ...base, filename: '100%.txt' }).name).toBe('100%.txt');
  });

  it('fills defaults for missing fields', () => {
    const attachment = toChatAttachment({
      ...base,
      filename: null,
      content_type: null,
      download_url: null,
    } as unknown as AIAttachmentRead);
    expect(attachment).toMatchObject({
      name: t('attachments.untitled'),
      contentType: 'application/octet-stream',
      kind: 'file',
      url: null,
    });
  });

  it('marks image/* as an image', () => {
    expect(toChatAttachment({ ...base, content_type: 'image/png' }).kind).toBe('image');
  });
});

describe('toChatMessage', () => {
  it('maps a user row as delivered', () => {
    expect(toChatMessage(row({ uuid: 'u1', role: 'user', content: 'hi', sibling_count: 3 }))).toMatchObject({
      id: 'u1',
      uuid: 'u1',
      role: 'user',
      text: 'hi',
      status: 'sent',
      siblingCount: 3,
    });
  });

  it('maps an assistant row with its rating narrowed', () => {
    const good = toChatMessage(row({ uuid: 'a1', role: 'assistant', content: 'ok', feedback_rating: 'good' }));
    expect(good).toMatchObject({ role: 'assistant', parts: [{ type: 'text', text: 'ok' }], feedback: 'good' });
    const bogus = toChatMessage(
      row({ uuid: 'a2', role: 'assistant', content: 'ok', feedback_rating: 'meh' as never }),
    );
    expect(asAssistant(bogus).feedback).toBeNull();
  });

  it('renders an unknown role as an assistant turn rather than dropping it', () => {
    expect(toChatMessage(row({ uuid: 's1', role: 'system' as never, content: 'note' })).role).toBe('assistant');
  });

  it('gives an assistant row with no content no parts', () => {
    expect(asAssistant(toChatMessage(row({ uuid: 'a', role: 'assistant' }))).parts).toEqual([]);
  });
});

describe('toTranscript', () => {
  it('reproduces the dev fixture conversation', () => {
    const conversation = seedConversations().find((c) => c.uuid === HISTORY_CONVERSATION_UUID)!;
    const messages = toTranscript(toHistoryPage(conversation, 100).items ?? []);

    expect(messages.map((m) => m.role)).toEqual(['user', 'assistant', 'user', 'assistant', 'user', 'assistant']);
    expect(asAssistant(messages[1]).siblingCount).toBe(2);
    expect(asAssistant(messages[1]).feedback).toBe('good');
    expect(messages[2].attachments).toHaveLength(1);
    expect(messages[2].attachments[0]).toMatchObject({ kind: 'image', name: 'BOL-4821.png' });
  });

  it('returns an empty list for an empty page', () => {
    expect(toTranscript([])).toEqual([]);
  });

  it('folds consecutive assistant rows into one bubble keyed on the first row', () => {
    const messages = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({ uuid: 'a1', role: 'assistant', content: 'Looking… ', sibling_count: 2 }),
      row({ uuid: 'a2', role: 'assistant', content: 'Found it.', feedback_rating: 'bad' }),
    ]);

    expect(messages).toHaveLength(2);
    const reply = asAssistant(messages[1]);
    expect(reply.uuid).toBe('a1');
    expect(reply.siblingCount).toBe(2);
    expect(reply.feedback).toBe('bad');
    expect(reply.parts).toEqual([
      { type: 'text', text: 'Looking… ' },
      { type: 'text', text: 'Found it.' },
    ]);
  });

  it('drops tool results that are context for the model', () => {
    const messages = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({ uuid: 'a1', role: 'assistant', tool_calls: [{ id: 'c1', function: { name: 'telegram_list_chats', arguments: '{}' } }] }),
      row({ uuid: 't1', role: 'tool', tool_call_id: 'c1', name: 'telegram_list_chats', content: '[{"id":1}]' }),
      row({ uuid: 'a2', role: 'assistant', content: 'You have 1 chat.' }),
    ]);

    expect(messages).toHaveLength(2);
    const reply = asAssistant(messages[1]);
    expect(reply.parts).toEqual([{ type: 'text', text: 'You have 1 chat.' }]);
    expect(JSON.stringify(reply)).not.toContain('"id":1}]"');
    expect(reply.toolCalls).toEqual([
      {
        id: 'a1:0',
        tool: 'telegram_list_chats',
        args: {},
        status: 'done',
        result: '[{"id":1}]',
      },
    ]);
  });

  it('marks a failed tool call and a call that never answered', () => {
    const [, reply] = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({
        uuid: 'a1',
        role: 'assistant',
        content: 'Tried.',
        tool_calls: [
          { id: 'c1', function: { name: 'gmail_search', arguments: '{"q":"x"}' } },
          { id: 'c2', name: 'gmail_send', arguments: { to: 'a' } },
        ],
      }),
      row({ uuid: 't1', role: 'tool', tool_call_id: 'c1', name: 'gmail_search', content: "Tool 'gmail_search' failed: 401" }),
    ]);

    const calls = asAssistant(reply).toolCalls!;
    expect(calls.map((c) => [c.tool, c.status])).toEqual([
      ['gmail_search', 'error'],
      ['gmail_send', 'running'],
    ]);
    expect(calls[0].args).toEqual({ q: 'x' });
    expect(calls[1].args).toEqual({ to: 'a' });
  });

  it('turns a render_ui result into an artifact part placed before the words', () => {
    const [, reply] = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'chart please' }),
      row({ uuid: 'a1', role: 'assistant', tool_calls: [{ id: 'c1', function: { name: 'render_ui', arguments: '{}' } }] }),
      row({
        uuid: 't1',
        role: 'tool',
        tool_call_id: 'c1',
        name: 'render_ui',
        content: JSON.stringify({ jsx: '<Card/>', title: 'Sales' }),
      }),
      row({ uuid: 'a2', role: 'assistant', content: 'Here it is.' }),
    ]);

    const parts = asAssistant(reply).parts;
    expect(parts).toHaveLength(2);
    expect(parts[0]).toMatchObject({
      type: 'tool-call',
      toolName: AI_ARTIFACT_TOOL_NAME,
      args: { jsx: '<Card/>', title: 'Sales', sourceTool: 'render_ui' },
    });
    expect(parts[1]).toEqual({ type: 'text', text: 'Here it is.' });
    // render_ui draws its own block, so it is not on the tool line
    expect(asAssistant(reply).toolCalls ?? []).toEqual([]);
  });

  it('recognises a nameless stored view by its { jsx } shape and ignores nameless plumbing', () => {
    const messages = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({ uuid: 't1', role: 'tool', tool_call_id: 'c1', content: JSON.stringify({ jsx: '<Badge/>' }) }),
      row({ uuid: 't2', role: 'tool', tool_call_id: 'c2', content: 'dataset_a, dataset_b' }),
    ]);

    expect(messages).toHaveLength(2);
    const tail = asAssistant(messages[1]);
    expect(tail.parts).toHaveLength(1);
    expect(tail.parts[0]).toMatchObject({ toolName: AI_ARTIFACT_TOOL_NAME, args: { jsx: '<Badge/>' } });
  });

  it('draws a delegation card with its outcome', () => {
    const [, done, , failed] = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({
        uuid: 'a1',
        role: 'assistant',
        content: 'Delegating.',
        tool_calls: [{ id: 'd1', function: { name: 'task', arguments: '{"subagent_type":"code-runner","description":"Build xlsx"}' } }],
      }),
      row({ uuid: 't1', role: 'tool', tool_call_id: 'd1', name: 'task', content: 'Built.' }),
      row({ uuid: 'u2', role: 'user', content: 'again' }),
      row({
        uuid: 'a2',
        role: 'assistant',
        content: 'Delegating again.',
        tool_calls: [{ id: 'd2', function: { name: 'task', arguments: '{}' } }],
      }),
    ]);

    expect(asAssistant(done).parts[0]).toMatchObject({
      toolName: AI_DELEGATION_TOOL_NAME,
      args: { subagentType: 'code-runner', description: 'Build xlsx', status: 'done' },
    });
    // No stored answer: the run ended without the subagent coming back.
    expect(asAssistant(failed).parts[0]).toMatchObject({
      toolName: AI_DELEGATION_TOOL_NAME,
      args: { status: 'failed' },
    });
  });

  it('reads the task list from write_todos and keeps the latest', () => {
    const [, reply] = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({
        uuid: 'a1',
        role: 'assistant',
        tool_calls: [{ function: { name: 'write_todos', arguments: JSON.stringify({ todos: [{ content: 'one' }] }) } }],
        content: 'Step 1.',
      }),
      row({
        uuid: 'a2',
        role: 'assistant',
        tool_calls: [
          { function: { name: 'write_todos', arguments: JSON.stringify({ todos: [{ content: 'one', status: 'completed' }, { content: 'two' }] }) } },
        ],
        content: 'Step 2.',
      }),
    ]);

    expect(asAssistant(reply).todos).toEqual([
      { content: 'one', status: 'completed' },
      { content: 'two', status: 'pending' },
    ]);
  });

  it('drops an assistant turn that only called tools and never spoke', () => {
    const messages = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({ uuid: 'a1', role: 'assistant', content: '' }),
      row({ uuid: 'u2', role: 'user', content: 'hello?' }),
    ]);
    expect(messages.map((m) => m.uuid)).toEqual(['u1', 'u2']);
  });

  it('keeps a file-only reply', () => {
    const messages = toTranscript([
      row({ uuid: 'u1', role: 'user', content: 'q' }),
      row({
        uuid: 'a1',
        role: 'assistant',
        attachments: [{ uuid: 'f', filename: 'r.xlsx', content_type: 'application/vnd.ms-excel', status: 'ready' } as AIAttachmentRead],
      }),
    ]);
    expect(messages).toHaveLength(2);
    expect(messages[1].attachments).toHaveLength(1);
  });

  it('survives garbage in tool_calls', () => {
    expect(() =>
      toTranscript([
        row({ uuid: 'a1', role: 'assistant', content: 'x', tool_calls: [null, 1, 'str', {}, { function: 'nope' }] as never }),
        row({ uuid: 'a2', role: 'assistant', content: 'y', tool_calls: 'not an array' as never }),
      ]),
    ).not.toThrow();
  });
});
