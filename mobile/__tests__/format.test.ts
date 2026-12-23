import { formatDate, formatInr, indianDate } from '@/lib/format';

test.each([
  [0, '₹0'],
  [99900, '₹999'],
  [354118, '₹3,541.18'],
  [1234567800, '₹1,23,45,678'],
  [5, '₹0.05'],
  [-150000, '-₹1,500'],
])('formats %i paise as %s', (paise, expected) => {
  expect(formatInr(paise)).toBe(expected);
});

test('formats dates without shifting the day', () => {
  expect(formatDate('2026-12-05')).toBe('5 Dec 2026');
});

test('uses the date in India, not UTC', () => {
  const lateEveningUtc = new Date('2026-12-31T19:00:00Z'); // already 1 Jan in India
  expect(indianDate(0, lateEveningUtc)).toBe('2027-01-01');
  expect(indianDate(7, lateEveningUtc)).toBe('2027-01-08');
});
