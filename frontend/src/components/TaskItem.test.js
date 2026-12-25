// Subtasks on a task card: ticking affects one row, which then moves to the
// archive; the list folds away and stays folded.
import React, { useState } from 'react';
import { act } from 'react-dom/test-utils';
import { createRoot } from 'react-dom/client';
import TaskItem from './TaskItem';

jest.mock('../context/AuthContext', () => ({ useAuth: () => ({ user: { tier: 'free' } }) }));

let root;
let host;
let saved;

function Card({ initial }) {
  const [task, setTask] = useState(initial);
  saved = task;
  return (
    <TaskItem
      id={task.id} taskId={task.id} task={task} hats={[]} isEditing={false} viewMode="active"
      onEdit={() => {}} onCancelEdit={() => {}} onDelete={() => {}} onMarkDone={() => {}}
      onUpdate={async (changes) => setTask((t) => ({ ...t, ...changes }))}
    />
  );
}

beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers();
  localStorage.clear();
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); jest.useRealTimers(); });

const show = (subtasks) => act(() => {
  root.render(<Card initial={{ id: 7, description: 'Plan party', subtasks }} />);
});
const rows = () => [...host.querySelectorAll('.subtask-item .subtask-text')].map((e) => e.textContent);
const click = (el) => act(() => { el.click(); });
const tick = async (text) => {
  const row = [...host.querySelectorAll('.subtask-item')].find((e) => e.textContent.includes(text));
  await act(async () => { row.querySelector('input').click(); });
};

test('ticking one of two rows that shared an id ticks only that one, then archives it', async () => {
  show([{ id: 'x', text: 'Venue', done: false }, { id: 'x', text: 'Cake', done: false }]);
  await tick('Venue');
  expect(saved.subtasks.map((s) => s.done)).toEqual([true, false]);
  act(() => { jest.advanceTimersByTime(1000); });
  expect(rows()).toEqual(['Cake']);
  click(host.querySelector('.subtask-archive-toggle'));
  expect(rows()).toEqual(['Cake', 'Venue']);
  await tick('Venue');                                 // untick: back on the list
  expect(saved.subtasks.map((s) => s.done)).toEqual([false, false]);
  expect(rows()).toEqual(['Venue', 'Cake']);
});

test('subtasks collapse, stay collapsed next time, and expand', () => {
  const list = [{ id: 'a', text: 'Venue', done: false }];
  show(list);
  click(host.querySelector('.subtask-progress-pill'));
  expect(rows()).toEqual([]);
  act(() => root.unmount());
  root = createRoot(host);
  show(list);
  expect(rows()).toEqual([]);
  click(host.querySelector('.subtask-progress-pill'));
  expect(rows()).toEqual(['Venue']);
});
