import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { invalidateConnectors } from '../../connectors.hooks';
import { moyskladApi } from './moysklad.api';

export const moyskladKeys = {
  all: ['moysklad'] as const,
  stock: (q: string) => [...moyskladKeys.all, 'stock', q] as const,
  orders: (q: string) => [...moyskladKeys.all, 'orders', q] as const,
  order: (id: string) => [...moyskladKeys.all, 'order', id] as const,
};

/** Goods with stock levels, paged by offset, searched by name. */
export function useMoySkladStock(q: string) {
  return useInfiniteQuery({
    queryKey: moyskladKeys.stock(q),
    initialPageParam: 0,
    queryFn: ({ pageParam }) => moyskladApi.stock({ offset: pageParam, q: q || undefined }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

/** Customer orders, newest first. */
export function useMoySkladOrders(q: string) {
  return useInfiniteQuery({
    queryKey: moyskladKeys.orders(q),
    initialPageParam: 0,
    queryFn: ({ pageParam }) => moyskladApi.orders({ offset: pageParam, q: q || undefined }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

/** One customer order with its positions. */
export function useMoySkladOrder(id: string) {
  return useQuery({
    queryKey: moyskladKeys.order(id),
    enabled: !!id,
    queryFn: () => moyskladApi.order(id),
  });
}

export function useConnectMoySklad() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (token: string) => moyskladApi.connect(token),
    onSuccess: () => invalidateConnectors(queryClient),
  });
}
