import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { invalidateConnectors } from '../../connectors.hooks';
import { billzApi, type BillzPeriod } from './billz.api';

export const billzKeys = {
  all: ['billz'] as const,
  products: (q: string) => [...billzKeys.all, 'products', q] as const,
  clients: (q: string) => [...billzKeys.all, 'clients', q] as const,
  client: (id: string) => [...billzKeys.all, 'client', id] as const,
  sales: (period: BillzPeriod) => [...billzKeys.all, 'sales', period.start_date, period.end_date] as const,
  totals: (period: BillzPeriod) => [...billzKeys.all, 'totals', period.start_date, period.end_date] as const,
};

/** Products with stock and price per shop, paged, searched by name / SKU / barcode. */
export function useBillzProducts(q: string) {
  return useInfiniteQuery({
    queryKey: billzKeys.products(q),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => billzApi.products({ page: pageParam, ...(q ? { q } : {}) }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

/** Customers, paged, searched by name or phone. */
export function useBillzClients(q: string) {
  return useInfiniteQuery({
    queryKey: billzKeys.clients(q),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => billzApi.clients({ page: pageParam, ...(q ? { q } : {}) }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

export function useBillzClient(id: string) {
  return useQuery({ queryKey: billzKeys.client(id), enabled: !!id, queryFn: () => billzApi.client(id) });
}

/** Receipts (sales, returns, exchanges) in a period, paged. */
export function useBillzSales(period: BillzPeriod) {
  return useInfiniteQuery({
    queryKey: billzKeys.sales(period),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => billzApi.sales({ ...period, page: pageParam }),
    getNextPageParam: (last) => last.next ?? null,
  });
}

/** Sales totals and money by payment type for a period. */
export function useBillzTotals(period: BillzPeriod) {
  return useQuery({ queryKey: billzKeys.totals(period), queryFn: () => billzApi.totals(period) });
}

export function useConnectBillz() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (secretKey: string) => billzApi.connect(secretKey),
    onSuccess: () => invalidateConnectors(queryClient),
  });
}
