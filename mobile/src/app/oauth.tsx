import { Redirect } from 'expo-router';

import { useSession } from '@/auth/session';
import { Loading } from '@/components/ui';

/**
 * hisaab://oauth is where the browser returns after sign-in. The sign-in screen reads the result
 * itself; this route only keeps the router from showing "not found" while that finishes.
 */
export default function OAuthReturn() {
  const { status } = useSession();
  return status === 'signed-in' ? <Redirect href="/" /> : <Loading label="Finishing sign-in" />;
}
