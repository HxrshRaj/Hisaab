import { API_URL } from '@/lib/config';

import type { components } from './schema';

type Schemas = components['schemas'];
export type Profile = Schemas['ProfileOut'];
export type Dashboard = Schemas['DashboardOut'];
export type InvoiceSummary = Schemas['InvoiceSummaryOut'];
export type InvoicePage = Schemas['InvoicePageOut'];
export type Invoice = Schemas['InvoiceOut'];
export type InvoiceCreate = Schemas['InvoiceCreateIn'];
export type InvoiceUpdate = Schemas['InvoiceUpdateIn'];
export type InvoiceStatus = InvoiceSummary['status'];
export type Device = Schemas['DeviceIn'];

/** status 0 means the server could not be reached. The message is safe to show. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export interface TokenSource {
  /** A current access token, or null when signed out. */
  access(): Promise<string | null>;
  /** Exchange the refresh token. Null means the person has to sign in again. */
  refresh(rejected: string): Promise<string | null>;
}

// The free server sleeps when idle and can take most of a minute to answer its first request.
const TIMEOUT_MS = 75_000;

export async function fetchWithTimeout(url: string, init: RequestInit = {}): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch {
    throw new ApiError(0, "Can't reach Hisaab. Check your connection and try again.");
  } finally {
    clearTimeout(timer);
  }
}

export function createApi(tokens: TokenSource, onSignedOut: () => void) {
  async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const send = (token: string | null) =>
      fetchWithTimeout(`${API_URL}/api/v1${path}`, {
        method,
        headers: {
          Accept: 'application/json',
          ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });

    const token = await tokens.access();
    let response = await send(token);
    if (response.status === 401 && token) {
      const renewed = await tokens.refresh(token);
      if (renewed) response = await send(renewed);
    }
    if (response.status === 401) {
      onSignedOut();
      throw new ApiError(401, 'Sign in again to continue.');
    }
    if (response.status === 204) return undefined as T;
    const data = await response.json().catch(() => null);
    if (!response.ok || data === null) {
      throw new ApiError(response.status, data?.message ?? 'Hisaab had a problem. Try again in a moment.');
    }
    return data as T;
  }

  return {
    me: () => request<Profile>('GET', '/me'),
    dashboard: () => request<Dashboard>('GET', '/dashboard'),
    invoices: ({ status, q, cursor }: { status?: InvoiceStatus; q?: string; cursor?: number }) => {
      const query = [
        status && `status=${status}`,
        q && `q=${encodeURIComponent(q)}`,
        cursor && `cursor=${cursor}`,
      ].filter(Boolean);
      return request<InvoicePage>('GET', `/invoices${query.length ? `?${query.join('&')}` : ''}`);
    },
    invoice: (id: number) => request<Invoice>('GET', `/invoices/${id}`),
    createInvoice: (body: InvoiceCreate) => request<Invoice>('POST', '/invoices', body),
    updateInvoice: (id: number, body: InvoiceUpdate) => request<Invoice>('PUT', `/invoices/${id}`, body),
    sendInvoice: (id: number) => request<Invoice>('POST', `/invoices/${id}/send`),
    markPaid: (id: number) => request<Invoice>('POST', `/invoices/${id}/paid`),
    addDevice: (body: Device) => request<void>('POST', '/devices', body),
    removeDevice: (body: Device) => request<void>('POST', '/devices/remove', body),
    /** Where to download the PDF, with a token that was just checked. */
    pdfRequest: async (id: number) => {
      await request<Profile>('GET', '/me'); // renews an expired token first
      return {
        url: `${API_URL}/api/v1/invoices/${id}/pdf`,
        headers: { Authorization: `Bearer ${await tokens.access()}` },
      };
    },
  };
}

export type Api = ReturnType<typeof createApi>;
