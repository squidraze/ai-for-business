import { describe, expect, it } from 'vitest';

import type { AIMessageRead } from '@/lib/api/types';

import {
  describeRawHistory,
  describeTranscript,
  describeTurnShape,
  emptyBubbles,
  isMissing,
  longestAssistantStreak,
  shortUuid,
  trailingRole,
  verdictFor,
} from './diagnostics';
import type { AssistantMessage, ChatMessage, UserMessage } from './types';

const user = (uuid: string, text = 'hi'): UserMessage => ({
  id: uuid,
  uuid,
  role: 'user',
  text,
  attachments: [],
  createdAt: '2026-11-30T10:00:00Z',
  status: 'sent',
});

const assistant = (uuid: string, parts: AssistantMessage['parts']): AssistantMessage => ({
  id: uuid,
  uuid,
  role: 'assistant',
  parts,
  attachments: [],
  createdAt: '2026-11-30T10:00:00Z',
  status: 'complete',
});

describe('shortUuid', () => {
  it('shortens long ids and keeps short ones', () => {
    expect(shortUuid('0123456789abcdef')).toBe('..89abcdef');
    expect(shortUuid('abc')).toBe('abc');
    expect(shortUuid(null)).toBe('-');
    expect(shortUuid(undefined)).toBe('-');
    expect(shortUuid('')).toBe('-');
  });
});

describe('describeRawHistory', () => {
  it('describes shapes without content', () => {
    const items = [
      { uuid: 'u1', role: 'user', content: 'secret text', created_at: '' },
      {
        uuid: 't1',
        role: 'tool',
        content: '{}',
        tool_call_id: 'c1',
        name: 'render_ui',
        created_at: '',
      },
      {
        uuid: 'a1',
        role: 'assistant',
        content: null,
        tool_calls: [{}],
        sibling_count: 2,
        created_at: '',
        attachments: [
          { uuid: 'f1', download_url: 'https://x' },
          { uuid: 'f2', download_url: null },
        ],
      },
    ] as unknown as AIMessageRead[];

    const lines = describeRawHistory(items);
    expect(lines).toEqual([
      'user u1 11ch',
      'tool t1 2ch tool_result:render_ui',
      'assistant a1 0ch tool_calls siblings:2 att:2 urls:1',
    ]);
    expect(lines.join('\n')).not.toContain('secret');
  });
});

describe('describeTranscript', () => {
  it('counts chars, views and files', () => {
    const messages: ChatMessage[] = [
      user('u1', 'hello'),
      assistant('a1', [
        { type: 'text', text: 'abc' },
        { type: 'tool-call', toolCallId: 'x', toolName: 'render_ui', args: {} } as never,
      ]),
    ];
    expect(describeTranscript(messages)).toEqual(['user u1 5ch sent', 'assistant a1 3ch parts:2 views:1 complete']);
  });
});

describe('verdictFor / isMissing', () => {
  const items = [{ uuid: 'in-history' }] as AIMessageRead[];
  const messages = [user('on-screen')];

  it.each([
    [undefined, 'no-uuid-to-check', false],
    ['on-screen', 'on-screen', false],
    ['in-history', 'dropped-locally', true],
    ['nowhere', 'absent-from-history', true],
  ] as const)('%s → %s', (uuid, verdict, missing) => {
    const result = verdictFor(uuid, items, messages);
    expect(result).toBe(verdict);
    expect(isMissing(result)).toBe(missing);
  });
});

describe('emptyBubbles', () => {
  it('finds assistant turns whose every part renders nothing', () => {
    const messages: ChatMessage[] = [
      assistant('blank-text', [{ type: 'text', text: '   ' }]),
      assistant('empty-artifact', [
        { type: 'tool-call', toolCallId: 'x', toolName: '__ai_artifact__', args: { jsx: '' } } as never,
      ]),
      assistant('good', [{ type: 'text', text: 'hi' }]),
      assistant('no-parts', []),
      assistant('a-block', [{ type: 'tool-call', toolCallId: 'y', toolName: 'stats', args: {} } as never]),
      user('u'),
    ];
    expect(emptyBubbles(messages)).toEqual(['..ank-text parts:text', '..artifact parts:view']);
  });
});

describe('turn shape helpers', () => {
  const messages = [user('1'), assistant('2', []), assistant('3', []), user('4'), assistant('5', [])];

  it('describeTurnShape', () => {
    expect(describeTurnShape(messages)).toBe('u a a u a');
    expect(describeTurnShape([])).toBe('');
  });

  it('longestAssistantStreak', () => {
    expect(longestAssistantStreak(messages)).toBe(2);
    expect(longestAssistantStreak([])).toBe(0);
  });

  it('trailingRole', () => {
    expect(trailingRole(messages)).toBe('assistant');
    expect(trailingRole([user('x')])).toBe('user');
    expect(trailingRole([])).toBe('none');
  });
});
