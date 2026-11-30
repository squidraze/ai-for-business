import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { invalidateConnectors } from '../../connectors.hooks';
import { eskizApi } from './eskiz.api';

export const eskizKeys = {
  all: ['eskiz'] as const,
  balance: () => [...eskizKeys.all, 'balance'] as const,
  messages: (days: number) => [...eskizKeys.all, 'messages', days] as const,
};

/** The account's SMS balance (also refreshes the balance shown on the Connectors card). */
export function useEskizBalance() {
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: eskizKeys.balance(),
    queryFn: async () => {
      const result = await eskizApi.balance();
      void invalidateConnectors(queryClient);
      return result;
    },
  });
}

/** Sent SMS for the last `days` days, paged by Eskiz's page number. */
export function useEskizMessages(days: number) {
  return useInfiniteQuery({
    queryKey: eskizKeys.messages(days),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => eskizApi.messages({ days, page: pageParam }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

export function useConnectEskiz() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) => eskizApi.connect(email, password),
    onSuccess: () => invalidateConnectors(queryClient),
  });
}
