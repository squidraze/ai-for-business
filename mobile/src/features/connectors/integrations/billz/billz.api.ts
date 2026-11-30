import { api } from '@/lib/api';

export type BillzAccount = { company_name: string | null; shops_count: number | null };

export type BillzShopStock = { shop_id: string | null; shop_name: string | null; qty: number | null };
export type BillzShopPrice = {
  shop_id: string | null;
  shop_name: string | null;
  price: number | null;
  currency: string | null;
  promo_price: number | null;
};

export type BillzProduct = {
  id: string;
  name: string;
  sku: string | null;
  barcode: string | null;
  brand: string | null;
  categories: string[];
  unit: string | null;
  image_url: string | null;
  price: number | null;
  currency: string | null;
  total_stock: number | null;
  stocks: BillzShopStock[];
  prices: BillzShopPrice[];
};

export type BillzClient = {
  id: string;
  name: string;
  phones: string[];
  /** Cashback balance. */
  balance: number | null;
  first_purchase: string | null;
  last_purchase: string | null;
  created_at: string | null;
};

export type BillzDebtStatus = 'unpaid' | 'overdue' | 'partial_paid' | 'fully_paid';

export type BillzDebt = {
  id: string;
  order_number: string | null;
  customer_id: string | null;
  customer_name: string | null;
  phones: string[];
  amount: number | null;
  paid_amount: number | null;
  left: number | null;
  status: BillzDebtStatus | string | null;
  repayment_date: string | null;
  created_at: string | null;
  shop_name: string | null;
  comment: string | null;
};

export type BillzClientDetail = BillzClient & {
  birth_date: string | null;
  registered_shop: string | null;
  purchase_amount: number | null;
  debt_amount: number | null;
  average_purchase: number | null;
  visits_count: number | null;
  groups: string[];
  tags: string[];
  notes: string[];
  debts: BillzDebt[];
  /** False when the key's role can't read debts. */
  debts_available: boolean;
};

export type BillzPayment = { type: string | null; sum: number | null };

export type BillzSale = {
  id: string;
  order_id: string | null;
  number: string | null;
  date: string | null;
  /** SALE / RETURN / EXCHANGE */
  type: string | null;
  shop_name: string | null;
  customer_name: string | null;
  seller_names: string[];
  cashier_name: string | null;
  items_sold: number | null;
  items_returned: number | null;
  total: number | null;
  gross_sales: number | null;
  discount_percent: number | null;
  payments: BillzPayment[];
};

export type BillzTotals = {
  start_date: string;
  end_date: string;
  gross_sales: number | null;
  total: number | null;
  items_sold: number | null;
  items_returned: number | null;
  discount_percent: number | null;
  average_item_price: number | null;
  payments: BillzPayment[];
};

export type BillzPage<T> = { items: T[]; next: number | null; total: number | null };

export type BillzPeriod = { start_date: string; end_date: string };

const BASE = '/api/v1/connectors/billz';

function page<T>(data: Partial<BillzPage<T>> | undefined): BillzPage<T> {
  return {
    items: Array.isArray(data?.items) ? data.items : [],
    next: typeof data?.next === 'number' ? data.next : null,
    total: typeof data?.total === 'number' ? data.total : null,
  };
}

export const billzApi = {
  products: async (params: { page: number; q?: string }): Promise<BillzPage<BillzProduct>> =>
    page((await api.get<BillzPage<BillzProduct>>(`${BASE}/products`, { params })).data),
  clients: async (params: { page: number; q?: string }): Promise<BillzPage<BillzClient>> =>
    page((await api.get<BillzPage<BillzClient>>(`${BASE}/clients`, { params })).data),
  client: async (id: string): Promise<BillzClientDetail> =>
    (await api.get<BillzClientDetail>(`${BASE}/clients/${encodeURIComponent(id)}`)).data,
  sales: async (params: BillzPeriod & { page: number }): Promise<BillzPage<BillzSale>> =>
    page((await api.get<BillzPage<BillzSale>>(`${BASE}/sales`, { params })).data),
  totals: async (params: BillzPeriod): Promise<BillzTotals> =>
    (await api.get<BillzTotals>(`${BASE}/sales/totals`, { params })).data,
  connect: async (secretKey: string): Promise<{ status: string; account: BillzAccount }> =>
    (await api.post<{ status: string; account: BillzAccount }>(`${BASE}/connect`, { secret_key: secretKey })).data,
  disconnect: async (): Promise<void> => {
    await api.post(`${BASE}/disconnect`);
  },
};
