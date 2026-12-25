import { firstFree, isPlanned, planDay, roundUp } from './autoSchedule';

const h = (hours, mins = 0) => hours * 60 + mins;
const starts = ({ placed }) => placed.map((p) => [p.task.id, p.start]);

test('starts now or later, never earlier', () => {
  expect(roundUp(h(10, 7), 15)).toBe(h(10, 15));
  expect(roundUp(h(10, 15), 15)).toBe(h(10, 15));
});

test('finds time around everything already on the day', () => {
  const busy = [{ start: h(10, 30), end: h(11, 30) }, { start: h(9), end: h(10, 15) }];
  expect(firstFree(h(9), 15, busy)).toBe(h(10, 15));
  expect(firstFree(h(9), 30, busy)).toBe(h(11, 30));
});

test('keeps pool order, but a short task may use a gap a long one could not', () => {
  const plan = planDay({
    tasks: [{ id: 'long', duration: 60 }, { id: 'short', duration: 15 }, { id: 'usual' }],
    busy: [{ start: h(9, 30), end: h(10) }],
    from: h(9),
    until: h(12),
  });
  expect(starts(plan)).toEqual([['long', h(10)], ['short', h(9)], ['usual', h(11)]]);
});

test('says which tasks did not fit, and still places the ones that do', () => {
  const plan = planDay({
    tasks: [{ id: 'big', duration: 180 }, { id: 'small', duration: 30 }], busy: [], from: h(9), until: h(10),
  });
  expect(starts(plan)).toEqual([['small', h(9)]]);
  expect(plan.noRoom.map((t) => t.id)).toEqual(['big']);
});

test('leaves tasks planned for today or later alone, and re-plans missed ones', () => {
  const today = '2026-12-28';
  const at = (scheduled_date, extra) => ({ scheduled_time: '09:00', scheduled_date, ...extra });
  expect(isPlanned(at('2026-12-29'), today)).toBe(true);
  expect(isPlanned(at('2026-12-28'), today)).toBe(true);
  expect(isPlanned(at('2026-12-27'), today)).toBe(false);
  expect(isPlanned(at(null, { due: '2026-12-29' }), today)).toBe(true);
  expect(isPlanned({ due: '2026-12-29' }, today)).toBe(false);
});
