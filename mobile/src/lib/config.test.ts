import { readFileSync } from 'fs';
import { join } from 'path';

type Config = typeof import('./config');

const ENV_DEFAULTS: Record<string, [keyof Config, number]> = {
  EXPO_PUBLIC_STATE_FADE_MS: ['STATE_FADE_MS', 800],
  EXPO_PUBLIC_SKELETON_SHIMMER_MS: ['SKELETON_SHIMMER_MS', 1200],
  EXPO_PUBLIC_SHEET_OPEN_MS: ['SHEET_OPEN_MS', 300],
  EXPO_PUBLIC_SHEET_CLOSE_MS: ['SHEET_CLOSE_MS', 250],
  EXPO_PUBLIC_DIALOG_FADE_MS: ['DIALOG_FADE_MS', 180],
  EXPO_PUBLIC_SEGMENT_SLIDE_MS: ['SEGMENT_SLIDE_MS', 260],
  EXPO_PUBLIC_SWITCH_TOGGLE_MS: ['SWITCH_TOGGLE_MS', 300],
  EXPO_PUBLIC_SCREEN_FADE_MS: ['SCREEN_FADE_MS', 800],
  EXPO_PUBLIC_API_TIMEOUT_MS: ['API_TIMEOUT_MS', 15_000],
  EXPO_PUBLIC_UPLOAD_TIMEOUT_MS: ['UPLOAD_TIMEOUT_MS', 120_000],
  EXPO_PUBLIC_SLOW_LOADING_MS: ['SLOW_LOADING_MS', 8_000],
  EXPO_PUBLIC_PENDING_POLL_MS: ['PENDING_POLL_MS', 60_000],
};

const ORIGINAL_ENV = process.env;

/** Loads a fresh copy of config.ts with exactly these EXPO_PUBLIC_ variables set. */
function loadConfig(env: Record<string, string | undefined> = {}): Config {
  const clean = Object.fromEntries(Object.entries(ORIGINAL_ENV).filter(([key]) => !key.startsWith('EXPO_PUBLIC_')));
  process.env = { ...clean, ...env } as NodeJS.ProcessEnv;
  let config!: Config;
  jest.isolateModules(() => {
    config = require('./config');
  });
  return config;
}

afterEach(() => {
  process.env = ORIGINAL_ENV;
});

describe('config defaults', () => {
  it.each(Object.entries(ENV_DEFAULTS))('%s defaults to the documented value', (_name, [key, value]) => {
    expect(loadConfig()[key]).toBe(value);
  });

  it('defaults the API URL to localhost and the Google ids to empty', () => {
    const config = loadConfig();
    expect(config.API_URL).toBe('http://localhost:8000');
    expect(config.GOOGLE_WEB_CLIENT_ID).toBe('');
    expect(config.GOOGLE_IOS_CLIENT_ID).toBe('');
  });

  it('keeps the loading budget consistent: slow hint before the request times out, upload longer', () => {
    const config = loadConfig();
    expect(config.SLOW_LOADING_MS).toBeLessThan(config.API_TIMEOUT_MS);
    expect(config.UPLOAD_TIMEOUT_MS).toBeGreaterThan(config.API_TIMEOUT_MS);
  });
});

describe('config from env', () => {
  it('reads numbers from env', () => {
    const config = loadConfig({ EXPO_PUBLIC_STATE_FADE_MS: ' 120 ', EXPO_PUBLIC_API_TIMEOUT_MS: '5000' });
    expect(config.STATE_FADE_MS).toBe(120);
    expect(config.API_TIMEOUT_MS).toBe(5000);
  });

  it('accepts 0 (e.g. animations off) but falls back on garbage and negatives', () => {
    expect(loadConfig({ EXPO_PUBLIC_STATE_FADE_MS: '0' }).STATE_FADE_MS).toBe(0);
    expect(loadConfig({ EXPO_PUBLIC_STATE_FADE_MS: 'fast' }).STATE_FADE_MS).toBe(800);
    expect(loadConfig({ EXPO_PUBLIC_STATE_FADE_MS: '' }).STATE_FADE_MS).toBe(800);
    expect(loadConfig({ EXPO_PUBLIC_STATE_FADE_MS: '-5' }).STATE_FADE_MS).toBe(800);
  });

  it('strips trailing slashes from the API URL and ignores a blank one', () => {
    expect(loadConfig({ EXPO_PUBLIC_API_URL: 'https://api.example.com///' }).API_URL).toBe('https://api.example.com');
    expect(loadConfig({ EXPO_PUBLIC_API_URL: '   ' }).API_URL).toBe('http://localhost:8000');
  });

  it('trims the Google client ids', () => {
    expect(loadConfig({ EXPO_PUBLIC_GOOGLE_WEB_CLIENT_ID: ' abc.apps ' }).GOOGLE_WEB_CLIENT_ID).toBe('abc.apps');
  });
});

describe('.env.example', () => {
  const example = readFileSync(join(__dirname, '../../.env.example'), 'utf8');
  const source = readFileSync(join(__dirname, 'config.ts'), 'utf8');
  const exampleValues = Object.fromEntries(
    example
      .split(/\r?\n/)
      .map((line) => /^\s*(EXPO_PUBLIC_[A-Z0-9_]+)=(.*)$/.exec(line))
      .filter((match): match is RegExpExecArray => !!match)
      .map((match) => [match[1], match[2].trim()]),
  );

  it('lists every EXPO_PUBLIC_ variable that config.ts reads', () => {
    const used = [...source.matchAll(/process\.env\.(EXPO_PUBLIC_[A-Z0-9_]+)/g)].map((match) => match[1]);
    expect(used.length).toBeGreaterThan(0);
    const missing = used.filter((name) => !(name in exampleValues));
    expect(missing).toEqual([]);
  });

  it.each(Object.entries(ENV_DEFAULTS))('%s in .env.example matches the default in config.ts', (name, [, value]) => {
    expect(exampleValues[name]).toBe(String(value));
  });
});
