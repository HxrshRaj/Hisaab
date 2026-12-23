import { useColorScheme } from 'react-native';

import type { InvoiceStatus } from '@/api/client';

// The website's colours: the red comes from the bahi-khata, the red cloth ledger.
const light = {
  background: '#F7F5F5',
  card: '#FFFFFF',
  text: '#221A1C',
  muted: '#6B6064',
  border: '#E4DDDF',
  primary: '#9E1B32',
  onPrimary: '#FFFFFF',
  danger: '#B3261E',
  dangerSoft: '#FBE9E7',
  warning: '#7A4F00',
  warningSoft: '#FFF3D6',
  success: '#17694A',
  successSoft: '#E2F2EA',
  neutralSoft: '#EEE9EA',
};

const dark: typeof light = {
  background: '#161213',
  card: '#211B1D',
  text: '#F3ECEE',
  muted: '#B9ABAF',
  border: '#3B3134',
  primary: '#FFB2BC',
  onPrimary: '#5C0A1C',
  danger: '#FFB4AB',
  dangerSoft: '#47201D',
  warning: '#FFD27A',
  warningSoft: '#3E2F0C',
  success: '#7FE0BA',
  successSoft: '#123A2C',
  neutralSoft: '#332B2D',
};

export type Theme = typeof light;

export function useTheme(): Theme {
  return useColorScheme() === 'dark' ? dark : light;
}

export const STATUS_LABEL: Record<InvoiceStatus, string> = {
  draft: 'Draft',
  sent: 'Sent',
  client_marked_paid: 'Confirm payment',
  paid: 'Paid',
  cancelled: 'Cancelled',
  overdue: 'Overdue',
};

export function statusColors(status: InvoiceStatus, theme: Theme): { color: string; backgroundColor: string } {
  switch (status) {
    case 'overdue':
      return { color: theme.danger, backgroundColor: theme.dangerSoft };
    case 'client_marked_paid':
      return { color: theme.warning, backgroundColor: theme.warningSoft };
    case 'paid':
      return { color: theme.success, backgroundColor: theme.successSoft };
    default:
      return { color: theme.text, backgroundColor: theme.neutralSoft };
  }
}
