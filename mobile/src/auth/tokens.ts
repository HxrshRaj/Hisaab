import * as SecureStore from 'expo-secure-store';

import { ApiError, fetchWithTimeout, type TokenSource } from '@/api/client';
import { API_URL } from '@/lib/config';

export interface Tokens {
  clientId: string;
  accessToken: string;
  refreshToken: string;
}

const KEY = 'hisaab.tokens';

/**
 * Keeps the OAuth tokens in the phone's keystore. Hisaab rotates refresh tokens and ends the
 * whole sign-in if an old one is used twice, so only one refresh may ever be in flight.
 */
export class TokenStore implements TokenSource {
  private current: Tokens | null = null;
  private refreshing: Promise<string | null> | null = null;

  async load(): Promise<boolean> {
    try {
      const saved = await SecureStore.getItemAsync(KEY);
      this.current = saved ? (JSON.parse(saved) as Tokens) : null;
    } catch {
      this.current = null; // unreadable after a restore to another phone: sign in again
    }
    return this.current !== null;
  }

  async save(tokens: Tokens): Promise<void> {
    this.current = tokens;
    await SecureStore.setItemAsync(KEY, JSON.stringify(tokens), {
      keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
    });
  }

  async clear(): Promise<void> {
    this.current = null;
    await SecureStore.deleteItemAsync(KEY);
  }

  async access(): Promise<string | null> {
    return this.current?.accessToken ?? null;
  }

  refresh(rejected: string): Promise<string | null> {
    // Another request may have renewed the token while this one was on its way.
    if (this.current && this.current.accessToken !== rejected) return Promise.resolve(this.current.accessToken);
    this.refreshing ??= this.exchange().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  private async exchange(): Promise<string | null> {
    const tokens = this.current;
    if (!tokens) return null;
    const response = await fetchWithTimeout(`${API_URL}/token`, form({
      grant_type: 'refresh_token',
      refresh_token: tokens.refreshToken,
      client_id: tokens.clientId,
    }));
    if (response.status >= 500) throw new ApiError(response.status, 'Hisaab had a problem. Try again in a moment.');
    if (!response.ok) return null;
    const data = await response.json();
    await this.save({ ...tokens, accessToken: data.access_token, refreshToken: data.refresh_token });
    return data.access_token;
  }

  /** Tell the server to end this sign-in. Signing out still works offline. */
  async revoke(): Promise<void> {
    const tokens = this.current;
    if (!tokens) return;
    await fetchWithTimeout(`${API_URL}/revoke`, form({
      token: tokens.refreshToken,
      client_id: tokens.clientId,
    })).catch(() => undefined);
  }
}

export function form(fields: Record<string, string>): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json' },
    body: Object.entries(fields)
      .map(([name, value]) => `${name}=${encodeURIComponent(value)}`)
      .join('&'),
  };
}
