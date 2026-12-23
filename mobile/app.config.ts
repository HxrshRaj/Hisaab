import type { ExpoConfig } from 'expo/config';

// EXPO_PUBLIC_API_URL points the app at a server; the default is the live demo.
const apiUrl = process.env.EXPO_PUBLIC_API_URL ?? 'https://hisaab-88sd.onrender.com';
// Phone notifications need an Expo project id (free). Without one the app hides the option.
const projectId = process.env.EXPO_PROJECT_ID;

const config: ExpoConfig = {
  name: 'Hisaab',
  slug: 'hisaab',
  version: '1.0.0',
  scheme: 'hisaab',
  orientation: 'portrait',
  userInterfaceStyle: 'automatic',
  icon: './assets/icon.png',
  ios: { bundleIdentifier: 'com.hxrshraj.hisaab', supportsTablet: true },
  android: {
    package: 'com.hxrshraj.hisaab',
    allowBackup: false, // tokens and cached invoices stay on this phone
    adaptiveIcon: {
      backgroundColor: '#9E1B32',
      foregroundImage: './assets/android-icon-foreground.png',
      monochromeImage: './assets/android-icon-monochrome.png',
    },
  },
  plugins: [
    'expo-router',
    'expo-system-ui',
    'expo-secure-store',
    'expo-web-browser',
    'expo-sharing',
    'expo-notifications',
    // Plain HTTP only for a local test server, never in the published build.
    ['expo-build-properties', { android: { usesCleartextTraffic: apiUrl.startsWith('http://') } }],
  ],
  extra: { apiUrl, ...(projectId ? { eas: { projectId } } : {}) },
};

export default config;
