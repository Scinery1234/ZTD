// Which tasks have their subtasks folded away, remembered on this device.
const KEY = 'mh_subtasks_collapsed';
const MAX = 500;      // oldest are forgotten first, so finished tasks don't pile up

function read() {
  try {
    const ids = JSON.parse(localStorage.getItem(KEY) || '[]');
    return Array.isArray(ids) ? ids : [];
  } catch {
    return [];
  }
}

export function isCollapsed(taskId) {
  return read().includes(taskId);
}

export function saveCollapsed(taskId, collapsed) {
  const ids = read().filter((id) => id !== taskId);
  if (collapsed) ids.push(taskId);
  try { localStorage.setItem(KEY, JSON.stringify(ids.slice(-MAX))); } catch { /* private mode */ }
}
