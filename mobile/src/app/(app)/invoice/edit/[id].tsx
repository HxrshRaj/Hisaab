import { useLocalSearchParams, useRouter } from 'expo-router';

import { InvoiceForm } from '@/components/invoice-form';
import { ErrorState, Loading, Message } from '@/components/ui';
import { useInvoice, useSaveInvoice } from '@/hooks/invoices';
import { formOf, toBody } from '@/lib/invoice-form';

export default function EditInvoice() {
  const id = Number(useLocalSearchParams<{ id: string }>().id);
  const router = useRouter();
  const { data, error, isPending, refetch } = useInvoice(id);
  const save = useSaveInvoice(id);

  if (isPending) return <Loading />;
  if (!data) return <ErrorState error={error as Error} onRetry={() => void refetch()} />;
  if (!data.is_editable) return <Message title="This invoice can no longer be edited" />;
  return (
    <InvoiceForm
      key={data.version} // a newer copy from the server starts a fresh form
      initial={formOf(data)}
      issueDate={data.issue_date}
      submitLabel="Save changes"
      busy={save.isPending}
      error={save.error?.message}
      onSubmit={(form) =>
        save.mutate({ ...toBody(form, data), version: data.version }, { onSuccess: () => router.back() })
      }
    />
  );
}
