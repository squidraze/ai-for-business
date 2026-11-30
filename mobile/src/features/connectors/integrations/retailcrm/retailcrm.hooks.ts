import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { invalidateConnectors } from '../../connectors.hooks';
import { retailcrmApi } from './retailcrm.api';

export const retailcrmKeys = {
  all: ['retailcrm'] as const,
  orders: (q: string) => [...retailcrmKeys.all, 'orders', q] as const,
  customers: (q: string) => [...retailcrmKeys.all, 'customers', q] as const,
  order: (id: string) => [...retailcrmKeys.all, 'order', id] as const,
  customer: (id: string) => [...retailcrmKeys.all, 'customer', id] as const,
};

/** Orders, paged, searched by number or customer name / phone. */
export function useRetailcrmOrders(q: string) {
  return useInfiniteQuery({
    queryKey: retailcrmKeys.orders(q),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => retailcrmApi.orders({ page: pageParam, q: q || undefined }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

/** Customers, paged, searched by name or phone. */
export function useRetailcrmCustomers(q: string) {
  return useInfiniteQuery({
    queryKey: retailcrmKeys.customers(q),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => retailcrmApi.customers({ page: pageParam, q: q || undefined }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

export function useRetailcrmOrder(id: string) {
  return useQuery({ queryKey: retailcrmKeys.order(id), enabled: !!id, queryFn: () => retailcrmApi.order(id) });
}

export function useRetailcrmCustomer(id: string) {
  return useQuery({ queryKey: retailcrmKeys.customer(id), enabled: !!id, queryFn: () => retailcrmApi.customer(id) });
}

export function useAddRetailcrmNote(customerId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (text: string) => retailcrmApi.addNote(customerId, text),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: retailcrmKeys.customer(customerId) }),
  });
}

export function useConnectRetailcrm() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ url, apiKey }: { url: string; apiKey: string }) => retailcrmApi.connect(url, apiKey),
    onSuccess: () => invalidateConnectors(queryClient),
  });
}
