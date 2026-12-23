import { useLocalSearchParams, useRouter } from 'expo-router';

import { InvoiceDetail } from '@/components/invoice-detail';
import { ErrorState, Loading } from '@/components/ui';
import { useInvoice } from '@/hooks/invoices';

export default function InvoiceScreen() {
  const id = Number(useLocalSearchParams<{ id: string }>().id);
  const router = useRouter();
  const { data, error, isPending, refetch } = useInvoice(id);
  if (isPending) return <Loading label="Loading the invoice" />;
  if (!data) return <ErrorState error={error as Error} onRetry={() => void refetch()} />;
  return (
    <InvoiceDetail
      invoice={data}
      stale={Boolean(error)}
      onEdit={() => router.push({ pathname: '/invoice/edit/[id]', params: { id: String(id) } })}
    />
  );
}
