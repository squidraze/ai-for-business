/**
 * The small module-level stores in chat/: companies, the send queue and the
 * attention feed's time helper. Each test re-imports a fresh copy.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

beforeEach(() => {
  vi.resetModules();
});

describe('companies', () => {
  const A = { uuid: 'a', name: 'Alpha' };
  const B = { uuid: 'b', name: 'Beta' };

  it('selects the host default when it is one of the choices', async () => {
    const companies = await import('./companies');
    companies.initCompanies([A, B], 'b');
    expect(companies.getCompanyForNewThread()).toBe('b');
  });

  it('falls back to the first choice when the default is not offered', async () => {
    const companies = await import('./companies');
    companies.initCompanies([A, B], 'zzz');
    expect(companies.getCompanyForNewThread()).toBe('a');
  });

  it('sends no company with fewer than two choices', async () => {
    const companies = await import('./companies');
    companies.initCompanies([A], 'a');
    expect(companies.getCompanyForNewThread()).toBeUndefined();
    companies.initCompanies(undefined, 'a');
    expect(companies.getCompanyForNewThread()).toBeUndefined();
  });

  it('filters out malformed choices', async () => {
    const companies = await import('./companies');
    companies.initCompanies(
      [A, { uuid: '', name: 'blank' }, null as never, { uuid: 3 } as never, B],
      'a',
    );
    expect(companies.getCompanyForNewThread()).toBe('a');
    companies.selectCompany('b');
    expect(companies.getCompanyForNewThread()).toBe('b');
  });

  it('ignores a selection that is not one of the choices', async () => {
    const companies = await import('./companies');
    companies.initCompanies([A, B], 'a');
    companies.selectCompany('evil');
    expect(companies.getCompanyForNewThread()).toBe('a');
  });

  it('stores the open conversation company only when it has a uuid', async () => {
    const companies = await import('./companies');
    const { renderHook, act } = await import('@testing-library/react');
    const { result } = renderHook(() => companies.useCompanies());
    act(() => companies.setConversationCompany(A));
    expect(result.current.conversationCompany).toEqual(A);
    act(() => companies.setConversationCompany({ uuid: '', name: 'x' }));
    expect(result.current.conversationCompany).toBeNull();
    act(() => companies.setConversationCompany(undefined));
    expect(result.current.conversationCompany).toBeNull();
  });
});

describe('queue', () => {
  const message = (text: string) => ({ text, attachments: [], fileUuids: [] });

  it('enqueues in order with unique ids', async () => {
    const queue = await import('./queue');
    const a = queue.enqueueMessage(message('a'));
    const b = queue.enqueueMessage(message('b'));
    expect(a.id).not.toBe(b.id);
    expect(queue.hasQueued()).toBe(true);
    expect(queue.takeNextQueued()).toEqual({ message: a, afterCancel: false });
    expect(queue.takeNextQueued()).toEqual({ message: b, afterCancel: false });
    expect(queue.takeNextQueued()).toBeNull();
    expect(queue.hasQueued()).toBe(false);
  });

  it('promote moves a message to the head and flags the next take only', async () => {
    const queue = await import('./queue');
    queue.enqueueMessage(message('a'));
    const b = queue.enqueueMessage(message('b'));
    expect(queue.promoteQueuedMessage(b.id)).toBe(true);

    expect(queue.takeNextQueued()).toEqual({ message: b, afterCancel: true });
    expect(queue.takeNextQueued()?.afterCancel).toBe(false);
  });

  it('promote of an unknown id is a no-op', async () => {
    const queue = await import('./queue');
    queue.enqueueMessage(message('a'));
    expect(queue.promoteQueuedMessage('nope')).toBe(false);
    expect(queue.takeNextQueued()?.afterCancel).toBe(false);
  });

  it('remove and clear', async () => {
    const queue = await import('./queue');
    const a = queue.enqueueMessage(message('a'));
    const b = queue.enqueueMessage(message('b'));
    queue.removeQueuedMessage(a.id);
    expect(queue.takeNextQueued()?.message).toEqual(b);

    const c = queue.enqueueMessage(message('c'));
    queue.promoteQueuedMessage(c.id);
    queue.clearQueue();
    expect(queue.hasQueued()).toBe(false);
    // clear also forgets the pending "send now"
    queue.enqueueMessage(message('d'));
    expect(queue.takeNextQueued()?.afterCancel).toBe(false);
  });

  it('notifies React subscribers', async () => {
    const queue = await import('./queue');
    const { renderHook, act } = await import('@testing-library/react');
    const { result } = renderHook(() => queue.useQueuedMessages());
    expect(result.current).toEqual([]);
    act(() => {
      queue.enqueueMessage(message('a'));
    });
    expect(result.current.map((m) => m.text)).toEqual(['a']);
  });
});

describe('shortTimeAgo', () => {
  const now = new Date('2026-11-30T12:00:00Z');

  it.each([
    ['2026-11-30T11:59:30Z', 'just now'],
    ['2026-11-30T11:55:00Z', '5m ago'],
    ['2026-11-30T09:00:00Z', '3h ago'],
    ['2026-11-28T12:00:00Z', '2d ago'],
    ['2026-11-16T12:00:00Z', '2w ago'],
    ['2026-09-30T12:00:00Z', '2mo ago'],
    ['2024-11-30T12:00:00Z', '2y ago'],
    ['2026-12-05T12:00:00Z', 'in 5d'],
  ])('%s → %s', async (iso, expected) => {
    const { shortTimeAgo } = await import('./attention');
    expect(shortTimeAgo(iso, now)).toBe(expected);
  });

  it('reads a zone-less timestamp as UTC', async () => {
    const { shortTimeAgo } = await import('./attention');
    expect(shortTimeAgo('2026-11-30T10:00:00', now)).toBe('2h ago');
    expect(shortTimeAgo('2026-11-30T10:00:00+00:00', now)).toBe('2h ago');
  });

  it('is empty for blank or unparseable input', async () => {
    const { shortTimeAgo } = await import('./attention');
    expect(shortTimeAgo('', now)).toBe('');
    expect(shortTimeAgo('yesterday', now)).toBe('');
  });
});
