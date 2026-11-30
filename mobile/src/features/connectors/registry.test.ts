import { existsSync, readdirSync } from 'fs';
import { join } from 'path';

import { CONNECTORS } from './registry';

describe('connectors registry', () => {
  it('lists every integration that has screens', () => {
    const ids = CONNECTORS.map((c) => c.id);
    expect(ids).toEqual(
      expect.arrayContaining(['telegram', 'gmail', 'google_sheets', 'bitrix24', 'retailcrm', 'billz', 'moysklad', 'eskiz']),
    );
  });

  it('has unique ids', () => {
    const ids = CONNECTORS.map((c) => c.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it.each(CONNECTORS.map((c) => [c.id, c] as const))('%s has a backend-style id, a name and a Card', (_id, c) => {
    expect(c.id).toMatch(/^[a-z][a-z0-9_]*$/);
    expect(c.name.trim()).not.toBe('');
    expect(typeof c.Card).toBe('function');
  });

  it('every integration folder with a public index.ts is registered under its folder name', () => {
    const dir = join(__dirname, 'integrations');
    const folders = readdirSync(dir).filter((name) => existsSync(join(dir, name, 'index.ts')));
    const ids = new Set(CONNECTORS.map((c) => c.id));
    expect(folders.filter((name) => !ids.has(name))).toEqual([]);
  });
});
