import { describe, expect, it } from 'vitest';

import { t } from '@/i18n';

import {
  RUN_CONNECTED_APP_TOOL,
  SEARCH_CONNECTED_APPS_TOOL,
  WRITE_TODOS_TOOL,
  connectedAppName,
  isToolLineCall,
  looksLikeToolFailure,
  parseConnectedAppCall,
  parseMaybeJson,
  readTodos,
  statusFromResult,
  toolCardName,
} from './toolCalls';

describe('isToolLineCall', () => {
  it.each(['render_ui', 'task', WRITE_TODOS_TOOL])('excludes %s, which draws its own block', (tool) => {
    expect(isToolLineCall(tool)).toBe(false);
  });

  it.each(['telegram_search', 'gmail_send', RUN_CONNECTED_APP_TOOL])('includes %s', (tool) => {
    expect(isToolLineCall(tool)).toBe(true);
  });
});

describe('parseMaybeJson', () => {
  it('parses a JSON string', () => {
    expect(parseMaybeJson('{"a":1}')).toEqual({ a: 1 });
    expect(parseMaybeJson('[1,2]')).toEqual([1, 2]);
  });

  it('returns a non-JSON string as is', () => {
    expect(parseMaybeJson('hello')).toBe('hello');
  });

  it('passes non-strings through untouched', () => {
    const value = { a: 1 };
    expect(parseMaybeJson(value)).toBe(value);
    expect(parseMaybeJson(null)).toBeNull();
    expect(parseMaybeJson(undefined)).toBeUndefined();
  });
});

describe('looksLikeToolFailure', () => {
  it.each([
    "Tool 'search_emails' failed: timeout",
    "Chart 'driver_fuel_usage' failed to run: 400",
    "Tool 'send_message' requires human approval but no channel exists",
    '{"error":"boom"}',
    '{"is_error":true}',
  ])('flags %s', (content) => {
    expect(looksLikeToolFailure(content)).toBe(true);
  });

  it('flags error objects', () => {
    expect(looksLikeToolFailure({ error: 'nope' })).toBe(true);
    expect(looksLikeToolFailure({ is_error: true })).toBe(true);
  });

  it.each([
    ['plain prose', 'Found 3 chats'],
    ['prose mentioning failure later', "The Tool 'x' failed: is quoted here"],
    ['lowercase prefix', "tool 'x' failed: no"],
    ['an empty error', '{"error":""}'],
    ['is_error false', { is_error: false }],
    ['an array', [{ error: 'x' }]],
    ['null', null],
    ['a number', 42],
  ])('does not flag %s', (_label, content) => {
    expect(looksLikeToolFailure(content)).toBe(false);
  });

  it('drives statusFromResult', () => {
    expect(statusFromResult("Tool 'x' failed: y")).toBe('error');
    expect(statusFromResult('ok')).toBe('done');
  });
});

describe('readTodos', () => {
  it('reads a bare array', () => {
    expect(readTodos([{ content: 'Read inbox', status: 'completed' }])).toEqual([
      { content: 'Read inbox', status: 'completed' },
    ]);
  });

  it('reads { todos } and a JSON string of it', () => {
    const raw = { todos: [{ content: 'A', status: 'in_progress' }] };
    expect(readTodos(raw)).toEqual([{ content: 'A', status: 'in_progress' }]);
    expect(readTodos(JSON.stringify(raw))).toEqual([{ content: 'A', status: 'in_progress' }]);
  });

  it('defaults a missing status to pending', () => {
    expect(readTodos([{ content: 'A' }])).toEqual([{ content: 'A', status: 'pending' }]);
    expect(readTodos([{ content: 'A', status: 3 }])).toEqual([{ content: 'A', status: 'pending' }]);
  });

  it('drops malformed and blank entries', () => {
    expect(readTodos([null, 1, { content: '' }, { content: '   ' }, { content: 7 }, { content: 'ok' }])).toEqual([
      { content: 'ok', status: 'pending' },
    ]);
  });

  it.each([
    ['null', null],
    ['a string', 'not json'],
    ['an object without todos', { items: [] }],
    ['todos that is not a list', { todos: 'x' }],
  ])('returns null for %s', (_label, raw) => {
    expect(readTodos(raw)).toBeNull();
  });

  it('returns an empty list (not null) for an empty array', () => {
    expect(readTodos([])).toEqual([]);
  });
});

describe('connectedAppName', () => {
  it.each([
    ['google-calendar', 'Google Calendar'],
    ['google-mail', 'Gmail'],
    ['quickbooks', 'QuickBooks'],
    ['hubspot', 'HubSpot'],
  ])('keeps the brand spelling of %s', (id, name) => {
    expect(connectedAppName(id)).toBe(name);
  });

  it.each([
    ['moy-sklad', 'Moy Sklad'],
    ['bitrix24', 'Bitrix24'],
    ['retail_crm', 'Retail Crm'],
    ['a--b__c', 'A B C'],
  ])('title-cases an unknown slug %s', (id, name) => {
    expect(connectedAppName(id)).toBe(name);
  });

  it('does not treat Object.prototype keys as brands', () => {
    expect(connectedAppName('constructor')).toBe('Constructor');
    expect(connectedAppName('toString')).toBe('ToString');
  });
});

describe('parseConnectedAppCall', () => {
  it('splits app and action from args.tool', () => {
    expect(parseConnectedAppCall(RUN_CONNECTED_APP_TOOL, { tool: 'google-calendar__list-events' })).toEqual({
      integrationId: 'google-calendar',
      app: 'Google Calendar',
      action: 'List events',
    });
  });

  it('reads JSON-string args', () => {
    expect(
      parseConnectedAppCall(RUN_CONNECTED_APP_TOOL, JSON.stringify({ tool: 'notion__create_page' })),
    ).toMatchObject({ app: 'Notion', action: 'Create page' });
  });

  it('allows an empty action', () => {
    expect(parseConnectedAppCall(RUN_CONNECTED_APP_TOOL, { tool: 'slack__' })).toEqual({
      integrationId: 'slack',
      app: 'Slack',
      action: '',
    });
  });

  it.each([
    ['another tool', 'telegram_send', { tool: 'a__b' }],
    ['no separator', RUN_CONNECTED_APP_TOOL, { tool: 'google-calendar' }],
    ['a leading separator', RUN_CONNECTED_APP_TOOL, { tool: '__list' }],
    ['a non-string tool', RUN_CONNECTED_APP_TOOL, { tool: 3 }],
    ['no args', RUN_CONNECTED_APP_TOOL, null],
    ['garbage args', RUN_CONNECTED_APP_TOOL, 'not json'],
  ])('returns null for %s', (_label, tool, args) => {
    expect(parseConnectedAppCall(tool, args)).toBeNull();
  });
});

describe('toolCardName', () => {
  it('names the connected-app search with a translated label', () => {
    expect(toolCardName(SEARCH_CONNECTED_APPS_TOOL, {})).toBe(t('toolCalls.searchConnectedApps'));
  });

  it('reads "App · Action" for a connected-app call', () => {
    expect(toolCardName(RUN_CONNECTED_APP_TOOL, { tool: 'google-sheets__append-row' })).toBe(
      'Google Sheets · Append row',
    );
  });

  it('reads just the app when the action is empty', () => {
    expect(toolCardName(RUN_CONNECTED_APP_TOOL, { tool: 'zoom__' })).toBe('Zoom');
  });

  it('turns any other snake_case tool into a sentence', () => {
    expect(toolCardName('get_company_overview', null)).toBe('Get company overview');
    expect(toolCardName('telegram-list-chats', null)).toBe('Telegram list chats');
  });

  it('falls back when the name is empty', () => {
    expect(toolCardName('', null)).toBe(t('toolCalls.fallbackName'));
    expect(toolCardName('___', null)).toBe(t('toolCalls.fallbackName'));
  });
});
