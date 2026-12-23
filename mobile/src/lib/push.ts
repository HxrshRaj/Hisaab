import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { AndroidImportance } from 'expo-notifications';
import { Platform } from 'react-native';

import type { Api, Device as PushDevice } from '@/api/client';

import { EXPO_PROJECT_ID } from './config';

const KEY = 'push-device';

/** Both sides have to be switched on: PUSH_ENABLED on the server, a project id in this build. */
export function pushAvailable(serverEnabled: boolean): boolean {
  return serverEnabled && Boolean(EXPO_PROJECT_ID) && Device.isDevice;
}

/** Ask for permission and register this phone. Returns false if the person said no. */
export async function enablePush(api: Api): Promise<boolean> {
  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync('overdue', {
      name: 'Overdue invoices',
      importance: AndroidImportance.DEFAULT,
    });
  }
  const { granted } = await Notifications.requestPermissionsAsync();
  if (!granted) return false;
  const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId: EXPO_PROJECT_ID });
  const device: PushDevice = { token, platform: Platform.OS === 'ios' ? 'ios' : 'android' };
  await api.addDevice(device);
  await AsyncStorage.setItem(KEY, JSON.stringify(device));
  return true;
}

export async function forgetThisPhone(api: Api): Promise<void> {
  const saved = await AsyncStorage.getItem(KEY);
  if (saved) await api.removeDevice(JSON.parse(saved)).catch(() => undefined);
}
