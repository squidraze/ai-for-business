import { afterEach, describe, expect, it } from 'vitest';

import { i18n } from '@/i18n';

import { STARTERS_SHOWN, pickChatStarters } from './starters';

afterEach(async () => {
  await i18n.changeLanguage('en');
});

describe('pickChatStarters', () => {
  it('returns STARTERS_SHOWN chips with unique ids', () => {
    const starters = pickChatStarters(new Date(2026, 10, 30));
    expect(starters).toHaveLength(STARTERS_SHOWN);
    expect(new Set(starters.map((s) => s.id)).size).toBe(STARTERS_SHOWN);
  });

  it('translates every label and prompt (no raw keys leak through)', () => {
    for (const starter of pickChatStarters()) {
      expect(starter.label).not.toMatch(/^starters\./);
      expect(starter.prompt).not.toMatch(/^starters\./);
      expect(starter.label.length).toBeGreaterThan(0);
      expect(starter.prompt.length).toBeGreaterThan(starter.label.length);
    }
  });

  it('fills {{today}} with the local date, zero-padded', () => {
    const starters = pickChatStarters(new Date(2026, 0, 5, 23, 59));
    const emails = starters.find((s) => s.id === 'emails_today');
    expect(emails?.prompt).toContain('2026-01-05');
    for (const starter of starters) expect(starter.prompt).not.toContain('{{');
  });

  it('follows the current UI language at call time', async () => {
    const english = pickChatStarters()[0].label;
    await i18n.changeLanguage('ru');
    const russian = pickChatStarters()[0].label;
    expect(russian).not.toBe(english);
    expect(russian).toMatch(/[а-яё]/i);
  });
});
