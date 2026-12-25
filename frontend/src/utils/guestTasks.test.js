import { GUEST_TASKS_KEY, loadGuest, moveGuestTasks, saveGuest } from './guestTasks';

const task = (description, more = {}) => ({ id: 1, description, category: '', priority: '', recurring: '', due: null, position: 0, ...more });
const full = () => Promise.reject(Object.assign(new Error('Task limit reached.'), { data: { upgrade_required: true } }));

beforeEach(() => sessionStorage.clear());

test('tasks move into the account with their details, and leave the tab', async () => {
  saveGuest(GUEST_TASKS_KEY, [task('Call Mum, Dad and Sam', { due: '2026-12-26' }), task('Plan the week', { recurring: 'weekly' })]);
  const add = jest.fn(() => Promise.resolve({}));
  expect(await moveGuestTasks({ add, keepAsThread: jest.fn() })).toEqual({ tasks: 2, threads: 0 });
  expect(add.mock.calls.map(([t]) => t)).toEqual([
    { description: 'Call Mum, Dad and Sam', category: '', priority: '', recurring: '', due: '2026-12-26' },
    { description: 'Plan the week', category: '', priority: '', recurring: 'weekly', due: null },
  ]);
  expect(loadGuest(GUEST_TASKS_KEY)).toEqual([]);
});

test('what doesn’t fit the free plan is kept as a Loose Thread', async () => {
  saveGuest(GUEST_TASKS_KEY, [task('a'), task('b'), task('c')]);
  const add = jest.fn().mockResolvedValueOnce({}).mockImplementation(full);
  const keepAsThread = jest.fn(() => true);
  expect(await moveGuestTasks({ add, keepAsThread })).toEqual({ tasks: 1, threads: 2 });
  expect(keepAsThread.mock.calls).toEqual([['b'], ['c']]);
  expect(add).toHaveBeenCalledTimes(2);
  expect(loadGuest(GUEST_TASKS_KEY)).toEqual([]);
});

test('a lost connection keeps the rest in the tab for next time', async () => {
  saveGuest(GUEST_TASKS_KEY, [task('a'), task('b')]);
  const add = jest.fn().mockResolvedValueOnce({}).mockRejectedValue(new Error('offline'));
  expect(await moveGuestTasks({ add, keepAsThread: jest.fn() })).toEqual({ tasks: 1, threads: 0 });
  expect(loadGuest(GUEST_TASKS_KEY).map((t) => t.description)).toEqual(['b']);
});

test('a browser that won’t keep the thread leaves the task where it was', async () => {
  saveGuest(GUEST_TASKS_KEY, [task('a')]);
  expect(await moveGuestTasks({ add: full, keepAsThread: () => false })).toEqual({ tasks: 0, threads: 0 });
  expect(loadGuest(GUEST_TASKS_KEY)).toHaveLength(1);
});

test('two loads at once add each task once', async () => {
  saveGuest(GUEST_TASKS_KEY, [task('a')]);
  const add = jest.fn(() => Promise.resolve({}));
  await Promise.all([moveGuestTasks({ add, keepAsThread: jest.fn() }), moveGuestTasks({ add, keepAsThread: jest.fn() })]);
  expect(add).toHaveBeenCalledTimes(1);
});

test('unreadable or missing guest tasks are ignored', async () => {
  sessionStorage.setItem(GUEST_TASKS_KEY, '{"not":"a list"}');
  const add = jest.fn();
  expect(await moveGuestTasks({ add, keepAsThread: jest.fn() })).toEqual({ tasks: 0, threads: 0 });
  expect(add).not.toHaveBeenCalled();
});
