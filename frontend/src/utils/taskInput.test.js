import { parseDue, parseTaskInput } from './taskInput';
import { isPastDue, localDay } from './dates';

const FRIDAY = new Date(2026, 11, 25, 20, 30);    // Fri 25 Dec 2026, evening

test.each([
  ['today', '2026-12-25'], ['tonight', '2026-12-25'], ['tomorrow', '2026-12-26'],
  ['friday', '2026-12-25'], ['monday', '2026-12-28'], ['next Friday', '2027-01-01'], ['next monday', '2026-12-28'],
  ['next week', '2027-01-01'], ['in 3 days', '2026-12-28'], ['in a week', '2027-01-01'],
  ['15 Jan', '2027-01-15'], ['Jan 3rd', '2027-01-03'], ['January 5, 2028', '2028-01-05'], ['31 Dec', '2026-12-31'],
  ['2027-02-03', '2027-02-03'], ['end of the month', '2026-12-31'],
  ['whenever', null], ['', null], ['2026-02-31', null], ['31 feb', null], ['monthly', null], ['sunny', null],
])('a typed due date: %s', (typed, day) => {
  expect(parseDue(typed, FRIDAY)).toBe(day);
});

test('the shortcuts work in any order', () => {
  const all = { description: 'Buy milk', category: 'home', priority: 'urgent', recurring: 'weekly', due: '2026-12-26' };
  expect(parseTaskInput('Buy milk @home !urgent ~weekly ^tomorrow', FRIDAY)).toEqual(all);
  expect(parseTaskInput('Buy milk ^tomorrow !Urgent ~Weekly @home', FRIDAY)).toEqual(all);
});

test('what is not a shortcut stays in the task', () => {
  expect(parseTaskInput('Email bob@example.com!', FRIDAY).description).toBe('Email bob@example.com!');
  expect(parseTaskInput('Paint shed ^whenever', FRIDAY)).toMatchObject({ description: 'Paint shed ^whenever', due: null });
  expect(parseTaskInput('@home', FRIDAY).description).toBe('@home');
});

test('due today is not overdue, in any time zone', () => {
  expect(isPastDue('2026-12-25', FRIDAY)).toBe(false);
  expect(isPastDue('2026-12-24', FRIDAY)).toBe(true);
  expect(isPastDue(null, FRIDAY)).toBe(false);
  expect(isPastDue('someday', FRIDAY)).toBe(false);
});

test('a server time is read as UTC', () => {
  const local = new Date(Date.UTC(2026, 11, 25, 21, 0));
  const expected = `${local.getFullYear()}-${String(local.getMonth() + 1).padStart(2, '0')}-${String(local.getDate()).padStart(2, '0')}`;
  expect(localDay('2026-12-25T21:00:00')).toBe(expected);
  expect(localDay('2026-12-25T21:00:00.000Z')).toBe(expected);
  expect(localDay('')).toBe('');
});
