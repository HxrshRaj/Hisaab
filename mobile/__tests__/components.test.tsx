import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { InvoiceDetail } from '@/components/invoice-detail';
import { InvoiceForm } from '@/components/invoice-form';
import { InvoiceRow } from '@/components/invoice-row';
import { newForm } from '@/lib/invoice-form';

import { fakeApi, invoice, setup } from './fixtures';

jest.mock('@/lib/share', () => ({ sharePdf: jest.fn() }));

test('a row reads out as one sentence and opens the invoice', async () => {
  const open = jest.fn();
  await render(<InvoiceRow invoice={invoice} onPress={open} />);
  await fireEvent.press(
    screen.getByRole('button', {
      name: 'Kettle & Clove Cafe, ₹3,541.18, Overdue, Due 10 Dec 2026, HSB-2026-27-0007',
    }),
  );
  expect(open).toHaveBeenCalled();
});

test('the form explains what is missing and saves only when it is right', async () => {
  const save = jest.fn();
  await render(<InvoiceForm initial={newForm(false)} submitLabel="Save draft" busy={false} onSubmit={save} />);
  await fireEvent.press(screen.getByRole('button', { name: 'Save draft' }));
  expect(screen.getByText('Enter the client’s name')).toBeTruthy();
  expect(save).not.toHaveBeenCalled();

  await fireEvent.changeText(screen.getByLabelText('Client name'), 'Acme');
  await fireEvent.changeText(screen.getByLabelText('Item 1 description'), 'Logo');
  await fireEvent.changeText(screen.getByLabelText('Item 1 price (₹)'), '1000');
  await fireEvent.press(screen.getByRole('button', { name: '18%' }));
  expect(screen.getByText('Total ₹1,180')).toBeTruthy();
  await fireEvent.press(screen.getByRole('button', { name: 'Save draft' }));
  expect(save).toHaveBeenCalledWith(expect.objectContaining({ clientName: 'Acme', gstRate: 18 }));
});

test('items can be added and removed', async () => {
  await render(<InvoiceForm initial={newForm(false)} submitLabel="Save" busy={false} onSubmit={jest.fn()} />);
  expect(screen.queryByRole('button', { name: 'Remove item 1' })).toBeNull();
  await fireEvent.press(screen.getByRole('button', { name: 'Add item' }));
  await fireEvent.press(screen.getByRole('button', { name: 'Remove item 1' }));
  expect(screen.queryByLabelText('Item 2 description')).toBeNull();
});

test('marking as paid asks first', async () => {
  const markPaid = jest.fn().mockResolvedValue({ ...invoice, status: 'paid' });
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
  const { wrapper } = setup(fakeApi({ markPaid }));
  await render(<InvoiceDetail invoice={invoice} stale={false} onEdit={jest.fn()} />, { wrapper });
  await fireEvent.press(screen.getByRole('button', { name: 'Mark as paid' }));
  expect(markPaid).not.toHaveBeenCalled();
  const [title, message, buttons] = alert.mock.calls[0];
  expect(title).toBe('Mark as paid?');
  expect(message).toContain('₹3,541.18 from Kettle & Clove Cafe');
  buttons?.find((b) => b.text === 'Mark as paid')?.onPress?.();
  await waitFor(() => expect(markPaid).toHaveBeenCalledWith(7));
});

test('a draft has no link to share, and a paid invoice cannot be edited', async () => {
  const { wrapper } = setup(fakeApi());
  const { rerender } = await render(
    <InvoiceDetail invoice={{ ...invoice, status: 'draft', public_url: null }} stale={false} onEdit={jest.fn()} />,
    { wrapper },
  );
  expect(screen.queryByRole('button', { name: 'Share link' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Mark as sent' })).toBeTruthy();
  await rerender(
    <InvoiceDetail invoice={{ ...invoice, status: 'paid', is_editable: false }} stale onEdit={jest.fn()} />,
  );
  expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
  expect(screen.getByText(/saved on this phone/)).toBeTruthy();
});
