import { afterEach, describe, expect, it } from 'vitest';

import { applyLocale, getHostLocale, i18n, languageFromLocale, t } from './index';
import en from './locales/en.json';
import ru from './locales/ru.json';
import uz from './locales/uz.json';

type Tree = { [key: string]: string | Tree };

/** Flatten nested bundles to dotted keys. */
function flatten(tree: Tree, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === 'string') out[path] = value;
    else Object.assign(out, flatten(value, path));
  }
  return out;
}

const PLURAL_SUFFIX = /_(zero|one|two|few|many|other)$/;
/** Plural forms legitimately differ per language (ru has _few/_many, en does not). */
const stripPlural = (key: string) => key.replace(PLURAL_SUFFIX, '');

const bundles = { en: flatten(en as Tree), ru: flatten(ru as Tree), uz: flatten(uz as Tree) };
const baseKeys = (bundle: Record<string, string>) => new Set(Object.keys(bundle).map(stripPlural));

const placeholders = (text: string) => [...text.matchAll(/\{\{\s*(\w+)[^}]*\}\}/g)].map((m) => m[1]).sort();

describe('locale bundles', () => {
  const enKeys = baseKeys(bundles.en);

  it.each(['ru', 'uz'] as const)('%s has every English key', (lang) => {
    const keys = baseKeys(bundles[lang]);
    const missing = [...enKeys].filter((key) => !keys.has(key));
    expect(missing).toEqual([]);
  });

  it.each(['ru', 'uz'] as const)('%s has no keys English lacks', (lang) => {
    const extra = [...baseKeys(bundles[lang])].filter((key) => !enKeys.has(key));
    expect(extra).toEqual([]);
  });

  it.each(['en', 'ru', 'uz'] as const)('%s has no empty strings', (lang) => {
    const empty = Object.entries(bundles[lang])
      .filter(([, value]) => value.trim() === '')
      .map(([key]) => key);
    expect(empty).toEqual([]);
  });

  it.each(['ru', 'uz'] as const)('%s keeps the same {{placeholders}} as English', (lang) => {
    const mismatched: string[] = [];
    for (const [key, english] of Object.entries(bundles.en)) {
      const base = stripPlural(key);
      // Compare against the same plural form, or any form of the same base key.
      const candidates = Object.entries(bundles[lang]).filter(([k]) => k === key || stripPlural(k) === base);
      const expected = placeholders(english).filter((name) => name !== 'count');
      for (const [otherKey, text] of candidates) {
        const actual = placeholders(text).filter((name) => name !== 'count');
        if (JSON.stringify([...new Set(actual)]) !== JSON.stringify([...new Set(expected)])) {
          mismatched.push(`${otherKey}: en ${JSON.stringify(expected)} vs ${JSON.stringify(actual)}`);
        }
      }
    }
    expect(mismatched).toEqual([]);
  });
});

describe('t() keys used in source', () => {
  // Every source file, as text. `import.meta.glob` keeps this Vite-native (no node:fs).
  const sources = import.meta.glob(['/src/**/*.{ts,tsx}', '!/src/**/*.test.{ts,tsx}', '!/src/test/**'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>;

  /** `t('a.b')`, `translate("a.b")`, `t(\`a.b\`)` without interpolation. */
  const CALL = /\b(?:t|translate)\(\s*(['"`])([A-Za-z0-9_.]+)\1/g;

  const used = new Map<string, string>();
  for (const [file, text] of Object.entries(sources)) {
    for (const match of text.matchAll(CALL)) used.set(match[2], file);
  }

  it('finds a reasonable number of call sites (the scan works)', () => {
    expect(Object.keys(sources).length).toBeGreaterThan(50);
    expect(used.size).toBeGreaterThan(50);
  });

  it('every literal key exists in en.json (or as a plural family)', () => {
    const enKeys = new Set(Object.keys(bundles.en));
    const missing = [...used.entries()]
      .filter(([key]) => !enKeys.has(key) && !enKeys.has(`${key}_one`) && !enKeys.has(`${key}_other`))
      .map(([key, file]) => `${key} (${file})`);
    expect(missing).toEqual([]);
  });
});

describe('languageFromLocale', () => {
  it.each([
    ['ru-RU', 'ru'],
    ['uz-Latn-UZ', 'uz'],
    ['uz_UZ', 'uz'],
    ['EN-us', 'en'],
    ['de-DE', 'en'],
    ['', 'en'],
    [null, 'en'],
    [undefined, 'en'],
  ])('%s → %s', (locale, language) => {
    expect(languageFromLocale(locale)).toBe(language);
  });
});

describe('applyLocale', () => {
  afterEach(async () => {
    applyLocale('en-US');
    await i18n.changeLanguage('en');
  });

  it('switches the UI language, the html lang and the formatting locale', () => {
    applyLocale('ru-RU');
    expect(i18n.language).toBe('ru');
    expect(document.documentElement.lang).toBe('ru');
    expect(getHostLocale()).toBe('ru-RU');
    expect(t('approval.approve')).toBe(ru.approval.approve);
  });

  it('ignores an empty locale', () => {
    applyLocale('uz-UZ');
    applyLocale('');
    applyLocale(null);
    expect(i18n.language).toBe('uz');
  });

  it('picks English plural forms by count', () => {
    expect(t('emptyThread.attention.count', { count: 1 })).toBe('1 item');
    expect(t('emptyThread.attention.count', { count: 3 })).toBe('3 items');
    expect(t('toolCalls.used' as never, { count: 1 })).not.toBe(t('toolCalls.used' as never, { count: 2 }));
  });

  it('picks Russian plural forms by count (one / few / many)', async () => {
    await i18n.changeLanguage('ru');
    const forms = [1, 2, 5].map((count) =>
      t('emptyThread.attention.count', { count }).replace(/\d+/g, '#'),
    );
    expect(forms).toEqual(['# пункт', '# пункта', '# пунктов']);
  });

  it('falls back to English for a missing key', async () => {
    await i18n.changeLanguage('uz');
    expect(t('nonexistent.key' as never)).toBe('nonexistent.key');
    expect(t('approval.approve')).toBe(uz.approval.approve);
  });
});
