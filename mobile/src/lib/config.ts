import Constants from 'expo-constants';

export const API_URL = String(Constants.expoConfig?.extra?.apiUrl ?? 'https://hisaab-88sd.onrender.com').replace(
  /\/+$/,
  '',
);

export const EXPO_PROJECT_ID: string | undefined = Constants.expoConfig?.extra?.eas?.projectId;
