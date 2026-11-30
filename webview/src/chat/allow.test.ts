import { describe, expect, it } from 'vitest';

import { t } from '@/i18n';

import { ALLOW_LABEL, cardAllowChoices, isAllowScope, readAllowOptions, recordedScope } from './allow';

describe('isAllowScope', () => {
  it('accepts exactly the two documented scopes', () => {
    expect(isAllowScope('always')).toBe(true);
    expect(isAllowScope('session')).toBe(true);
    expect(isAllowScope('forever')).toBe(false);
    expect(isAllowScope(undefined)).toBe(false);
    expect(isAllowScope('ALWAYS')).toBe(false);
  });
});

describe('readAllowOptions', () => {
  it.each([null, undefined, 'x', 1, [], [['send', ['always']]]])('returns {} for %j', (raw) => {
    expect(readAllowOptions(raw)).toEqual({});
  });

  it('keeps valid scopes, drops unknown ones and duplicates', () => {
    expect(
      readAllowOptions({
        send_message: ['session', 'always', 'session', 'forever', 3],
        create_deal: ['always'],
      }),
    ).toEqual({ send_message: ['session', 'always'], create_deal: ['always'] });
  });

  it('drops tools whose value is not an array or has no valid scope', () => {
    expect(readAllowOptions({ a: 'always', b: [], c: ['nope'], d: ['session'] })).toEqual({ d: ['session'] });
  });
});

describe('cardAllowChoices', () => {
  it('offers nothing for an empty map', () => {
    expect(cardAllowChoices({})).toEqual([]);
  });

  it('orders narrowest first', () => {
    expect(cardAllowChoices({ send: ['always', 'session'] })).toEqual(['session', 'always']);
  });

  it('offers a scope only when every tool accepts it', () => {
    expect(cardAllowChoices({ send: ['session', 'always'], pay: ['session'] })).toEqual(['session']);
    expect(cardAllowChoices({ send: ['always'], pay: ['session'] })).toEqual([]);
  });
});

describe('recordedScope', () => {
  it('is null when nothing was recorded', () => {
    expect(recordedScope(undefined)).toBeNull();
    expect(recordedScope({})).toBeNull();
    expect(recordedScope({ a: 'bogus' })).toBeNull();
  });

  it('reports the weakest recorded scope', () => {
    expect(recordedScope({ a: 'always' })).toBe('always');
    expect(recordedScope({ a: 'always', b: 'session' })).toBe('session');
    expect(recordedScope({ a: 'session' })).toBe('session');
  });
});

describe('ALLOW_LABEL', () => {
  it('points at real translation keys', () => {
    expect(t(ALLOW_LABEL.session)).toBe('Allow for this session');
    expect(t(ALLOW_LABEL.always)).toBe('Always allow');
  });
});
