import { screen } from '@testing-library/react-native';
import { renderRouter } from 'expo-router/testing-library';

import { redirectSystemPath } from '@/app/+native-intent';
import { TokenStore } from '@/auth/tokens';

jest.setTimeout(60_000); // the first render compiles every screen

describe('first screen', () => {
  it('is sign-in when nobody is signed in', async () => {
    jest.spyOn(TokenStore.prototype, 'load').mockResolvedValue(false);
    await renderRouter('src/app', { initialUrl: '/' });
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeOnTheScreen();
  });
});

describe('links into the app', () => {
  it('returns to the sign-in screen after the browser finishes', () => {
    expect(redirectSystemPath({ path: 'hisaab://oauth?code=abc&state=xyz', initial: false })).toBe('/sign-in');
    expect(redirectSystemPath({ path: '/oauth?error=access_denied', initial: true })).toBe('/sign-in');
  });

  it('leaves other links alone', () => {
    expect(redirectSystemPath({ path: '/invoice/7', initial: true })).toBe('/invoice/7');
  });
});
