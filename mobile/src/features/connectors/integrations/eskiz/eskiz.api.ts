import { api } from '@/lib/api';

export type EskizAccount = {
  email: string;
  name: string | null;
  status: string | null;
  balance: number | null;
};

export type EskizBalance = { balance: number | null; currency: string };

/** Overall SMS status from Eskiz: NEW, ACCEPTED, PARTDELIVERED, DELIVERED, REJECTED… */
export type EskizSms = {
  id: string;
  request_id: string | null;
  to: string;
  text: string;
  status: string | null;
  sender: string | null;
  parts: number | null;
  cost: number | null;
  is_ad: boolean | null;
  sent_at: string | null;
  delivered_at: string | null;
};

export type EskizSmsPage = { items: EskizSms[]; next: number | null; total: number | null };

/** Look-back periods of the history screen, in days. */
export type EskizPeriod = '7' | '30' | '90';

const BASE = '/api/v1/connectors/eskiz';

export const eskizApi = {
  balance: async (): Promise<EskizBalance> => {
    const { data } = await api.get<EskizBalance>(`${BASE}/balance`);
    return { balance: typeof data?.balance === 'number' ? data.balance : null, currency: data?.currency || 'UZS' };
  },
  messages: async (params: { days: number; page: number }): Promise<EskizSmsPage> => {
    const { data } = await api.get<EskizSmsPage>(`${BASE}/messages`, { params });
    return {
      items: Array.isArray(data?.items) ? data.items : [],
      next: typeof data?.next === 'number' ? data.next : null,
      total: typeof data?.total === 'number' ? data.total : null,
    };
  },
  connect: async (email: string, password: string): Promise<{ status: string; account: EskizAccount }> =>
    (await api.post<{ status: string; account: EskizAccount }>(`${BASE}/connect`, { email, password })).data,
  disconnect: async (): Promise<void> => {
    await api.post(`${BASE}/disconnect`);
  },
};
