import React from 'react';
import { createRoot } from 'react-dom/client';
import { act, Simulate } from 'react-dom/test-utils';
import TaskForm from './TaskForm';

global.IS_REACT_ACT_ENVIRONMENT = true;
let box, root, added;

beforeEach(() => {
  box = document.body.appendChild(document.createElement('div'));
  root = createRoot(box);
  added = [];
  act(() => root.render(<TaskForm onAdd={(t) => added.push(t)} categories={[]} />));
});
afterEach(() => { act(() => root.unmount()); box.remove(); });

const type = (value) => act(() => { const i = box.querySelector('.task-input'); i.value = value; Simulate.change(i); });
const press = (sel) => act(() => { Simulate.click(box.querySelector(sel)); });
const submit = () => act(() => { Simulate.submit(box.querySelector('form')); });

test('a line with commas says how many tasks it will make', () => {
  type('buy milk, call Mum tomorrow');
  expect(box.querySelector('.input-found').textContent).toMatch(/^2 tasks: buy milkcall Mum, due /);
  submit();
  expect(added[0].input).toBe('buy milk, call Mum tomorrow');
});

test('Keep as one task sends the whole sentence, unsplit', () => {
  type('Call Mum, Dad and Sam about lunch');
  press('.input-found__toggle');
  submit();
  expect(added).toEqual([expect.objectContaining({ description: 'Call Mum, Dad and Sam about lunch', due: null })]);
  expect(added[0].input).toBeUndefined();
});

test('Keep as one task still reads the date at the end', () => {
  type('Call Mum, Dad and Sam tomorrow');
  press('.input-found__toggle');
  expect(box.querySelector('.input-found').textContent).toMatch(/^Adding this as one task, due /);
  submit();
  expect(added).toEqual([expect.objectContaining({ description: 'Call Mum, Dad and Sam', due: expect.stringMatching(/^\d{4}-\d\d-\d\d$/) })]);
});

test('Keep as text leaves one task’s date in its words', () => {
  type('watch the film tomorrow');
  expect(box.querySelector('.input-found').textContent).toMatch(/^Due /);
  press('.input-found__toggle');
  submit();
  expect(added).toEqual([expect.objectContaining({ description: 'watch the film tomorrow', due: null })]);
});

test('one plain task shows no notice', () => {
  type('buy milk');
  expect(box.querySelector('.input-found')).toBeNull();
});
