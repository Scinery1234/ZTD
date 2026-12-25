import { useCallback, useEffect, useRef, useState } from 'react';

export const UNDO_MS = 7000;

/**
 * One tap on ✕ removes a task, so give people a moment to take it back.
 * The task leaves the screen straight away, and `send` deletes it for real
 * once the moment has passed, the next one is deleted, or the page closes.
 * If that never happens (no connection, a closed tab), the task is kept.
 *
 *   hidden   ids to leave off the screen
 *   pending  the task the Undo message is about, or null
 */
export function useUndoDelete(send) {
  const [hidden, setHidden] = useState([]);
  const [pending, setPending] = useState(null);
  const waiting = useRef(null);          // { task, timer }
  const sendRef = useRef(send);
  useEffect(() => { sendRef.current = send; });

  const show = (id) => setHidden((ids) => ids.filter((x) => x !== id));

  const flush = useCallback(async (options) => {
    const now = waiting.current;
    if (!now) return;
    waiting.current = null;
    clearTimeout(now.timer);
    setPending((p) => (p === now.task ? null : p));
    try { await sendRef.current(now.task, options); } finally { show(now.task.id); }
  }, []);

  const remove = useCallback((task) => {
    if (!task) return;
    flush();
    waiting.current = { task, timer: setTimeout(() => flush(), UNDO_MS) };
    setHidden((ids) => [...ids, task.id]);
    setPending(task);
  }, [flush]);

  const undo = useCallback(() => {
    const now = waiting.current;
    if (!now) return;
    waiting.current = null;
    clearTimeout(now.timer);
    show(now.task.id);
    setPending(null);
  }, []);

  useEffect(() => {
    const leaving = () => { flush({ keepalive: true }); };
    window.addEventListener('pagehide', leaving);
    return () => { window.removeEventListener('pagehide', leaving); leaving(); };
  }, [flush]);

  return { hidden, pending, remove, undo, flush };
}
