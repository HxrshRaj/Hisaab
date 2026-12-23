import { emptyLine, estimateTotal, formOf, newForm, toBody, validate, type FormFields } from '@/lib/invoice-form';

import { invoice } from './fixtures';

const good: FormFields = {
  ...newForm(true),
  clientName: ' Acme ',
  dueDate: '2026-12-31',
  lines: [{ description: 'Logo', quantity: '2', price: '1,500.50', hsn: '' }],
};
const today = '2026-12-23';

test('accepts a complete form and totals it exactly', () => {
  expect(validate(good, today)).toEqual({});
  expect(estimateTotal(good)).toBe(354118);
});

test.each([
  ['clientName', { clientName: '  ' }],
  ['clientEmail', { clientEmail: 'nope' }],
  ['dueDate', { dueDate: '2026-02-30' }],
  ['dueDate', { dueDate: '2026-12-01' }],
  ['lines.0.description', { lines: [{ ...emptyLine, price: '5' }] }],
  ['lines.0.quantity', { lines: [{ ...good.lines[0], quantity: '0' }] }],
  ['lines.0.price', { lines: [{ ...good.lines[0], price: '1.234' }] }],
  ['lines.0.price', { lines: [{ ...good.lines[0], price: '0' }] }],
])('rejects a bad %s', (field, change) => {
  expect(Object.keys(validate({ ...good, ...change }, today))).toEqual([field]);
});

test('sends trimmed values and exact decimals', () => {
  const body = toBody(good);
  expect(body.client_name).toBe('Acme');
  expect(body.line_items[0]).toMatchObject({ quantity: '2', unit_price_rupees: '1500.50' });
});

test('never sends client details the form does not show, so they cannot be blanked', () => {
  const body = toBody(formOf(invoice), invoice);
  expect(body).not.toHaveProperty('client_gstin');
  expect(body).not.toHaveProperty('client_address');
  expect(body.place_of_supply).toBe('29');
  expect(body.line_items[0].hsn_sac).toBe('998391');
});

test('switching to another client drops the old place of supply and blank email', () => {
  const body = toBody({ ...formOf(invoice), clientName: 'Someone Else', clientEmail: '' }, invoice);
  expect(body).not.toHaveProperty('place_of_supply');
  expect(body).not.toHaveProperty('client_email');
});
