import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { Text } from 'react-native';

import { SLOW_LOADING_MS, STATE_FADE_MS } from '@/lib/config';
import i18n from '@/lib/i18n';
import { httpError } from '@/test/apiMock';

import { AsyncState, resolveAsyncState, type QueryLike } from './AsyncState';

function query(overrides: Partial<QueryLike> = {}): QueryLike {
  return { isLoading: false, isError: false, isFetching: false, error: null, data: undefined, refetch: jest.fn(), ...overrides };
}

const loading = () => query({ isLoading: true, isFetching: true });
const failed = (error: unknown = httpError(503, { detail: { code: 'telegram_unavailable' } })) =>
  query({ isError: true, error });
const loaded = (data: unknown = ['x']) => query({ data });

/** Skeleton placeholders on screen (SkeletonList marks itself as a busy progressbar). */
const skeletons = () =>
  screen.container.queryAll((node) => node.type === 'View' && node.props.accessibilityRole === 'progressbar');

describe('resolveAsyncState', () => {
  it.each<[string, QueryLike, { isEmpty?: boolean; loading?: boolean }, string]>([
    ['initial load', loading(), {}, 'loading'],
    ['isPending without isLoading', { ...query(), isLoading: undefined, isPending: true }, {}, 'loading'],
    ['extra loading flag (debounced search)', loaded(), { loading: true }, 'loading'],
    ['loading wins over empty', loading(), { isEmpty: true }, 'loading'],
    ['failed first load', failed(), {}, 'error'],
    ['failed refetch with data keeps content', { ...failed(), data: ['x'] }, {}, 'content'],
    ['failed refetch of an empty list is an error', { ...failed(), data: [] }, { isEmpty: true }, 'error'],
    ['empty', loaded([]), { isEmpty: true }, 'empty'],
    ['content', loaded(), {}, 'content'],
  ])('%s', (_name, q, options, expected) => {
    expect(resolveAsyncState(q, options)).toBe(expected);
  });
});

describe('<AsyncState>', () => {
  it('loading: shows a skeleton, not the content', async () => {
    await render(
      <AsyncState query={loading()}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(skeletons()).toHaveLength(1);
    expect(screen.queryByText('content')).not.toBeOnTheScreen();
  });

  it('loading: uses a custom skeleton', async () => {
    await render(
      <AsyncState query={loading()} skeleton={<Text>custom skeleton</Text>}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByText('custom skeleton')).toBeOnTheScreen();
  });

  it('loading: says it is slow after SLOW_LOADING_MS', async () => {
    jest.useFakeTimers();
    try {
      await render(
        <AsyncState query={loading()}>
          <Text>content</Text>
        </AsyncState>,
      );
      const slow = i18n.t('states.slow');
      expect(screen.queryByText(slow)).not.toBeOnTheScreen();
      await act(async () => {
        jest.advanceTimersByTime(SLOW_LOADING_MS - 1);
      });
      expect(screen.queryByText(slow)).not.toBeOnTheScreen();
      await act(async () => {
        jest.advanceTimersByTime(1);
      });
      expect(screen.getByText(slow)).toBeOnTheScreen();
    } finally {
      jest.useRealTimers();
    }
  });

  it('error: shows the translated error and a Retry that refetches', async () => {
    const q = failed();
    await render(
      <AsyncState query={q}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByText(i18n.t('states.errorTitle'))).toBeOnTheScreen();
    expect(screen.getByText(i18n.t('errors.telegram_unavailable'))).toBeOnTheScreen();
    expect(screen.queryByText('content')).not.toBeOnTheScreen();
    await fireEvent.press(screen.getByRole('button', { name: i18n.t('common.retry') }));
    expect(q.refetch).toHaveBeenCalledTimes(1);
  });

  it('error: a timeout shows the timeout text', async () => {
    const { AxiosError } = jest.requireActual('axios');
    await render(
      <AsyncState query={failed(new AxiosError('timeout of 15000ms exceeded', 'ECONNABORTED'))}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByText(i18n.t('errors.timeout'))).toBeOnTheScreen();
  });

  it('error: a custom error view gets the error and a retry function', async () => {
    const q = failed(httpError(409, { detail: { code: 'gmail_not_connected' } }));
    const renderError = jest.fn((_error: unknown, retry: () => void) => (
      <Text onPress={retry}>connect gmail</Text>
    ));
    await render(
      <AsyncState query={q} error={renderError}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(renderError).toHaveBeenCalledWith(q.error, expect.any(Function));
    await fireEvent.press(screen.getByText('connect gmail'));
    expect(q.refetch).toHaveBeenCalled();
  });

  it('error: a custom error function returning null falls back to the default view', async () => {
    await render(
      <AsyncState query={failed()} error={() => null}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByRole('button', { name: i18n.t('common.retry') })).toBeOnTheScreen();
  });

  it('empty: shows the empty view', async () => {
    await render(
      <AsyncState query={loaded([])} isEmpty empty={<Text>no chats</Text>}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByText('no chats')).toBeOnTheScreen();
    expect(screen.queryByText('content')).not.toBeOnTheScreen();
  });

  it('empty without an empty view: the content handles it', async () => {
    await render(
      <AsyncState query={loaded([])} isEmpty>
        <Text>list with its own empty state</Text>
      </AsyncState>,
    );
    expect(screen.getByText('list with its own empty state')).toBeOnTheScreen();
  });

  it('content: renders children (also as a render function)', async () => {
    await render(
      <AsyncState query={loaded()}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByText('content')).toBeOnTheScreen();
    const renderContent = jest.fn(() => <Text>lazy content</Text>);
    await render(<AsyncState query={loading()}>{renderContent}</AsyncState>);
    expect(renderContent).not.toHaveBeenCalled();
    await render(<AsyncState query={loaded()}>{renderContent}</AsyncState>);
    expect(screen.getByText('lazy content')).toBeOnTheScreen();
  });

  it('stale data: a failed refetch keeps the data and shows a banner with retry', async () => {
    const q = { ...failed(), data: ['x'] };
    await render(
      <AsyncState query={q}>
        <Text>old content</Text>
      </AsyncState>,
    );
    expect(screen.getByText('old content')).toBeOnTheScreen();
    const banner = screen.getByRole('button', { name: `${i18n.t('states.refreshFailed')} ${i18n.t('common.retry')}` });
    await fireEvent.press(banner);
    expect(q.refetch).toHaveBeenCalledTimes(1);
  });

  it('stale data: no banner while the refetch is still running', async () => {
    await render(
      <AsyncState query={{ ...failed(), data: ['x'], isFetching: true }}>
        <Text>old content</Text>
      </AsyncState>,
    );
    expect(screen.getByText('old content')).toBeOnTheScreen();
    expect(screen.queryByText(i18n.t('states.refreshFailed'), { exact: false })).not.toBeOnTheScreen();
  });

  it('cross-fades: the skeleton fades out after STATE_FADE_MS once content arrives', async () => {
    const view = await render(
      <AsyncState query={loading()}>
        <Text>content</Text>
      </AsyncState>,
    );
    await view.rerender(
      <AsyncState query={loaded()}>
        <Text>content</Text>
      </AsyncState>,
    );
    expect(screen.getByText('content')).toBeOnTheScreen();
    // Both layers are mounted during the fade.
    expect(skeletons()).toHaveLength(1);
    await waitFor(() => expect(skeletons()).toHaveLength(0), { timeout: STATE_FADE_MS + 2000 });
    expect(screen.getByText('content')).toBeOnTheScreen();
  });
});
