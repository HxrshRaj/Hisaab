import type { ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
  type TextInputProps,
  type TextProps,
} from 'react-native';

import type { InvoiceStatus } from '@/api/client';
import { STATUS_LABEL, statusColors, useTheme } from '@/lib/theme';

export function Txt({ muted, style, ...props }: TextProps & { muted?: boolean }) {
  const theme = useTheme();
  return <Text {...props} style={[{ color: muted ? theme.muted : theme.text, fontSize: 16 }, style]} />;
}

export function Card({ children }: { children: ReactNode }) {
  const theme = useTheme();
  return <View style={[styles.card, { backgroundColor: theme.card, borderColor: theme.border }]}>{children}</View>;
}

interface ButtonProps {
  title: string;
  onPress: () => void;
  kind?: 'primary' | 'secondary' | 'danger';
  busy?: boolean;
  disabled?: boolean;
  accessibilityLabel?: string;
}

export function Button({ title, onPress, kind = 'primary', busy, disabled, accessibilityLabel }: ButtonProps) {
  const theme = useTheme();
  const filled = kind === 'primary';
  const color = filled ? theme.onPrimary : kind === 'danger' ? theme.danger : theme.text;
  const off = Boolean(busy || disabled);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? title}
      accessibilityState={{ disabled: off, busy: Boolean(busy) }}
      disabled={off}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        {
          backgroundColor: filled ? theme.primary : theme.card,
          borderColor: filled ? theme.primary : theme.border,
          opacity: off ? 0.6 : pressed ? 0.8 : 1,
        },
      ]}
    >
      {busy ? <ActivityIndicator color={color} /> : <Text style={[styles.buttonText, { color }]}>{title}</Text>}
    </Pressable>
  );
}

export function Chip({ label, selected, onPress }: { label: string; selected: boolean; onPress: () => void }) {
  const theme = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected }}
      onPress={onPress}
      style={[
        styles.chip,
        {
          backgroundColor: selected ? theme.primary : theme.card,
          borderColor: selected ? theme.primary : theme.border,
        },
      ]}
    >
      <Text style={{ color: selected ? theme.onPrimary : theme.text, fontSize: 15 }}>{label}</Text>
    </Pressable>
  );
}

export function Field({ label, error, ...props }: TextInputProps & { label: string; error?: string }) {
  const theme = useTheme();
  return (
    <View style={styles.field}>
      <Txt muted style={styles.label}>
        {label}
      </Txt>
      <TextInput
        accessibilityLabel={label}
        accessibilityHint={error}
        placeholderTextColor={theme.muted}
        {...props}
        style={[
          styles.input,
          { color: theme.text, backgroundColor: theme.card, borderColor: error ? theme.danger : theme.border },
          props.multiline && styles.multiline,
        ]}
      />
      {error ? (
        <Text accessibilityRole="alert" style={{ color: theme.danger, fontSize: 14 }}>
          {error}
        </Text>
      ) : null}
    </View>
  );
}

export function StatusBadge({ status }: { status: InvoiceStatus }) {
  const theme = useTheme();
  const { color, backgroundColor } = statusColors(status, theme);
  return <Text style={[styles.badge, { color, backgroundColor }]}>{STATUS_LABEL[status]}</Text>;
}

export function Notice({ children, tone = 'warning' }: { children: ReactNode; tone?: 'warning' | 'danger' }) {
  const theme = useTheme();
  const danger = tone === 'danger';
  return (
    <Text
      accessibilityRole="alert"
      style={[
        styles.notice,
        {
          color: danger ? theme.danger : theme.warning,
          backgroundColor: danger ? theme.dangerSoft : theme.warningSoft,
        },
      ]}
    >
      {children}
    </Text>
  );
}

export function Loading({ label = 'Loading' }: { label?: string }) {
  const theme = useTheme();
  return (
    <View style={styles.center} accessible accessibilityLabel={label} accessibilityRole="progressbar">
      <ActivityIndicator size="large" color={theme.primary} />
      <Txt muted style={styles.centerText}>
        {label}. The free server can take up to a minute to wake.
      </Txt>
    </View>
  );
}

export function Message({ title, detail, children }: { title: string; detail?: string; children?: ReactNode }) {
  return (
    <View style={styles.center}>
      <Txt accessibilityRole="header" style={styles.messageTitle}>
        {title}
      </Txt>
      {detail ? (
        <Txt muted style={styles.centerText}>
          {detail}
        </Txt>
      ) : null}
      {children}
    </View>
  );
}

export function ErrorState({ error, onRetry }: { error: Error; onRetry: () => void }) {
  return (
    <Message title="That didn’t load" detail={error.message}>
      <Button title="Try again" onPress={onRetry} />
    </Message>
  );
}

/** Shown above saved data when a refresh failed. */
export function OfflineNotice() {
  return <Notice>Couldn’t refresh. Showing the copy saved on this phone.</Notice>;
}

const styles = StyleSheet.create({
  card: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 14, padding: 16, gap: 8 },
  button: {
    minHeight: 48,
    paddingHorizontal: 18,
    borderRadius: 12,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  buttonText: { fontSize: 16, fontWeight: '600' },
  chip: { minHeight: 44, paddingHorizontal: 14, borderRadius: 22, borderWidth: 1, justifyContent: 'center' },
  field: { gap: 6 },
  label: { fontSize: 14 },
  input: { minHeight: 48, borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, fontSize: 16 },
  multiline: { minHeight: 88, paddingVertical: 12, textAlignVertical: 'top' },
  badge: {
    fontSize: 13,
    fontWeight: '600',
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 10,
    overflow: 'hidden',
    alignSelf: 'flex-start',
  },
  notice: { padding: 12, borderRadius: 12, fontSize: 15, overflow: 'hidden' },
  center: { flexGrow: 1, alignItems: 'center', justifyContent: 'center', padding: 32, gap: 16 },
  centerText: { textAlign: 'center' },
  messageTitle: { fontSize: 20, fontWeight: '700', textAlign: 'center' },
});
