import { Pressable, StyleSheet, View } from 'react-native';

import type { InvoiceSummary } from '@/api/client';
import { formatDate, formatInr } from '@/lib/format';
import { STATUS_LABEL, useTheme } from '@/lib/theme';

import { StatusBadge, Txt } from './ui';

export function InvoiceRow({ invoice, onPress }: { invoice: InvoiceSummary; onPress: () => void }) {
  const theme = useTheme();
  const total = formatInr(invoice.total_paise);
  const due = `Due ${formatDate(invoice.due_date)}`;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${invoice.client_name}, ${total}, ${STATUS_LABEL[invoice.status]}, ${due}, ${invoice.number}`}
      onPress={onPress}
      style={({ pressed }) => [
        styles.row,
        { backgroundColor: theme.card, borderColor: theme.border, opacity: pressed ? 0.8 : 1 },
      ]}
    >
      <View style={styles.line}>
        <Txt numberOfLines={1} style={styles.client}>
          {invoice.client_name}
        </Txt>
        <Txt style={styles.total}>{total}</Txt>
      </View>
      <View style={styles.line}>
        <Txt muted style={styles.small}>{`${invoice.number}\n${due}`}</Txt>
        <StatusBadge status={invoice.status} />
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 14, padding: 14, gap: 8 },
  line: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 12 },
  client: { flex: 1, fontWeight: '600' },
  total: { fontWeight: '700', fontVariant: ['tabular-nums'] },
  small: { fontSize: 14, lineHeight: 20 },
});
