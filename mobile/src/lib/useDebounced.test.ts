import { act, renderHook } from '@testing-library/react-native';

import { useDebounced } from './useDebounced';

describe('useDebounced', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it('returns the initial value right away', async () => {
    const { result } = await renderHook(() => useDebounced('a', 300));
    expect(result.current).toBe('a');
  });

  it('updates only after the delay', async () => {
    const { result, rerender } = await renderHook(({ value }: { value: unknown }) => useDebounced(value, 300), {
      initialProps: { value: 'a' },
    });
    await rerender({ value: 'ab' });
    expect(result.current).toBe('a');
    await act(async () => {
      jest.advanceTimersByTime(299);
    });
    expect(result.current).toBe('a');
    await act(async () => {
      jest.advanceTimersByTime(1);
    });
    expect(result.current).toBe('ab');
  });

  it('restarts the timer on every change and keeps only the last value', async () => {
    const { result, rerender } = await renderHook(({ value }: { value: unknown }) => useDebounced(value, 300), {
      initialProps: { value: '' },
    });
    for (const value of ['t', 'te', 'tel']) {
      await rerender({ value });
      await act(async () => {
        jest.advanceTimersByTime(200);
      });
    }
    expect(result.current).toBe('');
    await act(async () => {
      jest.advanceTimersByTime(100);
    });
    expect(result.current).toBe('tel');
  });

  it('is what makes the search skeleton show from the first keystroke', async () => {
    // The pattern from CLAUDE.md: pending = raw !== debounced.
    const { result, rerender } = await renderHook(
      ({ search }: { search: string }) => {
        const debounced = useDebounced(search, 300);
        return search.trim() !== debounced.trim();
      },
      { initialProps: { search: '' } },
    );
    expect(result.current).toBe(false);
    await rerender({ search: 'a' });
    expect(result.current).toBe(true);
    await act(async () => {
      jest.advanceTimersByTime(300);
    });
    expect(result.current).toBe(false);
  });

  it('clears the timer on unmount', async () => {
    const { rerender, unmount } = await renderHook(({ value }: { value: unknown }) => useDebounced(value, 300), {
      initialProps: { value: 1 },
    });
    await rerender({ value: 2 });
    const clear = jest.spyOn(global, 'clearTimeout');
    await unmount();
    expect(clear).toHaveBeenCalled();
    clear.mockRestore();
  });
});
