/** Paise to rupees with Indian digit grouping: 12345678 -> ₹1,23,456.78. Whole rupees drop the .00. */
export function formatInr(paise: number): string {
  const sign = paise < 0 ? '-' : '';
  const absolute = Math.abs(Math.round(paise));
  const rupees = String(Math.floor(absolute / 100));
  const rest = absolute % 100;
  const last3 = rupees.slice(-3);
  const head = rupees.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',');
  return `${sign}₹${head ? `${head},` : ''}${last3}${rest ? `.${String(rest).padStart(2, '0')}` : ''}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** '2026-12-05' -> '5 Dec 2026'. Works on the text, so no time zone can shift the day. */
export function formatDate(iso: string): string {
  const [year, month, day] = iso.slice(0, 10).split('-').map(Number);
  return `${day} ${MONTHS[month - 1]} ${year}`;
}

/** Today's date in India plus `days`, as YYYY-MM-DD. The server uses Indian dates too. */
export function indianDate(days = 0, now: Date = new Date()): string {
  return new Date(now.getTime() + (5.5 * 3600 + days * 86400) * 1000).toISOString().slice(0, 10);
}
