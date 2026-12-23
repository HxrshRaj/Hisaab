import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Alert, RefreshControl, ScrollView, StyleSheet, View } from 'react-native';

import { useApi, useSession } from '@/auth/session';
import { Button, Card, ErrorState, Loading, Notice, OfflineNotice, Txt } from '@/components/ui';
import { useDashboard, useProfile } from '@/hooks/invoices';
import { formatInr } from '@/lib/format';
import { enablePush, pushAvailable } from '@/lib/push';
import { useTheme } from '@/lib/theme';

function Figure({ label, paise, count, danger }: { label: string; paise: number; count: string; danger?: boolean }) {
  const theme = useTheme();
  return (
    <View accessible accessibilityLabel={`${label}: ${formatInr(paise)}, ${count}`}>
      <Card>
        <Txt muted>{label}</Txt>
        <Txt style={[styles.amount, danger && { color: theme.danger }]}>{formatInr(paise)}</Txt>
        <Txt muted style={styles.small}>
          {count}
        </Txt>
      </Card>
    </View>
  );
}

const invoices = (count: number) => `${count} invoice${count === 1 ? '' : 's'}`;

export default function DashboardScreen() {
  const router = useRouter();
  const api = useApi();
  const { signOut } = useSession();
  const profile = useProfile();
  const { data, error, isPending, isRefetching, refetch } = useDashboard();
  const [push, setPush] = useState<'idle' | 'on' | 'denied' | 'failed'>('idle');

  if (isPending) return <Loading label="Loading your dashboard" />;
  if (!data) return <ErrorState error={error as Error} onRetry={() => void refetch()} />;

  const turnOnPush = () =>
    enablePush(api).then(
      (granted) => setPush(granted ? 'on' : 'denied'),
      () => setPush('failed'),
    );
  const confirmSignOut = () =>
    Alert.alert('Sign out?', 'Invoices saved on this phone will be removed.', [
      { text: 'Stay signed in', style: 'cancel' },
      { text: 'Sign out', style: 'destructive', onPress: () => void signOut() },
    ]);

  return (
    <ScrollView
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={() => void refetch()} />}
    >
      {error ? <OfflineNotice /> : null}
      <Txt accessibilityRole="header" style={styles.title}>
        {profile.data?.business_name || 'Your business'}
      </Txt>
      <Figure label="Outstanding" paise={data.outstanding_paise} count={invoices(data.outstanding_count)} />
      <Figure
        label="Overdue"
        paise={data.overdue_paise}
        count={invoices(data.overdue_count)}
        danger={data.overdue_count > 0}
      />
      <Figure
        label="Paid this month"
        paise={data.paid_this_month_paise}
        count={invoices(data.paid_this_month_count)}
      />
      {data.awaiting_confirmation > 0 ? (
        <Notice>
          {`${invoices(data.awaiting_confirmation)} marked as paid by the client. Check your bank, then confirm.`}
        </Notice>
      ) : null}
      <Button title="New invoice" onPress={() => router.push('/invoice/new')} />
      {pushAvailable(profile.data?.push_enabled ?? false) && push !== 'on' ? (
        <Button kind="secondary" title="Notify me about overdue invoices" onPress={() => void turnOnPush()} />
      ) : null}
      {push === 'on' ? <Txt muted>You’ll get a notification when an invoice becomes overdue.</Txt> : null}
      {push === 'denied' ? <Notice>Allow notifications for Hisaab in your phone’s settings first.</Notice> : null}
      {push === 'failed' ? <Notice tone="danger">Couldn’t turn on notifications. Try again.</Notice> : null}
      <Button kind="secondary" title="Sign out" onPress={confirmSignOut} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { padding: 16, gap: 14 },
  title: { fontSize: 24, fontWeight: '700' },
  amount: { fontSize: 28, fontWeight: '700', fontVariant: ['tabular-nums'] },
  small: { fontSize: 14 },
});
