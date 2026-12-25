/*
 * Days as the person sees them. The server stores times in UTC without saying
 * so ("2026-12-25T21:00:00"), and a bare date ("2026-12-25") read by the browser
 * means midnight UTC. Both land on the wrong day for anyone far from UTC.
 */
const pad = (n) => String(n).padStart(2, '0');

export const dayOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** A server timestamp as the local YYYY-MM-DD it happened on ('' if there is none). */
export function localDay(stamp) {
  if (!stamp) return '';
  const d = new Date(/(Z|[+-]\d\d:?\d\d)$/.test(stamp) ? stamp : `${stamp}Z`);
  return Number.isNaN(d.getTime()) ? '' : dayOf(d);
}

/** Due before today. Due today isn't late. */
export const isPastDue = (due, now = new Date()) =>
  /^\d{4}-\d{2}-\d{2}$/.test(due || '') && due < dayOf(now);
