import { api } from '@/lib/api';

import { normalizeSearch } from './moysklad.validation';

export type MoySkladAccount = {
  organization: string | null;
  login: string | null;
  user_name: string | null;
  currency: string | null;
};

export type MoySkladStockItem = {
  id: string;
  type: string | null;
  name: string;
  code: string | null;
  article: string | null;
  stock: number | null;
  reserve: number | null;
  in_transit: number | null;
  /** Available: stock minus reserve plus in transit. */
  quantity: number | null;
  uom: string | null;
  sale_price: number | null;
  cost: number | null;
  folder: string | null;
  currency: string | null;
};

export type MoySkladOrder = {
  id: string;
  name: string;
  moment: string | null;
  sum: number | null;
  payed_sum: number | null;
  shipped_sum: number | null;
  currency: string | null;
  state: string | null;
  /** `#rrggbb` of the order status in МойСклад. */
  state_color: string | null;
  agent_id: string | null;
  agent_name: string | null;
  description: string | null;
  url: string | null;
};

export type MoySkladPosition = {
  id: string;
  assortment_id: string;
  name: string;
  code: string | null;
  quantity: number | null;
  price: number | null;
  discount: number | null;
  sum: number | null;
  shipped: number | null;
  reserve: number | null;
};

export type MoySkladOrderDetail = MoySkladOrder & {
  agent_phone: string | null;
  agent_email: string | null;
  shipment_address: string | null;
  positions: MoySkladPosition[];
};

export type MoySkladTab = 'stock' | 'orders';

export type MoySkladPage<T> = { items: T[]; next: number | null };

const BASE = '/api/v1/connectors/moysklad';

async function page<T>(path: string, params: { offset: number; q?: string }): Promise<MoySkladPage<T>> {
  const q = normalizeSearch(params.q);
  const offset = Number.isInteger(params.offset) && params.offset > 0 ? params.offset : 0;
  const { data } = await api.get<MoySkladPage<T>>(`${BASE}/${path}`, {
    params: { offset, ...(q ? { q } : {}) },
  });
  return { items: Array.isArray(data?.items) ? data.items : [], next: data?.next ?? null };
}

export const moyskladApi = {
  stock: (params: { offset: number; q?: string }) => page<MoySkladStockItem>('stock', params),
  orders: (params: { offset: number; q?: string }) => page<MoySkladOrder>('orders', params),
  order: async (id: string): Promise<MoySkladOrderDetail> =>
    (await api.get<MoySkladOrderDetail>(`${BASE}/orders/${encodeURIComponent(id)}`)).data,
  connect: async (token: string): Promise<{ status: string; account: MoySkladAccount }> =>
    (await api.post<{ status: string; account: MoySkladAccount }>(`${BASE}/connect`, { token })).data,
  disconnect: async (): Promise<void> => {
    await api.post(`${BASE}/disconnect`);
  },
};
