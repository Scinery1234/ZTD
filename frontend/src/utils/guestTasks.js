// A guest's tasks live in this tab until it closes. Signing up or in from the
// same tab moves them into the account.
export const GUEST_TASKS_KEY = 'mh_guest_tasks';
export const GUEST_DONE_KEY = 'mh_guest_done';

export function loadGuest(key) {
  try {
    const list = JSON.parse(sessionStorage.getItem(key) || '[]');
    return Array.isArray(list) ? list : [];
  } catch { return []; }
}

export function saveGuest(key, data) {
  sessionStorage.setItem(key, JSON.stringify(data));
}

async function moveAll({ add, keepAsThread }) {
  const moved = { tasks: 0, threads: 0 };
  let full = false;
  for (let left = loadGuest(GUEST_TASKS_KEY); left.length; left = left.slice(1)) {
    const t = left[0];
    const description = (t.description || '').trim();
    if (description) {
      if (!full) {
        try {
          // One field each, so a comma in the title can't split it in two.
          await add({
            description, category: t.category || '', priority: t.priority || '',
            recurring: t.recurring || '', due: t.due || null,
          });
          moved.tasks += 1;
        } catch (err) {
          if (!err.data?.upgrade_required) return moved;   // still in the tab: tried again next time
          full = true;
        }
      }
      if (full) {
        if (!keepAsThread(description)) return moved;
        moved.threads += 1;
      }
    }
    saveGuest(GUEST_TASKS_KEY, left.slice(1));             // off the tab only once it's kept
  }
  return moved;
}

let moving = null;

/**
 * Move this tab's guest tasks into the account that has just signed in. Any
 * that don't fit the free plan are kept as Loose Threads. Resolves to how many
 * went where. Two calls at once share one move, so nothing is added twice.
 */
export function moveGuestTasks(opts) {
  if (!moving) moving = moveAll(opts).finally(() => { moving = null; });
  return moving;
}
