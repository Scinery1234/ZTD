// Finding free time on a day's grid, for the timebox's Auto and ⚡ buttons.
// Times are minutes from the start of that day; the grid runs on past midnight
// (1440) into the next morning. Busy time is a list of {start, end}.

/** The first start at or after `from` where `duration` minutes are free. */
export function firstFree(from, duration, busy) {
  let start = from;
  let moved = true;
  while (moved) {
    moved = false;
    for (const b of busy) {
      if (start < b.end && start + duration > b.start) { start = b.end; moved = true; }
    }
  }
  return start;
}

/** The next whole step at or after a time, so nothing is planned in the past. */
export function roundUp(mins, step) {
  return Math.ceil(mins / step) * step;
}

/**
 * Is this task already planned for today or later? Auto leaves those alone:
 * filling tomorrow must not empty today. A slot on a day that has gone was
 * missed, so the task is free to be planned again.
 */
export function isPlanned(task, today) {
  const day = task.scheduled_date || task.due;
  return Boolean(task.scheduled_time && day && day >= today);
}

/**
 * Give each task, in order, the earliest free time between `from` and `until`,
 * so a short task can use a gap a longer one didn't fit.
 * Returns { placed: [{ task, start }], noRoom: [task] }.
 */
export function planDay({ tasks, busy, from, until }) {
  const taken = [...busy];
  const placed = [];
  const noRoom = [];
  tasks.forEach((task) => {
    const duration = task.duration || 30;
    const start = firstFree(from, duration, taken);
    if (start + duration > until) { noRoom.push(task); return; }
    taken.push({ start, end: start + duration });
    placed.push({ task, start });
  });
  return { placed, noRoom };
}
