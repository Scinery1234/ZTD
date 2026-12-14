// Daily routines: morning planning, evening CBT wind-down, and "I'm stuck"
// on a task. Each opens the right coach with a first message already sent,
// and tells the server which routine it is so the coach follows its brief.

export const ROUTINES = {
  morning: {
    coach: 'guide',
    icon: '☀️',
    label: 'Plan my day',
    hint: 'Build a realistic plan for today',
    message: 'Good morning. Can you help me plan today? Look at what I have on and help me make a realistic plan.',
  },
  evening: {
    coach: 'cbt',
    icon: '🌙',
    label: 'Evening reflection',
    hint: 'A short CBT wind-down before bed',
    message: 'Can we do my evening reflection? I’d like to wind down from today.',
  },
};

export function startRoutine(kind, task) {
  let detail;
  if (kind === 'stuck') {
    const what = (task && task.description ? task.description : 'a task').slice(0, 300);
    detail = {
      coach: 'action',
      routine: 'stuck',
      send: true,
      draft: `I'm stuck on “${what}”. I keep putting it off.`,
    };
  } else {
    const r = ROUTINES[kind];
    if (!r) return;
    detail = { coach: r.coach, routine: kind, send: true, draft: r.message };
  }
  window.dispatchEvent(new CustomEvent('mh-open-ai-hub', { detail }));
}

// Which routine fits the time of day: "Plan my day" from 4am until 3pm,
// "Evening reflection" from 3pm through the night.
export function routineForNow(date = new Date()) {
  const h = date.getHours();
  return h >= 4 && h < 15 ? 'morning' : 'evening';
}

// When the current routine's window began: 4am today for the morning,
// 3pm (today, or yesterday if it's past midnight) for the evening.
export function routineWindowStart(date = new Date()) {
  const d = new Date(date);
  const h = d.getHours();
  if (h >= 4 && h < 15) { d.setHours(4, 0, 0, 0); return d; }
  if (h < 4) d.setDate(d.getDate() - 1);
  d.setHours(15, 0, 0, 0);
  return d;
}
