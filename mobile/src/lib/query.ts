import AsyncStorage from '@react-native-async-storage/async-storage';
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister';
import { QueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';

export const CACHE_MAX_AGE = 7 * 24 * 3600 * 1000;

/** Retry when the server is unreachable or failing; never repeat a request it understood and refused. */
export function shouldRetry(failures: number, error: Error): boolean {
  return failures < 2 && error instanceof ApiError && (error.status === 0 || error.status >= 500);
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { staleTime: 30_000, gcTime: CACHE_MAX_AGE, retry: shouldRetry, networkMode: 'offlineFirst' },
      // Safe to repeat: creating carries an idempotency key and status changes are idempotent.
      mutations: { retry: shouldRetry, networkMode: 'offlineFirst' },
    },
  });
}

/** Saves query results on the phone, so invoices can still be read offline. */
export const persister = createAsyncStoragePersister({ storage: AsyncStorage, key: 'hisaab-cache' });
