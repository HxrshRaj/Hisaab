import { useState } from 'react';
import { Alert, ScrollView, Share, StyleSheet, View } from 'react-native';

import type { Invoice } from '@/api/client';
import { useApi } from '@/auth/session';
import { useChangeStatus } from '@/hooks/invoices';
import { formatDate, formatInr } from '@/lib/format';
import { sharePdf } from '@/lib/share';

import { Button, Card, Notice, OfflineNotice, StatusBadge, Txt } from './ui';

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <View style={styles.row} accessible accessibilityLabel={`${label}: ${value}`}>
      <Txt muted={!strong} style={[styles.fill, strong && styles.strong]}>
        {label}
      </Txt>
      <Txt style={strong && styles.strong}>{value}</Txt>
    </View>
  );
}

export function InvoiceDetail({ invoice, stale, onEdit }: { invoice: Invoice; stale: boolean; onEdit: () => void }) {
  const api = useApi();
  const send = useChangeStatus(invoice.id, 'sent');
  const pay = useChangeStatus(invoice.id, 'paid');
  const [pdfBusy, setPdfBusy] = useState(false);
  const [shareError, setShareError] = useState('');
  const busy = send.isPending || pay.isPending;
  const problem = pay.error ?? send.error;

  const confirmPaid = () =>
    Alert.alert('Mark as paid?', `${formatInr(invoice.total_paise)} from ${invoice.client_name}. This can’t be undone.`, [
      { text: 'Not yet', style: 'cancel' },
      { text: 'Mark as paid', onPress: () => pay.mutate() },
    ]);
  const confirmSend = () =>
    Alert.alert('Mark as sent?', 'This turns on the public link, so anyone with it can see the invoice.', [
      { text: 'Not yet', style: 'cancel' },
      { text: 'Mark as sent', onPress: () => send.mutate() },
    ]);

  const shareLink = async () => {
    setShareError('');
    try {
      await Share.share({ message: `Invoice ${invoice.number}: ${invoice.public_url}` });
    } catch {
      setShareError('The link couldn’t be shared. Try again.');
    }
  };
  const sharePdfFile = async () => {
    setPdfBusy(true);
    setShareError('');
    try {
      await sharePdf(api, invoice);
    } catch {
      setShareError('The PDF couldn’t be downloaded. Check your connection and try again.');
    } finally {
      setPdfBusy(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.content}>
      {stale ? <OfflineNotice /> : null}
      {problem ? <Notice tone="danger">{problem.message}</Notice> : null}
      {shareError ? <Notice tone="danger">{shareError}</Notice> : null}
      <Card>
        <StatusBadge status={invoice.status} />
        <Txt accessibilityRole="header" style={styles.total}>
          {formatInr(invoice.total_paise)}
        </Txt>
        <Txt style={styles.strong}>{invoice.client_name}</Txt>
        {invoice.client_email ? <Txt muted>{invoice.client_email}</Txt> : null}
        <Txt muted>{invoice.number}</Txt>
        <Txt muted>{`Issued ${formatDate(invoice.issue_date)}, due ${formatDate(invoice.due_date)}`}</Txt>
      </Card>

      <Card>
        {invoice.line_items.map((line, index) => (
          <Row
            key={index}
            label={`${line.description}\n${line.quantity} × ₹${line.unit_price_rupees}`}
            value={formatInr(line.amount_paise)}
          />
        ))}
        <Row label="Subtotal" value={formatInr(invoice.subtotal_paise)} />
        <Row label={`GST ${invoice.gst_rate}%`} value={formatInr(invoice.tax_paise)} />
        <Row strong label="Total" value={formatInr(invoice.total_paise)} />
      </Card>
      {invoice.notes ? (
        <Card>
          <Txt muted>Notes</Txt>
          <Txt>{invoice.notes}</Txt>
        </Card>
      ) : null}

      {invoice.status === 'draft' ? <Button title="Mark as sent" onPress={confirmSend} busy={busy} /> : null}
      {invoice.is_editable && invoice.status !== 'draft' ? (
        <Button title="Mark as paid" onPress={confirmPaid} busy={busy} />
      ) : null}
      {invoice.public_url ? (
        <Button kind="secondary" title="Share link" onPress={() => void shareLink()} />
      ) : null}
      <Button kind="secondary" title="Share PDF" onPress={() => void sharePdfFile()} busy={pdfBusy} />
      {invoice.is_editable ? <Button kind="secondary" title="Edit" onPress={onEdit} disabled={busy} /> : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  content: { padding: 16, gap: 14, paddingBottom: 40 },
  total: { fontSize: 32, fontWeight: '800', fontVariant: ['tabular-nums'] },
  strong: { fontWeight: '700' },
  row: { flexDirection: 'row', gap: 12, paddingVertical: 4 },
});
