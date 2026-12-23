import type { Invoice, InvoiceCreate } from '@/api/client';

import { indianDate } from './format';

export const GST_RATES = [0, 5, 12, 18, 28] as const;
export type GstRate = (typeof GST_RATES)[number];

export interface LineFields {
  description: string;
  quantity: string;
  price: string;
  hsn: string;
}

export interface FormFields {
  clientName: string;
  clientEmail: string;
  dueDate: string;
  gstRate: GstRate;
  notes: string;
  lines: LineFields[];
}

export const emptyLine: LineFields = { description: '', quantity: '1', price: '', hsn: '' };

export function newForm(gstRegistered: boolean): FormFields {
  return {
    clientName: '',
    clientEmail: '',
    dueDate: indianDate(15),
    gstRate: gstRegistered ? 18 : 0,
    notes: '',
    lines: [emptyLine],
  };
}

export function formOf(invoice: Invoice): FormFields {
  return {
    clientName: invoice.client_name,
    clientEmail: invoice.client_email,
    dueDate: invoice.due_date,
    gstRate: invoice.gst_rate as GstRate,
    notes: invoice.notes,
    lines: invoice.line_items.map((line) => ({
      description: line.description,
      quantity: line.quantity,
      price: line.unit_price_rupees,
      hsn: line.hsn_sac,
    })),
  };
}

const plainNumber = (value: string) => value.replace(/[₹,\s]/g, '');

/** An exact decimal with at most `places` decimals, scaled to an integer; null if it isn't one. */
function scaled(value: string, places: number): number | null {
  const match = /^(\d{1,9})(?:\.(\d*))?$/.exec(plainNumber(value));
  if (!match || (match[2] ?? '').length > places) return null;
  return Number(match[1]) * 10 ** places + Number((match[2] ?? '').padEnd(places, '0') || 0);
}

function isRealDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
}

/** Problems by field name ('clientName', 'lines.0.price', ...). The server checks everything again. */
export function validate(form: FormFields, issueDate: string = indianDate()): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!form.clientName.trim()) errors.clientName = 'Enter the client’s name';
  if (form.clientEmail.trim() && !/^[^@\s]+@[^@\s]+\.[^@\s.]+$/.test(form.clientEmail.trim())) {
    errors.clientEmail = 'Use an address like name@company.com';
  }
  if (!isRealDate(form.dueDate)) errors.dueDate = 'Use a date like 2026-12-31';
  else if (form.dueDate < issueDate) errors.dueDate = 'The due date can’t be before the invoice date';
  form.lines.forEach((line, index) => {
    if (!line.description.trim()) errors[`lines.${index}.description`] = 'Say what this is for';
    const quantity = scaled(line.quantity, 3);
    if (!quantity || quantity > 100_000_000) errors[`lines.${index}.quantity`] = 'Enter a number above 0';
    if (scaled(line.price, 2) === null) errors[`lines.${index}.price`] = 'Enter a price in rupees';
  });
  if (!Object.keys(errors).length && estimateTotal(form) <= 0) {
    errors['lines.0.price'] = 'The total has to be more than ₹0';
  }
  return errors;
}

/** The total in paise while typing. The server works out the real one, including the tax split. */
export function estimateTotal(form: FormFields): number {
  const subtotal = form.lines.reduce(
    (sum, line) => sum + Math.round(((scaled(line.quantity, 3) ?? 0) * (scaled(line.price, 2) ?? 0)) / 1000),
    0,
  );
  return subtotal + Math.round((subtotal * form.gstRate) / 100);
}

type Body = Omit<InvoiceCreate, 'idempotency_key' | 'send'>;

/**
 * Leaves out what this app doesn't show (GSTIN, address, state), so the server keeps it as it is.
 * The place of supply goes back unchanged, because it decides between CGST + SGST and IGST.
 */
export function toBody(form: FormFields, existing?: Invoice): Body {
  const clientName = form.clientName.trim();
  const clientEmail = form.clientEmail.trim();
  const sameClient = existing?.client_name.toLowerCase() === clientName.toLowerCase();
  return {
    client_name: clientName,
    ...(clientEmail || sameClient ? { client_email: clientEmail } : {}),
    ...(existing && sameClient ? { place_of_supply: existing.place_of_supply } : {}),
    due_date: form.dueDate,
    gst_rate: form.gstRate,
    notes: form.notes.trim(),
    line_items: form.lines.map((line) => ({
      description: line.description.trim(),
      quantity: plainNumber(line.quantity) as unknown as number, // sent as text to stay exact
      unit_price_rupees: plainNumber(line.price) as unknown as number,
      hsn_sac: line.hsn,
    })),
  };
}
