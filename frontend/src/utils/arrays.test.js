import { asSubtaskList, newSubtaskId } from './arrays';

const damaged = [
  { id: 'st-ai-1', text: 'Book venue', done: false },
  { id: 'st-ai-2', text: 'Invite list', done: false },
  { id: 'st-ai-1', text: 'Order cake', done: true },
];

test('rows that shared an id get one each, and are otherwise unchanged', () => {
  const out = asSubtaskList(damaged);
  // The same ids the server gives them (backend/subtasks.py).
  expect(out.map((s) => s.id)).toEqual(['st-ai-1', 'st-ai-2', 'st-ai-1-2']);
  expect(out.map((s) => [s.text, s.done])).toEqual(damaged.map((s) => [s.text, s.done]));
  expect(asSubtaskList(out)).toEqual(out);
});

test('blank and missing rows are dropped', () => {
  expect(asSubtaskList([null, { id: 'a', text: '  ' }, { text: 'kept' }])).toEqual(
    [{ id: 'st-row-2', text: 'kept', done: false }]);
  expect(asSubtaskList(null)).toEqual([]);
});

test('new ids differ', () => {
  expect(new Set(Array.from({ length: 500 }, newSubtaskId)).size).toBe(500);
});
