import { useEffect, useRef } from 'react';
import { api } from '../api';

// Wait for changes to settle (a drag, an auto-schedule, an AI turn that moves
// several tasks) and send them in one go.
const SETTLE_MS = 1500;

/** What a calendar event shows for a task; null when it isn't on the timebox. */
function eventKey(t) {
  if (!t.scheduled_date || !t.scheduled_time) return null;
  return `${t.scheduled_date} ${t.scheduled_time}/${t.duration ?? 30}|${t.description}`;
}

const emptyBatch = () => ({ add: new Set(), change: new Set(), remove: new Set(), deleted: false });

/**
 * Automatic calendar sync. Watches the task list — whoever changed it: the
 * timebox, the task list, the AI coaches — and tells the server what changed:
 *   add     put on the timebox
 *   change  time, length or name changed while on it
 *   remove  taken off the timebox (it still has an event)
 *   deleted a task that had an event is gone (its event was recorded for
 *           cleanup on the server)
 * The server decides, per calendar, which of these sync on their own.
 * The first load is only remembered, never sent.
 */
export default function useCalendarAutoSync({ tasks, tasksLoaded, enabled, onTasksSynced }) {
  const seenRef = useRef(null);            // id -> { key, linked }
  const batchRef = useRef(emptyBatch());
  const timerRef = useRef(null);
  const onSyncedRef = useRef(onTasksSynced);
  useEffect(() => { onSyncedRef.current = onTasksSynced; }, [onTasksSynced]);

  useEffect(() => () => clearTimeout(timerRef.current), []);

  useEffect(() => {
    if (!tasksLoaded) return;
    const now = new Map(tasks.map(t => [t.id, {
      key: eventKey(t),
      linked: Boolean(t.gcal_event_id || t.ms_event_id),
    }]));
    const before = seenRef.current;
    seenRef.current = now;
    if (!before || !enabled) return;

    const batch = batchRef.current;
    let changed = false;
    for (const [id, cur] of now) {
      const prev = before.get(id);
      const was = prev ? prev.key : null;
      if (cur.key === was) continue;
      if (cur.key && !was) batch.add.add(id);
      else if (cur.key && was) batch.change.add(id);
      else if (cur.linked || prev?.linked) batch.remove.add(id);
      else continue;
      changed = true;
    }
    for (const [id, prev] of before) {
      if (!now.has(id) && prev.linked) { batch.deleted = true; changed = true; }
    }
    if (!changed) return;

    clearTimeout(timerRef.current);
    timerRef.current = setTimeout(async () => {
      const send = batchRef.current;
      batchRef.current = emptyBatch();
      try {
        const result = await api.calendarAuto({
          add: [...send.add],
          change: [...send.change],
          remove: [...send.remove],
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        });
        if (result.tasks?.length && onSyncedRef.current) onSyncedRef.current(result.tasks);
      } catch (err) {
        // The Sync button still catches anything missed here.
        console.error('Calendar auto-sync failed:', err);
      }
    }, SETTLE_MS);
  }, [tasks, tasksLoaded, enabled]);
}
