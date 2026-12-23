import { useRouter } from 'expo-router';
import { useDeferredValue, useEffect, useState } from 'react';
import { FlatList, ScrollView, StyleSheet, View } from 'react-native';

import type { InvoiceStatus } from '@/api/client';
import { InvoiceRow } from '@/components/invoice-row';
import { Button, Chip, ErrorState, Field, Loading, Message, OfflineNotice } from '@/components/ui';
import { useInvoices } from '@/hooks/invoices';

const FILTERS: { label: string; status?: InvoiceStatus }[] = [
  { label: 'All' },
  { label: 'Overdue', status: 'overdue' },
  { label: 'Sent', status: 'sent' },
  { label: 'Confirm payment', status: 'client_marked_paid' },
  { label: 'Draft', status: 'draft' },
  { label: 'Paid', status: 'paid' },
  { label: 'Cancelled', status: 'cancelled' },
];

function useDebounced(value: string, delay = 300): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return useDeferredValue(settled);
}

export default function InvoicesScreen() {
  const router = useRouter();
  const [status, setStatus] = useState<InvoiceStatus | undefined>();
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim());
  const query = useInvoices(status, q);
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = Boolean(status || q);

  const empty = query.isPending ? (
    <Loading label="Loading invoices" />
  ) : query.error ? (
    <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  ) : filtered ? (
    <Message title="No invoices match" detail="Try another name, or a different filter.">
      <Button
        kind="secondary"
        title="Show all invoices"
        onPress={() => {
          setStatus(undefined);
          setSearch('');
        }}
      />
    </Message>
  ) : (
    <Message title="No invoices yet" detail="Create your first one. It takes about a minute.">
      <Button title="New invoice" onPress={() => router.push('/invoice/new')} />
    </Message>
  );

  return (
    <View style={styles.fill}>
      <View style={styles.controls}>
        <Field
          label="Search by client or invoice number"
          value={search}
          onChangeText={setSearch}
          autoCorrect={false}
          returnKeyType="search"
        />
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
          {FILTERS.map((filter) => (
            <Chip
              key={filter.label}
              label={filter.label}
              selected={status === filter.status}
              onPress={() => setStatus(filter.status)}
            />
          ))}
        </ScrollView>
        {query.error && items.length > 0 ? <OfflineNotice /> : null}
      </View>
      <FlatList
        data={items}
        keyExtractor={(invoice) => String(invoice.id)}
        renderItem={({ item }) => (
          <InvoiceRow
            invoice={item}
            onPress={() => router.push({ pathname: '/invoice/[id]', params: { id: String(item.id) } })}
          />
        )}
        contentContainerStyle={styles.list}
        keyboardShouldPersistTaps="handled"
        ListEmptyComponent={empty}
        refreshing={query.isRefetching && !query.isFetchingNextPage}
        onRefresh={() => void query.refetch()}
        onEndReached={() => {
          if (query.hasNextPage && !query.isFetchingNextPage) void query.fetchNextPage();
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  controls: { padding: 16, paddingBottom: 8, gap: 12 },
  chips: { gap: 8 },
  list: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 10 },
});
