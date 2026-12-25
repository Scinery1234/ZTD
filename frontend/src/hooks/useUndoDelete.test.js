// Deleting a task can be taken back for a few seconds; nothing is deleted twice or forgotten.
import React from 'react';
import { act } from 'react-dom/test-utils';
import { createRoot } from 'react-dom/client';
import { useUndoDelete, UNDO_MS } from './useUndoDelete';

const milk = { id: 1, description: 'buy milk' };
const bank = { id: 2, description: 'call bank' };
let root; let api; let sent;

function Probe({ send }) { api = useUndoDelete(send); return null; }

beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers();
  sent = [];
  root = createRoot(document.createElement('div'));
  act(() => root.render(<Probe send={async (task, options) => { sent.push([task.id, options]); }} />));
});
afterEach(() => { act(() => root.unmount()); jest.useRealTimers(); });

test('undo brings the task back and nothing is deleted', async () => {
  act(() => api.remove(milk));
  expect(api.hidden).toEqual([1]);
  expect(api.pending).toBe(milk);
  act(() => api.undo());
  await act(async () => { jest.advanceTimersByTime(UNDO_MS * 2); });
  expect([api.hidden, api.pending, sent]).toEqual([[], null, []]);
});

test('left alone, it is deleted once', async () => {
  act(() => api.remove(milk));
  await act(async () => { jest.advanceTimersByTime(UNDO_MS); });
  act(() => api.undo());                    // too late: no effect
  await act(async () => { jest.advanceTimersByTime(UNDO_MS); });
  expect(sent).toEqual([[1, undefined]]);
  expect([api.hidden, api.pending]).toEqual([[], null]);
});

test('deleting another sends the first, and Undo is for the latest', async () => {
  await act(async () => { api.remove(milk); api.remove(bank); });
  expect(sent.map(([id]) => id)).toEqual([1]);
  expect(api.pending).toBe(bank);
  act(() => api.undo());
  expect(api.hidden).toEqual([]);
});

test('closing the page sends it', async () => {
  act(() => api.remove(milk));
  await act(async () => { window.dispatchEvent(new Event('pagehide')); });
  expect(sent).toEqual([[1, { keepalive: true }]]);
});
