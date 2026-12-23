import { AuthRequest, exchangeCodeAsync, makeRedirectUri } from 'expo-auth-session';

import { ApiError, fetchWithTimeout } from '@/api/client';
import { API_URL } from '@/lib/config';

import type { Tokens } from './tokens';

const SCOPES = ['invoices'];
const discovery = { authorizationEndpoint: `${API_URL}/authorize`, tokenEndpoint: `${API_URL}/token` };

/** Hisaab has no fixed app ids: each install registers itself as a public client (RFC 7591). */
async function registerClient(redirectUri: string): Promise<string> {
  const response = await fetchWithTimeout(`${API_URL}/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      client_name: 'Hisaab mobile app',
      redirect_uris: [redirectUri],
      grant_types: ['authorization_code', 'refresh_token'],
      response_types: ['code'],
      token_endpoint_auth_method: 'none',
    }),
  });
  if (!response.ok) throw new ApiError(response.status, "Hisaab couldn't start the sign-in. Try again.");
  return (await response.json()).client_id;
}

/** Sign in through the system browser with PKCE. Returns null if the person closed it. */
export async function signInWithBrowser(): Promise<Tokens | null> {
  const redirectUri = makeRedirectUri({ native: 'hisaab://oauth', scheme: 'hisaab', path: 'oauth' });
  const clientId = await registerClient(redirectUri);
  const request = new AuthRequest({ clientId, redirectUri, scopes: SCOPES, usePKCE: true });
  const result = await request.promptAsync(discovery);
  if (result.type !== 'success') {
    if (result.type === 'error') throw new ApiError(400, 'Sign-in was declined.');
    return null;
  }
  const tokens = await exchangeCodeAsync(
    {
      clientId,
      redirectUri,
      code: result.params.code,
      extraParams: { code_verifier: request.codeVerifier ?? '' },
    },
    discovery,
  );
  if (!tokens.refreshToken) throw new ApiError(400, 'Sign-in did not finish. Try again.');
  return { clientId, accessToken: tokens.accessToken, refreshToken: tokens.refreshToken };
}
