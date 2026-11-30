import { api } from '@/lib/api';

export type RetailcrmAccount = { host: string; sites?: string[] };

export type RetailcrmTab = 'orders' | 'customers';

export type RetailcrmOrder = {
  id: string;
  number: string;
  status: string;
  status_name: string;
  total: number | null;
  currency: string | null;
  customer_name: string | null;
  phone: string | null;
  email: string | null;
  created_at: string | null;
  items_count: number | null;
  site: string | null;
  url: string;
};

export type RetailcrmOrderItem = {
  name: string;
  article: string | null;
  quantity: number | null;
  price: number | null;
  canceled: boolean;
};

export type RetailcrmOrderDetail = RetailcrmOrder & {
  customer_id: string | null;
  items: RetailcrmOrderItem[];
  subtotal: number | null;
  prepaid: number | null;
  delivery_cost: number | null;
  delivery_address: string | null;
  customer_comment: string | null;
  manager_comment: string | null;
  status_comment: string | null;
  status_updated_at: string | null;
  paid_at: string | null;
};

export type RetailcrmCustomer = {
  id: string;
  name: string | null;
  phone: string | null;
  email: string | null;
  orders_count: number | null;
  total_spent: number | null;
  average_check: number | null;
  created_at: string | null;
  vip: boolean;
  bad: boolean;
  url: string;
};

export type RetailcrmNote = { id: string; text: string; created_at: string | null };

export type RetailcrmCustomerDetail = RetailcrmCustomer & {
  phones: string[];
  address: string | null;
  site: string | null;
  personal_discount: number | null;
  notes: RetailcrmNote[];
  orders: RetailcrmOrder[];
};

export type RetailcrmPage<T> = { items: T[]; next: number | null; total?: number | null };

const BASE = '/api/v1/connectors/retailcrm';

async function listPage<T>(path: string, params: { page: number; q?: string }): Promise<RetailcrmPage<T>> {
  const { data } = await api.get<RetailcrmPage<T>>(`${BASE}/${path}`, {
    params: { page: params.page, ...(params.q ? { q: params.q } : {}) },
  });
  return { items: Array.isArray(data?.items) ? data.items : [], next: data?.next ?? null, total: data?.total ?? null };
}

export const retailcrmApi = {
  orders: (params: { page: number; q?: string }) => listPage<RetailcrmOrder>('orders', params),
  customers: (params: { page: number; q?: string }) => listPage<RetailcrmCustomer>('customers', params),
  order: async (id: string): Promise<RetailcrmOrderDetail> =>
    (await api.get<RetailcrmOrderDetail>(`${BASE}/orders/${encodeURIComponent(id)}`)).data,
  customer: async (id: string): Promise<RetailcrmCustomerDetail> =>
    (await api.get<RetailcrmCustomerDetail>(`${BASE}/customers/${encodeURIComponent(id)}`)).data,
  addNote: async (customerId: string, text: string): Promise<{ id: string }> =>
    (await api.post<{ id: string }>(`${BASE}/customers/${encodeURIComponent(customerId)}/notes`, { text })).data,
  connect: async (url: string, apiKey: string): Promise<{ status: string; account: RetailcrmAccount }> =>
    (await api.post<{ status: string; account: RetailcrmAccount }>(`${BASE}/connect`, { url, api_key: apiKey })).data,
  disconnect: async (): Promise<void> => {
    await api.post(`${BASE}/disconnect`);
  },
};
