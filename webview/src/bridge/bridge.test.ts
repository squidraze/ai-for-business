import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BRIDGE_PROTOCOL_VERSION } from './protocol';

// The bridge keeps its handler table and listening flag at module level, so
// each test gets a fresh copy.
type BridgeModule = typeof import('./bridge');
let bridge: BridgeModule;

beforeEach(async () => {
  vi.resetModules();
  bridge = await import('./bridge');
});

afterEach(() => {
  vi.useRealTimers();
  bridge.setDevHost(null);
});

/** Post a raw `message` event the way react-native-webview does on iOS. */
function postToWindow(data: unknown) {
  window.dispatchEvent(new MessageEvent('message', { data }));
}

describe('send', () => {
  it('posts a versioned JSON envelope to the native host', () => {
    const postMessage = vi.fn();
    window.ReactNativeWebView = { postMessage };

    bridge.send('haptic', { style: 'tap' });

    expect(postMessage).toHaveBeenCalledTimes(1);
    expect(JSON.parse(postMessage.mock.calls[0][0] as string)).toEqual({
      v: BRIDGE_PROTOCOL_VERSION,
      type: 'haptic',
      payload: { style: 'tap' },
    });
  });

  it('omits payload for payload-less messages', () => {
    const postMessage = vi.fn();
    window.ReactNativeWebView = { postMessage };

    bridge.send('open.list');

    const envelope = JSON.parse(postMessage.mock.calls[0][0] as string) as Record<string, unknown>;
    expect(envelope).toEqual({ v: BRIDGE_PROTOCOL_VERSION, type: 'open.list' });
    expect('payload' in envelope).toBe(false);
  });

  it('falls back to the dev host when there is no native host', () => {
    const devHost = vi.fn();
    bridge.setDevHost(devHost);

    bridge.send('open.url', { url: 'https://example.com' });

    expect(devHost).toHaveBeenCalledWith({
      v: BRIDGE_PROTOCOL_VERSION,
      type: 'open.url',
      payload: { url: 'https://example.com' },
    });
  });

  it('prefers the native host over the dev host', () => {
    const devHost = vi.fn();
    const postMessage = vi.fn();
    bridge.setDevHost(devHost);
    window.ReactNativeWebView = { postMessage };

    bridge.send('open.list');

    expect(postMessage).toHaveBeenCalledTimes(1);
    expect(devHost).not.toHaveBeenCalled();
  });

  it('is a silent no-op with neither host', () => {
    expect(() => bridge.send('open.list')).not.toThrow();
  });
});

describe('hasNativeHost', () => {
  it('reflects window.ReactNativeWebView', () => {
    expect(bridge.hasNativeHost()).toBe(false);
    window.ReactNativeWebView = { postMessage: vi.fn() };
    expect(bridge.hasNativeHost()).toBe(true);
  });
});

describe('incoming messages', () => {
  it('routes an envelope to the handlers for its type only', () => {
    const onTheme = vi.fn();
    const onInsets = vi.fn();
    bridge.on('theme.set', onTheme);
    bridge.on('insets.set', onInsets);

    bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'theme.set', payload: { theme: 'dark' } });

    expect(onTheme).toHaveBeenCalledWith({ theme: 'dark' });
    expect(onInsets).not.toHaveBeenCalled();
  });

  it('calls every subscriber of a type', () => {
    const a = vi.fn();
    const b = vi.fn();
    bridge.on('nav.back', a);
    bridge.on('nav.back', b);

    bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'nav.back' });

    expect(a).toHaveBeenCalledTimes(1);
    expect(b).toHaveBeenCalledTimes(1);
  });

  it('stops calling a handler once unsubscribed', () => {
    const handler = vi.fn();
    const off = bridge.on('nav.back', handler);
    off();

    bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'nav.back' });

    expect(handler).not.toHaveBeenCalled();
  });

  it('keeps dispatching to the rest when one handler throws', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const after = vi.fn();
    bridge.on('nav.back', () => {
      throw new Error('boom');
    });
    bridge.on('nav.back', after);

    expect(() => bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'nav.back' })).not.toThrow();
    expect(after).toHaveBeenCalledTimes(1);
    expect(consoleError).toHaveBeenCalled();
  });

  it('ignores an unknown type without throwing', () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(() =>
      bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'definitely.not.a.type', payload: 1 }),
    ).not.toThrow();
  });

  it('ignores an envelope of another protocol version', () => {
    const handler = vi.fn();
    bridge.on('nav.back', handler);

    bridge.receive({ v: 2 as typeof BRIDGE_PROTOCOL_VERSION, type: 'nav.back' });

    expect(handler).not.toHaveBeenCalled();
  });
});

describe('startBridge', () => {
  it('parses JSON strings posted to window', () => {
    bridge.startBridge();
    const handler = vi.fn();
    bridge.on('app.state', handler);

    postToWindow(
      JSON.stringify({ v: BRIDGE_PROTOCOL_VERSION, type: 'app.state', payload: { active: false } }),
    );

    expect(handler).toHaveBeenCalledWith({ active: false });
  });

  it('accepts already-parsed objects', () => {
    bridge.startBridge();
    const handler = vi.fn();
    bridge.on('app.state', handler);

    postToWindow({ v: BRIDGE_PROTOCOL_VERSION, type: 'app.state', payload: { active: true } });

    expect(handler).toHaveBeenCalledWith({ active: true });
  });

  it('listens on document too (Android delivers there)', () => {
    bridge.startBridge();
    const handler = vi.fn();
    bridge.on('nav.back', handler);

    document.dispatchEvent(
      new MessageEvent('message', {
        data: JSON.stringify({ v: BRIDGE_PROTOCOL_VERSION, type: 'nav.back' }),
      }),
    );

    expect(handler).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['malformed JSON', '{not json'],
    ['a JSON primitive', '42'],
    ['JSON without a version', JSON.stringify({ type: 'nav.back' })],
    ['an unrelated object', { source: 'react-devtools', payload: {} }],
    ['null', null],
  ])('ignores foreign traffic: %s', (_label, data) => {
    bridge.startBridge();
    const handler = vi.fn();
    bridge.on('nav.back', handler);

    expect(() => postToWindow(data)).not.toThrow();
    expect(handler).not.toHaveBeenCalled();
  });

  it('is idempotent: a second start does not double-deliver', () => {
    bridge.startBridge();
    bridge.startBridge();
    const handler = vi.fn();
    bridge.on('nav.back', handler);

    postToWindow({ v: BRIDGE_PROTOCOL_VERSION, type: 'nav.back' });

    expect(handler).toHaveBeenCalledTimes(1);
  });
});

describe('once', () => {
  it('resolves with the first matching payload and unsubscribes', async () => {
    const pending = bridge.once('init', 1000);
    bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'init', payload: { locale: 'ru' } });

    await expect(pending).resolves.toEqual({ locale: 'ru' });

    // A second init has nobody waiting on it: reported as unhandled, not delivered twice.
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'init', payload: { locale: 'en' } });
    expect(warn).toHaveBeenCalledWith('[bridge] unhandled message', 'init');
  });

  it('rejects after the timeout so nothing hangs forever', async () => {
    vi.useFakeTimers();
    const pending = bridge.once('init', 500);
    const assertion = expect(pending).rejects.toThrow(/Timed out waiting for "init"/);

    vi.advanceTimersByTime(500);

    await assertion;
  });

  it('a message after the timeout does not settle the promise twice', async () => {
    vi.useFakeTimers();
    const pending = bridge.once('init', 100);
    const settled = vi.fn();
    pending.then(settled, settled);

    vi.advanceTimersByTime(100);
    await Promise.resolve();
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, type: 'init', payload: {} });
    await Promise.resolve();

    expect(settled).toHaveBeenCalledTimes(1);
    expect(settled.mock.calls[0][0]).toBeInstanceOf(Error);
  });
});
