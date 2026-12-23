import { act, renderHook, waitFor } from '@testing-library/react-native';

import { ApiError, type Invoice } from '@/api/client';
import { keys, useChangeStatus } from '@/hooks/invoices';

import { fakeApi, invoice, setup } from './fixtures';

function seeded(markPaid: jest.Mock) {
  const { client, wrapper } = setup(fakeApi({ markPaid }));
  client.setQueryData(keys.invoice(7), invoice);
  client.setQueryData(keys.list(undefined, ''), { pages: [{ items: [invoice], next_cursor: null }], pageParams: [undefined] });
  const listStatus = () =>
    client.getQueryData<{ pages: { items: Invoice[] }[] }>(keys.list(undefined, ''))?.pages[0].items[0].status;
  const detailStatus = () => client.getQueryData<Invoice>(keys.invoice(7))?.status;
  return { wrapper, listStatus, detailStatus };
}

test('shows the invoice as paid before the server answers', async () => {
  let answer: (value: Invoice) => void = () => undefined;
  const markPaid = jest.fn(() => new Promise<Invoice>((resolve) => (answer = resolve)));
  const { wrapper, listStatus, detailStatus } = seeded(markPaid);
  const { result } = await renderHook(() => useChangeStatus(7, 'paid'), { wrapper });
  await act(async () => result.current.mutate());
  await waitFor(() => expect(markPaid).toHaveBeenCalledWith(7));
  expect([detailStatus(), listStatus()]).toEqual(['paid', 'paid']);
  await act(async () => answer({ ...invoice, status: 'paid', is_editable: false }));
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(detailStatus()).toBe('paid');
});

test('goes back to the old status when the server refuses', async () => {
  const { wrapper, listStatus, detailStatus } = seeded(jest.fn().mockRejectedValue(new ApiError(409, 'Already cancelled')));
  const { result } = await renderHook(() => useChangeStatus(7, 'paid'), { wrapper });
  await act(async () => result.current.mutate());
  await waitFor(() => expect(result.current.isError).toBe(true));
  expect([detailStatus(), listStatus()]).toEqual(['overdue', 'overdue']);
});
