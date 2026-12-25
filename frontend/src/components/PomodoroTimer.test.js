import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import PomodoroTimer from './PomodoroTimer';

jest.mock('../context/AuthContext', () => ({ useAuth: () => ({ user: { tier: 'premium' }, subscription: { tier: 'premium' } }) }));

global.IS_REACT_ACT_ENVIRONMENT = true;
let host;
let root;
beforeEach(() => {
  jest.useFakeTimers();
  localStorage.clear();
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); jest.useRealTimers(); });

const clock = () => host.querySelector('.pomodoro-time').textContent;
const play = () => act(() => host.querySelector('.pomodoro-play-btn').click());

test('keeps to the clock when the browser slows the page down, and counts once', () => {
  const done = jest.fn();
  act(() => root.render(<PomodoroTimer pinnedTask={{ id: 7, description: 'Write' }} onClose={() => {}} onSessionComplete={done} />));
  play();
  // Ten minutes pass, but a hidden tab only gets one tick.
  act(() => { jest.setSystemTime(Date.now() + 10 * 60000); jest.advanceTimersByTime(1000); });
  expect(clock()).toBe('14:59');
  act(() => { jest.setSystemTime(Date.now() + 20 * 60000); jest.advanceTimersByTime(1000); });
  expect(clock()).toBe('00:00');
  expect(done).toHaveBeenCalledTimes(1);
  expect(done).toHaveBeenCalledWith(7);

  // Play again starts a new session; it doesn't finish the old one twice.
  play();
  act(() => { jest.advanceTimersByTime(1000); });
  expect(clock()).toBe('24:59');
  expect(done).toHaveBeenCalledTimes(1);
});
