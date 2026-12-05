// Shared client for the MadeHappen API (backend/app.py).
// Extension pages and the service worker both import this. Requests go
// straight from the extension origin: with host_permissions granted, Chrome
// exempts them from CORS, so the backend needs no change.

export const DEFAULT_API_BASE = 'https://madehappen.app/api';
const TIMEOUT_MS = 30000;
const AI_TIMEOUT_MS = 180000;

export async function getSettings() {
  const s = await chrome.storage.local.get(['apiBase', 'token', 'user']);
  return { apiBase: s.apiBase || DEFAULT_API_BASE, token: s.token || null, user: s.user || null };
}

export async function setSession(token, user) {
  await chrome.storage.local.set({ token, user });
}

export async function clearSession() {
  await chrome.storage.local.remove(['token', 'user']);
}

export class AuthError extends Error {}

async function request(path, { method = 'GET', body, auth = true, timeoutMs = TIMEOUT_MS } = {}) {
  const { apiBase, token } = await getSettings();
  const headers = { 'Content-Type': 'application/json' };
  if (auth) {
    if (!token) throw new AuthError('Not signed in');
    headers.Authorization = `Bearer ${token}`;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let res;
  try {
    res = await fetch(`${apiBase}${path}`, {
      method, headers, signal: controller.signal,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    throw new Error(e.name === 'AbortError'
      ? 'MadeHappen did not answer in time.'
      : 'Could not reach MadeHappen. Check your connection or the server address in Settings.');
  } finally {
    clearTimeout(timer);
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 || res.status === 422) {
    if (auth) await clearSession();
    throw new AuthError((data && (data.error || data.msg)) || 'Please sign in again.');
  }
  if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

const tz = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

export const api = {
  async login(email, password) {
    const d = await request('/auth/login', { method: 'POST', body: { email, password }, auth: false });
    await setSession(d.token || d.access_token, d.user);
    return d.user;
  },
  me: () => request('/auth/me'),
  hats: () => request('/hats'),
  tasks: () => request('/tasks'),
  // `input` uses the app's quick-add syntax: "Call Sam @work !today ~weekly, Buy milk"
  quickAdd: (input, hat_id) => request('/tasks', { method: 'POST', body: { input, hat_id } }),
  // Structured add: no comma splitting or @/! parsing — safe for arbitrary page text.
  addTask: (task) => request('/tasks', { method: 'POST', body: task }),
  done: (id) => request(`/tasks/${id}/done`, { method: 'POST' }),
  pomodoro: (id) => request(`/tasks/${id}/pomodoro`, { method: 'POST' }),
  goals: () => request('/goals'),
  // Smart focus: only the hostname and page title are sent, never the full URL.
  focusRelevance: ({ task_id, task, site, title }) =>
    request('/focus/relevance', { method: 'POST', body: { task_id, task, site, title } }),
  coach: (coach_id, message, history) => request('/coach', {
    method: 'POST', timeoutMs: AI_TIMEOUT_MS,
    body: { coach_id, message, history, timezone: tz() },
  }),
  // Shared coach memory: the same notes the web app's 🧠 Memory panel shows.
  memoryList: () => request('/coach/memory'),
  memoryAdd: (content) => request('/coach/memory', { method: 'POST', body: { content } }),
  memoryUpdate: (id, content) => request(`/coach/memory/${id}`, { method: 'PUT', body: { content } }),
  memoryDelete: (id) => request(`/coach/memory/${id}`, { method: 'DELETE' }),
  memoryClear: () => request('/coach/memory', { method: 'DELETE' }),
  coachThread: (coach_id) => request(`/chat/thread/${encodeURIComponent(coach_id)}`),
};

// Same coaches as backend/coaching.py COACHES.
export const COACHES = [
  { id: 'guide', icon: '✨', name: 'MadeHappen Coach' },
  { id: 'action', icon: '⚡', name: 'Action Coach' },
  { id: 'exec', icon: '🧭', name: 'Executive Function Coach' },
  { id: 'cbt', icon: '🌿', name: 'CBT Coach' },
  { id: 'charge', icon: '🌊', name: 'Reducing the Charge' },
  { id: 'clarity', icon: '🧿', name: 'Clarity Compass' },
  { id: 'recovery', icon: '🌱', name: 'Recovery Coach' },
];

export const MEMORY_MAX_CHARS = 500;  // backend memory_notes.NOTE_MAX_CHARS
export const MEMORY_MAX_NOTES = 40;   // backend memory_notes.MAX_MEMORY_NOTES

export function memorySource(coachId) {
  if (coachId === 'user') return '🙋 You';
  if (!coachId || coachId === 'assistant') return '✨ Task Assistant';
  const c = COACHES.find((x) => x.id === coachId);
  return c ? `${c.icon} ${c.name}` : `🧠 ${coachId}`;
}

// Client-side safety net, mirrors the original makeHappen crisis gate.
const CRISIS_KW = ['suicide', 'suicidal', 'kill myself', 'end my life', 'want to die', "don't want to live",
  'dont want to live', 'self-harm', 'self harm', 'hurt myself', 'cut myself', 'overdose', 'harm myself',
  'not worth living', 'better off dead'];
export const detectCrisis = (t) => CRISIS_KW.some((k) => t.toLowerCase().includes(k));
export const CRISIS_RESOURCES = [
  { name: 'Lifeline', num: '13 11 14', desc: '24/7 crisis support' },
  { name: 'Beyond Blue', num: '1300 22 4636', desc: 'Mental health support' },
  { name: '13YARN', num: '13 92 76', desc: 'Aboriginal & Torres Strait Islander' },
  { name: 'Emergency', num: '000', desc: 'Immediate danger' },
];
