import { readdirSync, readFileSync, statSync } from 'fs';
import { join, relative } from 'path';

import i18n, { LANGUAGES, currentLanguage, setLanguage } from './index';
import en from './locales/en.json';
import ru from './locales/ru.json';
import uz from './locales/uz.json';

type Tree = { [key: string]: string | Tree };

function flatten(tree: Tree, prefix = '', out: Record<string, unknown> = {}): Record<string, unknown> {
  for (const [key, value] of Object.entries(tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === 'object') flatten(value, path, out);
    else out[path] = value;
  }
  return out;
}

const PLURAL = /_(zero|one|two|few|many|other)$/;
const baseKey = (key: string) => key.replace(PLURAL, '');
const LOCALES: Record<string, Record<string, unknown>> = {
  en: flatten(en as Tree),
  ru: flatten(ru as Tree),
  uz: flatten(uz as Tree),
};
const baseKeys = (lang: string) => new Set(Object.keys(LOCALES[lang]).map(baseKey));
const variables = (text: string) =>
  [...new Set([...text.matchAll(/\{\{\s*(\w+)\s*\}\}/g)].map((match) => match[1]))].sort();

describe('locale files', () => {
  it('cover exactly the supported languages', () => {
    expect([...LANGUAGES].sort()).toEqual(Object.keys(LOCALES).sort());
  });

  const pairs = (['en', 'ru', 'uz'] as const).flatMap((a) =>
    (['en', 'ru', 'uz'] as const).filter((b) => b !== a).map((b) => [a, b] as const),
  );

  it.each(pairs)('every key in %s exists in %s (plural suffixes ignored)', (from, to) => {
    const target = baseKeys(to);
    const missing = [...baseKeys(from)].filter((key) => !target.has(key));
    expect(missing).toEqual([]);
  });

  it.each(Object.keys(LOCALES))('%s has no empty or non-string values', (lang) => {
    const bad = Object.entries(LOCALES[lang])
      .filter(([, value]) => typeof value !== 'string' || !value.trim())
      .map(([key]) => key);
    expect(bad).toEqual([]);
  });

  it.each(Object.keys(LOCALES))('%s has every plural form its language needs', (lang) => {
    const needed = new Intl.PluralRules(lang).resolvedOptions().pluralCategories;
    const forms: Record<string, Set<string>> = {};
    for (const key of Object.keys(LOCALES[lang])) {
      const match = PLURAL.exec(key);
      if (match) (forms[baseKey(key)] ??= new Set()).add(match[1]);
    }
    const incomplete = Object.entries(forms)
      .filter(([, have]) => needed.some((category) => !have.has(category)))
      .map(([key, have]) => `${key}: has ${[...have].join(',')}, needs ${needed.join(',')}`);
    expect(incomplete).toEqual([]);
  });

  it.each(['ru', 'uz'])('%s uses the same {{variables}} as en', (lang) => {
    const mismatched: string[] = [];
    for (const [key, text] of Object.entries(LOCALES.en)) {
      const other = LOCALES[lang][key];
      if (typeof text !== 'string' || typeof other !== 'string') continue;
      if (variables(text).join() !== variables(other).join()) mismatched.push(key);
    }
    // Plural forms: compare each form against en's `_other`.
    for (const [key, text] of Object.entries(LOCALES[lang])) {
      const match = PLURAL.exec(key);
      const reference = match ? LOCALES.en[`${baseKey(key)}_other`] : undefined;
      if (typeof reference !== 'string' || typeof text !== 'string') continue;
      if (variables(text).some((name) => !variables(reference).includes(name))) mismatched.push(key);
    }
    expect(mismatched).toEqual([]);
  });
});

describe('t() keys used in the code', () => {
  const srcRoot = join(__dirname, '..', '..');
  const files: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) files.push(path);
    }
  };
  walk(srcRoot);

  const known = new Set([...Object.keys(LOCALES.en), ...baseKeys('en')]);
  const used: { file: string; key: string }[] = [];
  for (const file of files) {
    const source = readFileSync(file, 'utf8');
    // t('a.b') / i18n.t("a.b") with a literal key; template literals are dynamic and skipped.
    for (const match of source.matchAll(/\bt\(\s*(['"])([^'"`$\n]+?)\1/g)) {
      used.push({ file: relative(srcRoot, file), key: match[2] });
    }
  }

  it('finds the translation calls (scanner sanity check)', () => {
    expect(used.length).toBeGreaterThan(100);
  });

  it('every literal key exists in en.json', () => {
    const missing = used.filter(({ key }) => !known.has(key)).map(({ file, key }) => `${file}: ${key}`);
    expect(missing).toEqual([]);
  });
});

describe('i18n runtime', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('starts in English under the test device locale and falls back to English', () => {
    expect(currentLanguage()).toBe('en');
    expect(i18n.t('common.retry')).toBe('Retry');
  });

  it('switches language, persists it and pluralises per language', async () => {
    await setLanguage('ru');
    expect(currentLanguage()).toBe('ru');
    expect(i18n.t('common.retry')).toBe(LOCALES.ru['common.retry']);
    expect(i18n.t('billz.card.shops', { count: 1 })).toBe(
      (LOCALES.ru['billz.card.shops_one'] as string).replace('{{count}}', '1'),
    );
    expect(i18n.t('billz.card.shops', { count: 5 })).toBe(
      (LOCALES.ru['billz.card.shops_many'] as string).replace('{{count}}', '5'),
    );
    const SecureStore = jest.requireMock('expo-secure-store') as { setItemAsync: jest.Mock };
    expect(SecureStore.setItemAsync).toHaveBeenCalledWith(expect.any(String), 'ru');
  });
});
