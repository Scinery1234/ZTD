/**
 * Reads plain-language dates and repeats out of what someone types, so
 * "call the dentist tomorrow" gets a due date without any symbols.
 *
 * It runs in the browser because "tomorrow" means the person's tomorrow: the
 * server's clock is UTC, up to a day behind Australia.
 *
 * Deliberately careful: only a date at the very start or end counts, and one
 * that belongs to the sentence ("plan for tomorrow", "Black Friday") is left
 * alone. TaskForm shows what was understood, with a way to turn it off.
 */
const DAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july',
  'august', 'september', 'october', 'november', 'december'];
const NUMBERS = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10 };

const DAY = DAYS.join('|');
const DAY_SHORT = 'sun|mon|tues?|weds?|thu(?:rs?)?|fri|sat';
const MONTH = `${MONTHS.join('|')}|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec`;
const PHRASE = [
  'today', 'tonight', 'tomorrow', 'tmrw',
  `(?:this |next )?(?:${DAY})`,
  `(?:this|next) (?:${DAY_SHORT})`,
  'next week', 'next month',
  `in (?:\\d{1,3}|${Object.keys(NUMBERS).join('|')}) (?:days?|weeks?|months?)`,
  `\\d{1,2}(?:st|nd|rd|th)? (?:of )?(?:${MONTH})(?: \\d{4})?`,
  `(?:${MONTH}) \\d{1,2}(?:st|nd|rd|th)?(?: \\d{4})?`,
  '\\d{4}-\\d{2}-\\d{2}',
  '\\d{1,2}/\\d{1,2}(?:/(?:\\d{4}|\\d{2}))?',
].join('|');
const REPEAT = `every (?:day|week|month|${DAY})`;
// "fri" and "sat" are only dates after a word that makes them one: "by fri".
const LEAD = '(?:(?:due|by|on|due by|due on) )?';
const AT_END = new RegExp(`^(.+?)[\\s]+${LEAD}(${REPEAT}|${PHRASE})( at \\d{1,2}(?:[:.]\\d{2})? ?(?:am|pm)?| \\d{1,2}(?:[:.]\\d{2})? ?(?:am|pm)| \\d{1,2}:\\d{2}| morning| afternoon| evening| night)?[.!]?$`, 'i');
const SHORT_AT_END = new RegExp(`^(.+?)\\s+(?:by|on|due) (${DAY_SHORT})[.!]?$`, 'i');
const AT_START = new RegExp(`^(today|tonight|tomorrow|tmrw|${REPEAT}|next week|(?:on |next |this )(?:${DAY}))[,:]? +(.+)$`, 'i');

// The date is part of what's being said when one of these comes just before it.
const BELONGS = /(?:^|\s)(?:for|about|of|from|until|till|til|since|after|before|with|the|a|an|and|or|to|vs|versus|between|than|is|are|was|'s|\S+['’]s|black|good|cyber|super|ash|shrove|page|chapter|step|room|unit|level|version)$/i;

const pad = (n) => String(n).padStart(2, '0');
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const plusDays = (now, n) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + n);

function realDate(y, m, d) {
  const x = new Date(y, m, d);
  return x.getFullYear() === y && x.getMonth() === m && x.getDate() === d ? x : null;
}

// No year given: the next time that date comes round.
function upcoming(m, d, now, year) {
  if (year) return realDate(year, m, d);
  const today = plusDays(now, 0);
  for (let y = now.getFullYear(); y <= now.getFullYear() + 8; y += 1) {
    const x = realDate(y, m, d);          // 29 Feb: skip to a leap year
    if (x && x >= today) return x;
  }
  return null;
}

function plusMonths(now, n) {
  const last = new Date(now.getFullYear(), now.getMonth() + n + 1, 0).getDate();
  return new Date(now.getFullYear(), now.getMonth() + n, Math.min(now.getDate(), last));
}

const dayIndex = (word) => DAYS.findIndex((d) => d.startsWith(word.slice(0, 3)));
const monthFirst = () => typeof navigator !== 'undefined' && /^en-US/i.test(navigator.language || '');

/** A phrase like "next friday" → a Date in local time, or null. */
export function phraseToDate(phrase, now = new Date(), usOrder = monthFirst()) {
  const p = phrase.trim().toLowerCase().replace(/\s+/g, ' ');
  let m;
  if (p === 'today' || p === 'tonight') return plusDays(now, 0);
  if (p === 'tomorrow' || p === 'tmrw') return plusDays(now, 1);
  if (p === 'next week') return plusDays(now, 7);
  if (p === 'next month') return plusMonths(now, 1);
  if ((m = p.match(/^in (\w+) (day|week|month)s?$/))) {
    const n = NUMBERS[m[1]] || parseInt(m[1], 10);
    if (!n) return null;
    return m[2] === 'month' ? plusMonths(now, n) : plusDays(now, n * (m[2] === 'week' ? 7 : 1));
  }
  if ((m = p.match(new RegExp(`^(this |next )?(${DAY}|${DAY_SHORT})$`)))) {
    const want = dayIndex(m[2]);
    const ahead = (want - now.getDay() + 7) % 7;
    if (m[1] === 'this ') return plusDays(now, ahead);
    if (m[1] === 'next ') {               // that day in next week, weeks starting Monday
      const toMonday = ((8 - now.getDay()) % 7) || 7;
      return plusDays(now, toMonday + ((want + 6) % 7));
    }
    return plusDays(now, ahead || 7);     // "friday", said on a Friday
  }
  if ((m = p.match(/^(\d{4})-(\d{2})-(\d{2})$/))) return realDate(+m[1], +m[2] - 1, +m[3]);
  if ((m = p.match(/^(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?$/))) {
    const year = m[3] ? (m[3].length === 2 ? 2000 + +m[3] : +m[3]) : null;
    const [d, mo] = usOrder ? [+m[2], +m[1]] : [+m[1], +m[2]];
    return mo >= 1 && mo <= 12 ? upcoming(mo - 1, d, now, year) : null;
  }
  const month = (w) => MONTHS.findIndex((x) => x.startsWith(w.slice(0, 3)));
  if ((m = p.match(new RegExp(`^(\\d{1,2})(?:st|nd|rd|th)? (?:of )?(${MONTH})(?: (\\d{4}))?$`)))) {
    return upcoming(month(m[2]), +m[1], now, m[3] ? +m[3] : null);
  }
  if ((m = p.match(new RegExp(`^(${MONTH}) (\\d{1,2})(?:st|nd|rd|th)?(?: (\\d{4}))?$`)))) {
    return upcoming(month(m[1]), +m[2], now, m[3] ? +m[3] : null);
  }
  return null;
}

function repeatOf(phrase, now) {
  const word = phrase.toLowerCase().replace(/^every\s+/, '');
  if (word === 'day') return { recurring: 'daily' };
  if (word === 'week') return { recurring: 'weekly' };
  if (word === 'month') return { recurring: 'monthly' };
  return { recurring: 'weekly', due: iso(phraseToDate(`this ${word}`, now)) };
}

// The time stays in the title: "ring Sam tomorrow morning" → "ring Sam in the morning".
function timeWords(t = '') {
  const part = t.trim().toLowerCase();
  if (part === 'night') return ' at night';
  if (/^\d/.test(part)) return ` at ${t.trim()}`;           // "tomorrow 9am"
  return /^(?:morning|afternoon|evening)$/.test(part) ? ` in the ${part}` : t;
}

function fromWords(text, now) {
  const none = { description: text, due: null, recurring: '' };
  const use = (rest, phrase, time = '') => {
    const words = rest.trim().replace(/[\s,–—-]+$/, '');
    if (!words || BELONGS.test(words)) return null;
    const description = `${words}${time}`;
    if (/^every\s/i.test(phrase)) return { ...none, ...repeatOf(phrase, now), description };
    const d = phraseToDate(phrase, now);
    return d ? { description, due: iso(d), recurring: '' } : null;
  };
  let m;
  if ((m = text.match(AT_END))) { const r = use(m[1], m[2], timeWords(m[3])); if (r) return r; }
  if ((m = text.match(SHORT_AT_END))) { const r = use(m[1], `this ${m[2]}`); if (r) return r; }
  if ((m = text.match(AT_START))) {
    // "Today is hard" is a sentence, not a task for today.
    if (!/^(?:is|was|will|i['’]m|i am|feels?|has|and|or|to|night|morning|evening)\b/i.test(m[2])) {
      const r = use(m[2], m[1].replace(/^on /i, ''));
      if (r) return r;
    }
  }
  return none;
}

// The optional symbols: @category !priority ~repeat ^date, in any order.
const TOKEN = /(?:\s+@([^@!~^]+?)(?=\s*(?:[@!~^]|$))|\s*!\s*(urgent|today|tomorrow|later)\b|\s*~\s*(daily|weekly|monthly)\b|\s*\^\s*([^@!~^]+?)(?=\s*(?:[@!~^]|$)))/gi;

/** One task as typed → its fields. `plain` keeps date words in the title. */
export function parseTask(raw, { now = new Date(), plain = false } = {}) {
  const text = (raw || '').trim();
  const out = { description: text, category: '', priority: '', recurring: '', due: null };
  const title = text.replace(TOKEN, (_, cat, prio, rep, due) => {
    if (cat) out.category = cat.trim();
    if (prio) out.priority = prio.toLowerCase();
    if (rep) out.recurring = rep.toLowerCase();
    if (due) out.due = due.trim();
    return ' ';
  }).replace(/\s+/g, ' ').trim();
  if (!title) return { ...out, description: text, category: '', priority: '', recurring: '', due: null };
  out.description = title;
  if (out.due) {
    const d = phraseToDate(out.due, now);
    if (d) out.due = iso(d);             // anything else is left for the server to read
  } else if (!plain) {
    const found = fromWords(title, now);
    if (found.due || (found.recurring && !out.recurring)) {
      out.description = found.description;
      out.due = found.due;
      out.recurring = out.recurring || found.recurring;
    }
  }
  return out;
}

/** What the box holds, split at commas as the server does. */
export function parseTasks(input, opts) {
  return (input || '').split(',').map((t) => t.trim()).filter(Boolean).map((t) => parseTask(t, opts));
}

/** The same tasks in the form the server reads. */
export function toServerInput(input, opts) {
  return parseTasks(input, opts).map((t) => [
    t.description,
    t.category && `@${t.category}`,
    t.priority && `!${t.priority}`,
    t.recurring && `~${t.recurring}`,
    t.due && `^${t.due}`,
  ].filter(Boolean).join(' ')).join(', ');
}

/** "Sat 26 Dec" (with the year when it isn't this one). */
export function shortDate(isoDate, now = new Date()) {
  const [y, m, d] = (isoDate || '').split('-').map(Number);
  if (!y || !m || !d) return isoDate || '';
  const opts = { weekday: 'short', day: 'numeric', month: 'short' };
  if (y !== now.getFullYear()) opts.year = 'numeric';
  return new Date(y, m - 1, d).toLocaleDateString(undefined, opts);
}
