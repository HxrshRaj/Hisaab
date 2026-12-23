import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import type { Api, Invoice } from '@/api/client';
import { SessionContext } from '@/auth/session';

export const invoice: Invoice = {
  id: 7,
  number: 'HSB-2026-27-0007',
  client_name: 'Kettle & Clove Cafe',
  client_email: 'accounts@kettleclove.example',
  client_gstin: '29ABCDE1234F1ZW',
  client_address: '1 MG Road',
  client_state: '29',
  place_of_supply: '29',
  status: 'overdue',
  total_paise: 354118,
  subtotal_paise: 300100,
  tax_paise: 54018,
  gst_rate: 18,
  issue_date: '2026-12-01',
  due_date: '2026-12-10',
  notes: '',
  is_editable: true,
  paid_at: null,
  version: 'v1',
  public_url: 'https://hisaab.example/i/abc',
  line_items: [
    { description: 'Menu', quantity: '2', unit_price_rupees: '1500.5', amount_paise: 300100, hsn_sac: '998391' },
  ],
};

export function fakeApi(changes: Partial<Record<keyof Api, jest.Mock>> = {}): Api {
  return new Proxy(changes, {
    get: (target, name) => target[name as keyof Api] ?? (() => Promise.reject(new Error(`unexpected ${String(name)}`))),
  }) as unknown as Api;
}

export function setup(api: Api) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false, gcTime: Infinity } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <SessionContext value={{ status: 'signed-in', api, signIn: jest.fn(), signOut: jest.fn() }}>
        {children}
      </SessionContext>
    </QueryClientProvider>
  );
  return { client, wrapper };
}
