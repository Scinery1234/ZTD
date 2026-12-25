import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { AuthProvider, useAuth } from './AuthContext';
import { api } from '../api';

jest.mock('../api', () => ({ api: { me: jest.fn(), getSubscription: jest.fn() } }));

function Who() {
  const { user, loading, unreachable, logout } = useAuth();
  if (loading) return <p>loading</p>;
  return <><p>{user ? user.name : unreachable ? 'unreachable' : 'signed out'}</p><button onClick={logout}>out</button></>;
}

global.IS_REACT_ACT_ENVIRONMENT = true;
let host;
let root;
const show = () => act(async () => { root.render(<AuthProvider><Who /></AuthProvider>); });
const says = () => host.querySelector('p').textContent;

afterEach(() => { act(() => root.unmount()); host.remove(); });
beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
  localStorage.clear();
  localStorage.setItem('mh_token', 't');
  api.getSubscription.mockResolvedValue({ tier: 'free' });
});

test('stays signed in when the server cannot be reached', async () => {
  api.me.mockRejectedValue(Object.assign(new Error('not answering'), { status: 502 }));
  await show();
  expect(says()).toBe('unreachable');
  expect(localStorage.getItem('mh_token')).toBe('t');
});

test('opens as the last person when the server cannot be reached', async () => {
  localStorage.setItem('mh_user', JSON.stringify({ id: 1, name: 'Sam' }));
  api.me.mockRejectedValue(new Error('offline'));
  await show();
  expect(says()).toBe('Sam');
});

test('signs out when the server says the sign-in is no good', async () => {
  localStorage.setItem('mh_user', JSON.stringify({ id: 1, name: 'Sam' }));
  api.me.mockRejectedValue(Object.assign(new Error('expired'), { status: 401 }));
  await show();
  expect(says()).toBe('signed out');
  expect(localStorage.getItem('mh_token')).toBeNull();
});

test("signing out leaves none of that person's tasks behind", async () => {
  api.me.mockResolvedValue({ id: 1, name: 'Sam' });
  localStorage.setItem('mh_tasks_cache', '[{"id":1}]');
  await show();
  expect(says()).toBe('Sam');
  act(() => host.querySelector('button').click());
  expect(says()).toBe('signed out');
  expect(['mh_token', 'mh_user', 'mh_tasks_cache'].map((k) => localStorage.getItem(k))).toEqual([null, null, null]);
});
