/**
 * Ensure a value is an array (API / legacy data may return objects or null).
 */
export function asArray(x) {
  if (x == null) return [];
  if (Array.isArray(x)) return x;
  if (typeof x === 'object') {
    if (x.length != null && typeof x.length === 'number' && !Array.isArray(x)) {
      return Array.from(x);
    }
    return Object.values(x);
  }
  return [];
}

/** An id for a new subtask that no other row, tab or device will produce. */
export function newSubtaskId() {
  const rand = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  return `st-${rand}`;
}

/**
 * A task's subtasks as [{id, text, done}] with every id different.
 *
 * Rows are found by id, so two sharing one id act as one: ticking either ticks
 * both, and removing one leaves React drawing the other twice. Repeats are
 * given an id from their place in the list, the same way the server does it
 * (backend/subtasks.py), so a list saved before that was fixed works too.
 * Blank rows are dropped.
 */
export function asSubtaskList(x) {
  const seen = new Set();
  const out = [];
  asArray(x).forEach((s, i) => {
    if (s == null || typeof s !== 'object') return;
    const text = s.text != null ? String(s.text) : '';
    if (!text.trim()) return;
    const base = s.id != null && s.id !== '' ? String(s.id) : `st-row-${i}`;
    let id = base;
    for (let n = 2; seen.has(id); n += 1) id = `${base}-${n}`;
    seen.add(id);
    out.push({ id, text, done: Boolean(s.done) });
  });
  return out;
}
