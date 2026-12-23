import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useState } from 'react';

import { SessionProvider, useSession } from '@/auth/session';
import { Loading } from '@/components/ui';
import { CACHE_MAX_AGE, createQueryClient, persister } from '@/lib/query';
import { useTheme } from '@/lib/theme';

function Screens() {
  const { status } = useSession();
  const theme = useTheme();
  if (status === 'loading') return <Loading label="Opening Hisaab" />;
  return (
    <Stack
      screenOptions={{
        headerStyle: { backgroundColor: theme.card },
        headerTintColor: theme.text,
        contentStyle: { backgroundColor: theme.background },
      }}
    >
      <Stack.Protected guard={status === 'signed-in'}>
        <Stack.Screen name="(app)" options={{ headerShown: false }} />
      </Stack.Protected>
      <Stack.Protected guard={status === 'signed-out'}>
        <Stack.Screen name="sign-in" options={{ headerShown: false }} />
      </Stack.Protected>
      <Stack.Screen name="oauth" options={{ headerShown: false }} />
    </Stack>
  );
}

export default function RootLayout() {
  const [client] = useState(createQueryClient);
  return (
    <PersistQueryClientProvider client={client} persistOptions={{ persister, maxAge: CACHE_MAX_AGE, buster: 'v1' }}>
      <SessionProvider>
        <StatusBar style="auto" />
        <Screens />
      </SessionProvider>
    </PersistQueryClientProvider>
  );
}
