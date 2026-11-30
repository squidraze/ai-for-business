import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ClientError } from '@/lib/api';

import { invalidateConnectors } from '../../connectors.hooks';
import { billzApi, type BillzPeriod } from './billz.api';
import { checkPeriod, isBillzId } from './billz.validation';

export const billzKeys = {
  all: ['billz'] as const,
  products: (q: string) => [...billzKeys.all, 'products', q] as const,
  clients: (q: string) => [...billzKeys.all, 'clients', q] as const,
  client: (id: string) => [...billzKeys.all, 'client', id] as const,
  sales: (period: BillzPeriod) => [...billzKeys.all, 'sales', period.start_date, period.end_date] as const,
  totals: (period: BillzPeriod) => [...billzKeys.all, 'totals', period.start_date, period.end_date] as const,
};

/** A period the backend would answer 422 to fails here, without a request (code `validation_error`). */
function withValidPeriod<T>(period: BillzPeriod, run: () => Promise<T>): Promise<T> {
  return checkPeriod(period) ? Promise.reject(new ClientError('validation_error')) : run();
}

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

/** One customer. A malformed id (not a UUID) fails at once instead of calling the server. */
export function useBillzClient(id: string) {
  return useQuery({
    queryKey: billzKeys.client(id),
    queryFn: () =>
      isBillzId(id) ? billzApi.client(id.trim()) : Promise.reject(new ClientError('billz_not_found')),
  });
}

/** Receipts (sales, returns, exchanges) in a period, paged. */
export function useBillzSales(period: BillzPeriod) {
  return useInfiniteQuery({
    queryKey: billzKeys.sales(period),
    initialPageParam: 1,
    queryFn: ({ pageParam }) => withValidPeriod(period, () => billzApi.sales({ ...period, page: pageParam })),
    getNextPageParam: (last) => last.next ?? null,
  });
}

/** Sales totals and money by payment type for a period. */
export function useBillzTotals(period: BillzPeriod) {
  return useQuery({
    queryKey: billzKeys.totals(period),
    queryFn: () => withValidPeriod(period, () => billzApi.totals(period)),
  });
}

export function useConnectBillz() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (secretKey: string) => billzApi.connect(secretKey),
    onSuccess: () => invalidateConnectors(queryClient),
  });
}
