import { File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';

import type { Api, Invoice } from '@/api/client';

/** Download the PDF to the cache folder and open the phone's share sheet. */
export async function sharePdf(api: Api, invoice: Invoice): Promise<void> {
  const { url, headers } = await api.pdfRequest(invoice.id);
  const file = await File.downloadFileAsync(url, new File(Paths.cache, `${invoice.number}.pdf`), {
    headers,
    idempotent: true, // replace an earlier copy
  });
  await Sharing.shareAsync(file.uri, {
    mimeType: 'application/pdf',
    UTI: 'com.adobe.pdf',
    dialogTitle: `Share ${invoice.number}`,
  });
}
