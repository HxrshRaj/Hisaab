import * as Crypto from 'expo-crypto';
import { useRouter } from 'expo-router';
import { useState } from 'react';

import { InvoiceForm } from '@/components/invoice-form';
import { Loading } from '@/components/ui';
import { useProfile, useSaveInvoice } from '@/hooks/invoices';
import { newForm, toBody } from '@/lib/invoice-form';

export default function NewInvoice() {
  const router = useRouter();
  const profile = useProfile();
  const save = useSaveInvoice();
  // One key per form: if a reply is lost and the save is repeated, no second invoice appears.
  const [idempotencyKey] = useState(() => Crypto.randomUUID());

  if (profile.isPending) return <Loading />;
  return (
    <InvoiceForm
      initial={newForm(profile.data?.gst_registered ?? false)}
      submitLabel="Save draft"
      busy={save.isPending}
      error={save.error?.message}
      onSubmit={(form) =>
        save.mutate(
          { ...toBody(form), idempotency_key: idempotencyKey, send: false },
          {
            onSuccess: (invoice) =>
              router.replace({ pathname: '/invoice/[id]', params: { id: String(invoice.id) } }),
          },
        )
      }
    />
  );
}
