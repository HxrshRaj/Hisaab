import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from '@tanstack/react-query';

import type { Invoice, InvoiceCreate, InvoicePage, InvoiceStatus, InvoiceUpdate } from '@/api/client';
import { useApi } from '@/auth/session';

export const keys = {
  me: ['me'] as const,
  dashboard: ['dashboard'] as const,
  lists: ['invoices'] as const,
  list: (status: InvoiceStatus | undefined, q: string) => ['invoices', { status, q }] as const,
  invoice: (id: number) => ['invoice', id] as const,
};

export function useProfile() {
  const api = useApi();
  return useQuery({ queryKey: keys.me, queryFn: api.me, staleTime: 5 * 60_000 });
}

export function useDashboard() {
  const api = useApi();
  return useQuery({ queryKey: keys.dashboard, queryFn: api.dashboard });
}

export function useInvoices(status: InvoiceStatus | undefined, q: string) {
  const api = useApi();
  return useInfiniteQuery({
    queryKey: keys.list(status, q),
    queryFn: ({ pageParam }) => api.invoices({ status, q, cursor: pageParam }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}

export function useInvoice(id: number) {
  const api = useApi();
  return useQuery({ queryKey: keys.invoice(id), queryFn: () => api.invoice(id) });
}

function store(client: QueryClient, invoice: Invoice) {
  client.setQueryData(keys.invoice(invoice.id), invoice);
  void client.invalidateQueries({ queryKey: keys.lists });
  void client.invalidateQueries({ queryKey: keys.dashboard });
}

export function useSaveInvoice(id?: number) {
  const api = useApi();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: InvoiceCreate | InvoiceUpdate) =>
      id === undefined ? api.createInvoice(body as InvoiceCreate) : api.updateInvoice(id, body as InvoiceUpdate),
    onSuccess: (invoice) => store(client, invoice),
  });
}

function withStatus<T extends { status: InvoiceStatus }>(invoice: T, status: InvoiceStatus): T {
  return { ...invoice, status };
}

/** Marks the invoice as sent or paid. The screen updates at once and goes back if the server refuses. */
export function useChangeStatus(id: number, status: 'sent' | 'paid') {
  const api = useApi();
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => (status === 'paid' ? api.markPaid(id) : api.sendInvoice(id)),
    onMutate: async () => {
      await client.cancelQueries({ queryKey: keys.invoice(id) });
      await client.cancelQueries({ queryKey: keys.lists });
      const invoice = client.getQueryData<Invoice>(keys.invoice(id));
      const lists = client.getQueriesData<InfiniteData<InvoicePage>>({ queryKey: keys.lists });
      if (invoice) {
        client.setQueryData(keys.invoice(id), {
          ...withStatus(invoice, status),
          is_editable: status === 'paid' ? false : invoice.is_editable,
        });
      }
      client.setQueriesData<InfiniteData<InvoicePage>>({ queryKey: keys.lists }, (data) =>
        data && {
          ...data,
          pages: data.pages.map((page) => ({
            ...page,
            items: page.items.map((item) => (item.id === id ? withStatus(item, status) : item)),
          })),
        },
      );
      return { invoice, lists };
    },
    onError: (_error, _input, before) => {
      if (before?.invoice) client.setQueryData(keys.invoice(id), before.invoice);
      before?.lists.forEach(([key, data]) => client.setQueryData(key, data));
    },
    onSuccess: (invoice) => store(client, invoice),
  });
}
