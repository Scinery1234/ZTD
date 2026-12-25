import { dayOf } from './dates';

/*
 * "Buy milk @home !urgent ~weekly ^friday" for guest mode, which has no server
 * to read it. Same rules as parse_task_input / parse_due in the backend.
 */
const WEEKDAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];
const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];

const plusDays = (now, n) => dayOf(new Date(now.getFullYear(), now.getMonth(), now.getDate() + n));

/** A typed due date as YYYY-MM-DD, or null when it isn't one. */
export function parseDue(value, now = new Date()) {
  const text = String(value || '').trim().toLowerCase().replace(/\s+/g, ' ').replace(/^(by|on|due|before) /, '');
  if (!text) return null;
  const iso = text.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (iso) {
    const d = new Date(+iso[1], +iso[2] - 1, +iso[3]);
    return dayOf(d) === text ? text : null;
  }
  if (/^(today|tonight|this (morning|afternoon|evening)|eod|end of (the )?day)$/.test(text)) return plusDays(now, 0);
  if (/^(tomorrow|tmrw|tmr)$/.test(text)) return plusDays(now, 1);
  if (text === 'next week') return plusDays(now, 7);
  if (/^(eom|end of (the |this )?month)$/.test(text)) return dayOf(new Date(now.getFullYear(), now.getMonth() + 1, 0));
  const ahead = text.match(/^in (\d{1,3}|an?) (day|week|month)s?$/);
  if (ahead) {
    const n = Number(ahead[1]) || 1;
    if (ahead[2] === 'month') return dayOf(new Date(now.getFullYear(), now.getMonth() + n, now.getDate()));
    return plusDays(now, n * (ahead[2] === 'week' ? 7 : 1));
  }
  const day = text.match(/^(this |next )?(sun|mon|tue|wed|thu|fri|sat)(day|s|sday|nesday|nes|r|rs|rsday|urday)?$/);
  if (day) {
    const target = WEEKDAYS.indexOf(day[2]);
    if (day[1] === 'next ') return plusDays(now, 7 - ((now.getDay() + 6) % 7) + ((target + 6) % 7));
    return plusDays(now, (target - now.getDay() + 7) % 7);
  }
  const words = text.replace(/,| of/g, '').split(' ');         // "15 jan", "jan 15th 2027"
  const date = Number((words.find((w) => /^\d{1,2}(st|nd|rd|th)?$/.test(w)) || '').replace(/\D/g, ''));
  const month = MONTHS.indexOf((words.find((w) => /^[a-z]{3,9}$/.test(w)) || '').slice(0, 3));
  const year = Number(words.find((w) => /^\d{4}$/.test(w)) || 0);
  if (!date || month < 0 || words.length !== (year ? 3 : 2)) return null;
  let d = new Date(year || now.getFullYear(), month, date);
  if (d.getMonth() !== month) return null;                    // 31 Feb
  if (!year && dayOf(d) < dayOf(now)) d = new Date(now.getFullYear() + 1, month, date);
  return dayOf(d);
}

const MARKERS = [
  ['category', /\s+@([^@!~^]+)$/],
  ['priority', /\s*!\s*(urgent|today|tomorrow|later)$/i],
  ['recurring', /\s*~\s*(daily|weekly|monthly)$/i],
  ['due', /\s*\^\s*([^@!~^]+)$/],
];

/** The shortcuts can come in any order: read them off the end one at a time. */
export function parseTaskInput(input, now = new Date()) {
  let rest = String(input || '').trim();
  const found = {};
  for (let again = true; again;) {
    again = false;
    for (const [kind, pattern] of MARKERS) {
      const m = kind in found ? null : rest.match(pattern);
      const before = m && rest.slice(0, m.index).trim();
      const value = before && (kind === 'due' ? parseDue(m[1], now) : m[1].trim());
      if (value) {
        found[kind] = kind === 'category' ? value : value.toLowerCase();
        rest = before;
        again = true;
      }
    }
  }
  return {
    description: rest,
    category: found.category || '',
    priority: found.priority || '',
    recurring: found.recurring || '',
    due: found.due || null,
  };
}
