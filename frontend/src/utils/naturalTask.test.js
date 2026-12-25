import { parseTask, parseTasks, phraseToDate, toServerInput } from './naturalTask';

const now = new Date(2026, 11, 25, 22, 0);      // Friday 25 December 2026, 10pm
const read = (t, o) => { const r = parseTask(t, { now, ...o }); return [r.description, r.due, r.recurring]; };

test.each([
  ['call the dentist tomorrow', 'call the dentist', '2026-12-26'],
  ['Pay rent today', 'Pay rent', '2026-12-25'],
  ['email Sam by Monday', 'email Sam', '2026-12-28'],
  ['email Sam by fri', 'email Sam', '2026-12-25'],
  ['gym friday', 'gym', '2027-01-01'],
  ['gym next Friday', 'gym', '2027-01-01'],
  ['gym next Monday', 'gym', '2026-12-28'],
  ['renew passport in 3 weeks', 'renew passport', '2027-01-15'],
  ['book flights in two days', 'book flights', '2026-12-27'],
  ['tax return 3rd of March', 'tax return', '2027-03-03'],
  ['tax return on March 3 2028', 'tax return', '2028-03-03'],
  ['call mum tomorrow at 3pm', 'call mum at 3pm', '2026-12-26'],
  ['call mum at 3pm tomorrow', 'call mum at 3pm', '2026-12-26'],
  ['pay invoice 42 tomorrow', 'pay invoice 42', '2026-12-26'],
  ['tomorrow call mum', 'call mum', '2026-12-26'],
  ['ring Sam tomorrow morning', 'ring Sam in the morning', '2026-12-26'],
  ['movie Saturday night', 'movie at night', '2026-12-26'],
  ['email the landlord tomorrow 9am', 'email the landlord at 9am', '2026-12-26'],
  ['call bank Monday 10.30 am', 'call bank at 10.30 am', '2026-12-28'],
  ['book flights 14 Jan 8pm', 'book flights at 8pm', '2027-01-14'],
  ['standup tomorrow 17:30', 'standup at 17:30', '2026-12-26'],
])('%s', (typed, description, due) => {
  expect(read(typed).slice(0, 2)).toEqual([description, due]);
});

test.each([
  'plan for tomorrow', 'watch The Day After Tomorrow', 'Black Friday shopping list',
  'shortlist for Black Friday', 'notes from Monday', 'tomorrow', 'get some sun',
  'plan for tomorrow morning', 'read chapter 3', "write Monday's agenda", 'prepare slides for 3 March', 'march to the shops',
  'Today is hard', 'fix 32/13', 'book room 12 May',
])('left alone: %s', (typed) => {
  expect(read(typed)).toEqual([typed, null, '']);
});

test('repeats', () => {
  expect(read('take vitamins every day')).toEqual(['take vitamins', null, 'daily']);
  expect(read('bins out every Tuesday')).toEqual(['bins out', '2026-12-29', 'weekly']);
});

test('day/month order follows the browser', () => {
  expect(phraseToDate('3/4', now, false).getMonth()).toBe(3);
  expect(phraseToDate('3/4', now, true).getMonth()).toBe(2);
});

test('symbols still work, in any order, and win over words', () => {
  expect(parseTask('email Sam ^tomorrow @work !urgent', { now })).toEqual(
    { description: 'email Sam', category: 'work', priority: 'urgent', recurring: '', due: '2026-12-26' });
  expect(parseTask('email Sam tomorrow @work', { now }).due).toBe('2026-12-26');
  expect(parseTask('review tomorrow ^next week', { now })).toMatchObject({ description: 'review tomorrow', due: '2027-01-01' });
  expect(parseTask('mail bob@work.com', { now }).description).toBe('mail bob@work.com');
  expect(parseTask('Party! bring cake', { now }).description).toBe('Party! bring cake');
});

test('plain keeps the words', () => {
  expect(read('call the dentist tomorrow', { plain: true })).toEqual(['call the dentist tomorrow', null, '']);
});

test('commas make several tasks, sent in the form the server reads', () => {
  expect(parseTasks('buy milk, call mum tomorrow', { now })).toHaveLength(2);
  expect(toServerInput('buy milk, call mum tomorrow @home', { now })).toBe('buy milk, call mum @home ^2026-12-26');
});
