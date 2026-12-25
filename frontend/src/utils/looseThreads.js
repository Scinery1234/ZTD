// Loose Threads live in this browser. Notes are stored as HTML, so plain text
// is escaped on the way in.
export const LT_KEY = 'mh_loose_threads';
export const LT_CHANGED = 'mh-threads-changed';

const escapeHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/** Keep a thought as a new note. Returns false if the browser won't store it. */
export function addLooseThread(text) {
  const body = (text || '').trim();
  if (!body) return false;
  try {
    const notes = JSON.parse(localStorage.getItem(LT_KEY) || '[]');
    const now = Date.now();
    notes.unshift({
      id: now.toString(36) + Math.random().toString(36).slice(2),
      content: escapeHtml(body), createdAt: now, updatedAt: now, fontSize: 14,
    });
    localStorage.setItem(LT_KEY, JSON.stringify(notes));
  } catch { return false; }
  window.dispatchEvent(new Event(LT_CHANGED));
  return true;
}
