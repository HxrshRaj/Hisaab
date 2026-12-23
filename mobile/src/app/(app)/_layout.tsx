import * as Notifications from 'expo-notifications';
import { Stack, useRouter } from 'expo-router';
import { useEffect } from 'react';

import { useTheme } from '@/lib/theme';

/** Tapping an overdue notice opens that invoice. */
function useOpenInvoiceFromNotification() {
  const router = useRouter();
  const response = Notifications.useLastNotificationResponse();
  const id = Number(response?.notification.request.content.data?.invoiceId);
  useEffect(() => {
    if (!Number.isInteger(id)) return;
    router.push({ pathname: '/invoice/[id]', params: { id: String(id) } });
    void Notifications.clearLastNotificationResponseAsync();
  }, [id, router]);
}

export default function AppLayout() {
  const theme = useTheme();
  useOpenInvoiceFromNotification();
  return (
    <Stack
      screenOptions={{
        headerStyle: { backgroundColor: theme.card },
        headerTintColor: theme.text,
        contentStyle: { backgroundColor: theme.background },
      }}
    >
      <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
      <Stack.Screen name="invoice/new" options={{ title: 'New invoice' }} />
      <Stack.Screen name="invoice/[id]" options={{ title: 'Invoice' }} />
      <Stack.Screen name="invoice/edit/[id]" options={{ title: 'Edit invoice' }} />
    </Stack>
  );
}
