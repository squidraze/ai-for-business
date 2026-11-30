import { formatUpdateLabel, shouldCheckForUpdate } from './updates';

describe('shouldCheckForUpdate', () => {
  it('checks the first time', () => {
    expect(shouldCheckForUpdate(null, 1_000, 60_000)).toBe(true);
  });

  it('waits for the interval to pass', () => {
    expect(shouldCheckForUpdate(1_000, 30_000, 60_000)).toBe(false);
    expect(shouldCheckForUpdate(1_000, 61_000, 60_000)).toBe(true);
  });
});

describe('formatUpdateLabel', () => {
  it('shows channel and short update id for a downloaded update', () => {
    expect(
      formatUpdateLabel({ channel: 'preview', updateId: '1a2b3c4d-5e6f', isEmbeddedLaunch: false }),
    ).toBe('preview · 1a2b3c4');
  });

  it('shows only the channel for the embedded bundle', () => {
    expect(formatUpdateLabel({ channel: 'production', updateId: 'abc', isEmbeddedLaunch: true })).toBe(
      'production',
    );
  });

  it('returns null when nothing is known', () => {
    expect(formatUpdateLabel({})).toBeNull();
  });
});
