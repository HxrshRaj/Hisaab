import { useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import { useSession } from '@/auth/session';
import { Button, Notice, Txt } from '@/components/ui';

export default function SignIn() {
  const { signIn } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const start = async () => {
    setBusy(true);
    setError('');
    try {
      await signIn();
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Sign-in did not finish. Try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.content}>
      <Txt accessibilityRole="header" style={styles.title}>
        Hisaab
      </Txt>
      <Txt muted>Create GST invoices, share them with clients and see who still owes you.</Txt>
      {error ? <Notice tone="danger">{error}</Notice> : null}
      <Button title="Sign in" onPress={() => void start()} busy={busy} />
      <Txt muted style={styles.small}>
        You sign in on Hisaab’s own page in your browser, so this app never sees your password. The free server can
        take up to a minute to wake.
      </Txt>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { flexGrow: 1, justifyContent: 'center', padding: 24, gap: 20 },
  title: { fontSize: 40, fontWeight: '800' },
  small: { fontSize: 14 },
});
