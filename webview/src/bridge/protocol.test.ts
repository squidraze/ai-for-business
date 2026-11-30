import { describe, expect, it } from 'vitest';

import { BRIDGE_PROTOCOL_VERSION, isBridgeEnvelope } from './protocol';

describe('isBridgeEnvelope', () => {
  it('accepts a minimal envelope of the current version', () => {
    expect(isBridgeEnvelope({ v: BRIDGE_PROTOCOL_VERSION, type: 'init' })).toBe(true);
  });

  it('accepts an envelope with id and any payload', () => {
    expect(
      isBridgeEnvelope({ v: BRIDGE_PROTOCOL_VERSION, type: 'http.response', id: 'x', payload: [1, 2] }),
    ).toBe(true);
  });

  it.each([
    ['null', null],
    ['undefined', undefined],
    ['a string', '{"v":1,"type":"init"}'],
    ['a number', 1],
    ['an array', [1, 'init']],
    ['an empty object', {}],
    ['no type', { v: BRIDGE_PROTOCOL_VERSION }],
    ['a non-string type', { v: BRIDGE_PROTOCOL_VERSION, type: 42 }],
    ['another protocol version', { v: BRIDGE_PROTOCOL_VERSION + 1, type: 'init' }],
    ['a string version', { v: String(BRIDGE_PROTOCOL_VERSION), type: 'init' }],
    ['no version', { type: 'init' }],
  ])('rejects %s', (_label, value) => {
    expect(isBridgeEnvelope(value)).toBe(false);
  });
});
