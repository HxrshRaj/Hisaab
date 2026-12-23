import * as SecureStore from 'expo-secure-store';

import { ApiError, createApi } from '@/api/client';
import { TokenStore } from '@/auth/tokens';
import { shouldRetry } from '@/lib/query';

jest.mock('expo-secure-store', () => ({
  WHEN_UNLOCKED_THIS_DEVICE_ONLY: 1,
  getItemAsync: jest.fn(),
  setItemAsync: jest.fn().mockResolvedValue(undefined),
  deleteItemAsync: jest.fn().mockResolvedValue(undefined),
}));

const reply = (status: number, body: unknown) =>
  ({ status, ok: status < 300, json: () => Promise.resolve(body) }) as Response;

async function signedIn() {
  const store = new TokenStore();
  await store.save({ clientId: 'c', accessToken: 'old', refreshToken: 'r1' });
  return store;
}

const fetchMock = jest.fn();
beforeEach(() => {
  fetchMock.mockReset();
  globalThis.fetch = fetchMock;
});

test('several expired requests share one refresh, because reusing a refresh token ends the sign-in', async () => {
  fetchMock.mockImplementation((url: string, init: RequestInit) => {
    if (url.endsWith('/token')) return Promise.resolve(reply(200, { access_token: 'new', refresh_token: 'r2' }));
    const token = (init.headers as Record<string, string>).Authorization;
    return Promise.resolve(token === 'Bearer new' ? reply(200, { ok: true }) : reply(401, {}));
  });
  const signedOut = jest.fn();
  const api = createApi(await signedIn(), signedOut);
  await Promise.all([api.me(), api.dashboard(), api.invoice(1)]);
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/token'))).toHaveLength(1);
  expect(signedOut).not.toHaveBeenCalled();
  expect(SecureStore.setItemAsync).toHaveBeenLastCalledWith(
    'hisaab.tokens',
    JSON.stringify({ clientId: 'c', accessToken: 'new', refreshToken: 'r2' }),
    expect.anything(),
  );
});

test('a refused refresh signs the person out', async () => {
  fetchMock.mockImplementation((url: string) => Promise.resolve(reply(url.endsWith('/token') ? 400 : 401, {})));
  const signedOut = jest.fn();
  await expect(createApi(await signedIn(), signedOut).me()).rejects.toMatchObject({ status: 401 });
  expect(signedOut).toHaveBeenCalledTimes(1);
});

test('being offline during a refresh does not sign the person out', async () => {
  fetchMock.mockImplementation((url: string) =>
    url.endsWith('/token') ? Promise.reject(new TypeError('offline')) : Promise.resolve(reply(401, {})),
  );
  const signedOut = jest.fn();
  await expect(createApi(await signedIn(), signedOut).me()).rejects.toMatchObject({ status: 0 });
  expect(signedOut).not.toHaveBeenCalled();
});

test('shows the server’s own message', async () => {
  fetchMock.mockResolvedValue(reply(422, { message: 'Client name: cannot be empty.' }));
  await expect(createApi(await signedIn(), jest.fn()).invoice(1)).rejects.toThrow('Client name: cannot be empty.');
});

test('retries only failures that can pass', () => {
  expect(shouldRetry(0, new ApiError(0, ''))).toBe(true);
  expect(shouldRetry(1, new ApiError(503, ''))).toBe(true);
  expect(shouldRetry(2, new ApiError(503, ''))).toBe(false);
  expect(shouldRetry(0, new ApiError(422, ''))).toBe(false);
});
