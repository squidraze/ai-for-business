import { vi } from 'vitest';

import * as staticBridge from '@/bridge/bridge';
import { BRIDGE_PROTOCOL_VERSION, type BridgeEnvelope, type NativeToWebMessage } from '@/bridge/protocol';

type BridgeReceiver = Pick<typeof staticBridge, 'receive'>;

/**
 * Installs a fake `window.ReactNativeWebView` and records every envelope the page
 * posts. `messages(type)` reads back the payloads of one type, already parsed.
 *
 * A test that calls `vi.resetModules()` must pass the bridge module it imported
 * afterwards, or `deliver` reaches a stale copy nobody subscribed to.
 */
export function installNativeHost(bridge: BridgeReceiver = staticBridge) {
  const postMessage = vi.fn<(data: string) => void>();
  window.ReactNativeWebView = { postMessage };
  const envelopes = (): BridgeEnvelope[] =>
    postMessage.mock.calls.map(([data]) => JSON.parse(data) as BridgeEnvelope);
  return {
    postMessage,
    envelopes,
    messages: (type: string): unknown[] =>
      envelopes()
        .filter((envelope) => envelope.type === type)
        .map((envelope) => envelope.payload),
    /** Deliver a message as if the host sent it. */
    deliver: (message: NativeToWebMessage) =>
      bridge.receive({ v: BRIDGE_PROTOCOL_VERSION, ...message } as BridgeEnvelope),
  };
}

/** Let axios's promise-based request pipeline reach the adapter. */
export async function flushMicrotasks(times = 5): Promise<void> {
  for (let i = 0; i < times; i += 1) await Promise.resolve();
}
