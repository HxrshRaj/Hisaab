import AsyncStorage from '@react-native-async-storage/async-storage';
import { useQueryClient } from '@tanstack/react-query';
import { createContext, use, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { createApi, type Api } from '@/api/client';
import { forgetThisPhone } from '@/lib/push';

import { signInWithBrowser } from './oauth';
import { TokenStore } from './tokens';

export type SessionStatus = 'loading' | 'signed-out' | 'signed-in';

interface Session {
  status: SessionStatus;
  api: Api;
  /** False when the person closed the browser without finishing. */
  signIn: () => Promise<boolean>;
  signOut: () => Promise<void>;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = use(SessionContext);
  if (!session) throw new Error('useSession needs a SessionProvider above it');
  return session;
}

export const useApi = (): Api => useSession().api;

export function SessionProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<SessionStatus>('loading');
  const [store] = useState(() => new TokenStore());

  const forget = useCallback(async () => {
    await store.clear();
    queryClient.clear();
    await AsyncStorage.clear(); // saved invoices must not outlive the sign-in
    setStatus('signed-out');
  }, [queryClient, store]);

  const api = useMemo(() => createApi(store, () => void forget()), [forget, store]);

  useEffect(() => {
    void store.load().then((found) => setStatus(found ? 'signed-in' : 'signed-out'));
  }, [store]);

  const value = useMemo<Session>(
    () => ({
      status,
      api,
      signIn: async () => {
        const tokens = await signInWithBrowser();
        if (!tokens) return false;
        await store.save(tokens);
        setStatus('signed-in');
        return true;
      },
      signOut: async () => {
        await forgetThisPhone(api);
        await store.revoke();
        await forget();
      },
    }),
    [api, forget, status, store],
  );
  return <SessionContext value={value}>{children}</SessionContext>;
}
