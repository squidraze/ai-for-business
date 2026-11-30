import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { t } from '@/i18n';
import { installNativeHost } from '@/test/bridge';

import { ErrorBoundary } from './ErrorBoundary';
import { ChatSkeleton } from './Skeleton';
import { EmptyState, ErrorState } from './StateMessage';

let shouldThrow = true;
function Bomb({ label = 'child content' }: { label?: string }) {
  if (shouldThrow) throw new Error('render exploded');
  return <p>{label}</p>;
}

beforeEach(() => {
  shouldThrow = true;
  // React reports caught render errors on console.error; keep the output readable.
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  shouldThrow = true;
});

describe('ErrorBoundary', () => {
  it('renders children when nothing throws', () => {
    shouldThrow = false;
    render(
      <ErrorBoundary name="test/ok">
        <Bomb />
      </ErrorBoundary>,
    );
    expect(screen.getByText('child content')).toBeInTheDocument();
  });

  it('catches a throwing child, shows the fallback with a retry, and reports it over the bridge', () => {
    const host = installNativeHost();
    render(
      <ErrorBoundary name="test/section">
        <Bomb />
      </ErrorBoundary>,
    );

    expect(screen.getByText(t('errors.somethingWentWrong'))).toBeInTheDocument();
    expect(screen.getByRole('button', { name: t('common.tryAgain') })).toBeInTheDocument();
    expect(host.messages('error')).toEqual([
      expect.objectContaining({ message: 'render exploded', context: { boundary: 'test/section' } }),
    ]);
  });

  it('retry resets the boundary and calls onReset', async () => {
    const onReset = vi.fn();
    render(
      <ErrorBoundary name="test/retry" onReset={onReset}>
        <Bomb />
      </ErrorBoundary>,
    );

    shouldThrow = false;
    await userEvent.click(screen.getByRole('button', { name: t('common.tryAgain') }));

    expect(onReset).toHaveBeenCalledTimes(1);
    expect(screen.getByText('child content')).toBeInTheDocument();
  });

  it('a retry that throws again lands back on the fallback', async () => {
    render(
      <ErrorBoundary name="test/retry-again">
        <Bomb />
      </ErrorBoundary>,
    );
    await userEvent.click(screen.getByRole('button', { name: t('common.tryAgain') }));
    expect(screen.getByText(t('errors.somethingWentWrong'))).toBeInTheDocument();
  });

  it('clears the error when resetKey changes', () => {
    const tree = (key: string) => (
      <ErrorBoundary name="test/reset-key" resetKey={key}>
        <Bomb label={`content ${key}`} />
      </ErrorBoundary>
    );
    const { rerender } = render(tree('a'));
    expect(screen.getByText(t('errors.somethingWentWrong'))).toBeInTheDocument();

    // Same key: the error sticks.
    shouldThrow = false;
    rerender(tree('a'));
    expect(screen.getByText(t('errors.somethingWentWrong'))).toBeInTheDocument();

    rerender(tree('b'));
    expect(screen.getByText('content b')).toBeInTheDocument();
  });

  it('isolates siblings: one broken boundary does not take the other down', () => {
    function Fine() {
      return <p>sibling ok</p>;
    }
    render(
      <div>
        <ErrorBoundary name="test/a">
          <Bomb />
        </ErrorBoundary>
        <ErrorBoundary name="test/b">
          <Fine />
        </ErrorBoundary>
      </div>,
    );
    expect(screen.getByText('sibling ok')).toBeInTheDocument();
    expect(screen.getByText(t('errors.somethingWentWrong'))).toBeInTheDocument();
  });
});

describe('ChatSkeleton', () => {
  it('is an accessible loading status, not a spinner', () => {
    const { container } = render(<ChatSkeleton />);
    const status = screen.getByRole('status', { name: t('chat.loading') });
    expect(status).toBeInTheDocument();
    // Mirrors the transcript: shimmering blocks, hidden from assistive tech.
    expect(container.querySelectorAll('.rooler-pulse[aria-hidden]').length).toBeGreaterThanOrEqual(5);
    expect(container.querySelector('.animate-spin')).toBeNull();
  });
});

describe('StateMessage', () => {
  it('ErrorState shows the message and a working retry', async () => {
    const onRetry = vi.fn();
    render(<ErrorState message="Could not load chats" onRetry={onRetry} />);
    expect(screen.getByText('Could not load chats')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: t('common.tryAgain') }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('ErrorState with a custom retry label', () => {
    render(<ErrorState message="x" onRetry={() => {}} retryLabel="Reload" />);
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
  });

  it('EmptyState renders its action', async () => {
    const onAction = vi.fn();
    render(<EmptyState title="Nothing here" description="Connect Telegram" actionLabel="Connect" onAction={onAction} />);
    expect(screen.getByText('Nothing here')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Connect' }));
    expect(onAction).toHaveBeenCalled();
  });
});
