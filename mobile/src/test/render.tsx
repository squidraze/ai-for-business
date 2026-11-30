import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react-native';
import type { ReactElement, ReactNode } from 'react';

/** A QueryClient for tests: no retries, nothing garbage-collected mid-test. */
export function createTestQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: Infinity },
      mutations: { retry: false },
    },
  });
}

/** `render` inside a fresh QueryClientProvider; returns the client too. */
export async function renderWithClient(ui: ReactElement, queryClient = createTestQueryClient()) {
  const Providers = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  const result = await render(ui, { wrapper: Providers });
  return { ...result, queryClient };
}
