function normalizeApiBase(raw) {
  const value = (raw || '/api').trim();
  if (value === '/api') return value;
  if (/^https?:\/\//i.test(value)) return value.replace(/\/$/, '');
  if (value.startsWith('//')) {
    const protocol = typeof window !== 'undefined' ? window.location.protocol : 'https:';
    return `${protocol}${value}`.replace(/\/$/, '');
  }
  // Common Railway misconfig: "my-api.up.railway.app/api" (missing protocol)
  if (/^[\w.-]+(?::\d+)?(\/.*)?$/.test(value) && !value.startsWith('/')) {
    const prefixed = value.startsWith('localhost') || value.startsWith('127.0.0.1')
      ? `http://${value}`
      : `https://${value}`;
    return prefixed.replace(/\/$/, '');
  }
  return value.replace(/\/$/, '');
}

const API_URL = normalizeApiBase(process.env.REACT_APP_API_URL || '/api');
const IS_RAILWAY_HOST =
  typeof window !== 'undefined' && /\.up\.railway\.app$/i.test(window.location.hostname);

function railwayApiHint() {
  if (!IS_RAILWAY_HOST) return '';
  return (
    ' Railway fix: set REACT_APP_API_URL to your backend service public domain with /api ' +
    '(example: https://your-backend.up.railway.app/api), then redeploy the frontend.'
  );
}

/** Avoid infinite loading if the API never responds (wrong URL, CORS hang, etc.) */
const FETCH_TIMEOUT_MS = 30000;

/** AI turns run a Claude tool loop server-side and can legitimately take
 *  minutes — give /chat and /coach far more room than ordinary requests. */
const AI_TIMEOUT_MS = 180000;

function getToken() {
  return localStorage.getItem('mh_token') || sessionStorage.getItem('mh_token');
}

function clearToken() {
  localStorage.removeItem('mh_token');
  sessionStorage.removeItem('mh_token');
}

function authHeaders() {
  const token = getToken();
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers['Authorization'] = `Bearer ${token}`;
  // "Today" for repeating tasks and typed dates is the person's, not the server's.
  const timezone = userTimezone();
  if (timezone) headers['X-Timezone'] = timezone;
  return headers;
}

async function apiFetch(path, options = {}) {
  const href = path.startsWith('/') ? path : `/${path}`;
  const url = `${API_URL}${href}`;

  let res;
  const { skipAuth, timeoutMs, ...restOptions } = options;
  const fetchTimeout = timeoutMs || FETCH_TIMEOUT_MS;
  const baseHeaders = skipAuth
    ? { 'Content-Type': 'application/json' }
    : authHeaders();
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), fetchTimeout);
  try {
    res = await fetch(url, {
      ...restOptions,
      signal: restOptions.signal || controller.signal,
      headers: { ...baseHeaders, ...(restOptions.headers || {}) },
    });
  } catch (e) {
    if (e && (e.name === 'AbortError' || e.message === 'The user aborted a request.')) {
      throw new Error(
        `The server did not answer in time (${Math.round(
          fetchTimeout / 1000
        )}s). Check that the API is reachable, CORS allows this site, and REACT_APP_API_URL is correct.`
      );
    }
    const isNetwork = e && (e.name === 'TypeError' || /failed to fetch|networkerror|load failed/i.test(String(e.message || '')));
    if (isNetwork && typeof navigator !== 'undefined' && navigator.onLine === false) {
      throw new Error('You seem to be offline. Check your connection and try again.');
    }
    if (isNetwork) {
      const hint =
        (typeof window !== 'undefined' &&
          process.env.REACT_APP_API_URL == null &&
          !/\/localhost(?::\d+)?$/.test(window.location.host))
          ? ` Set REACT_APP_API_URL in your hosting build to your public API base URL, including /api (then redeploy the frontend).${railwayApiHint()}`
          : ' Check that the API is running and CORS is allowed for this site.';
      throw new Error(
        `Cannot reach the server (${url}).${hint} (${e.message || 'network'})`
      );
    }
    throw e;
  } finally {
    window.clearTimeout(timeoutId);
  }
  const contentType = (res.headers.get('content-type') || '').toLowerCase();
  const raw = await res.text();
  let data = {};
  if (raw) {
    try {
      data = JSON.parse(raw);
    } catch {
      data = {};
    }
  }

  // The host's own "bad gateway" page, for example while an update goes out.
  if (res.status >= 500 && !data.error) {
    throw Object.assign(new Error('happen isn’t answering just now. Please try again in a minute.'),
      { status: res.status, data });
  }

  // If we got HTML here, request likely hit the frontend service (or SPA fallback) not the API.
  if (contentType.includes('text/html')) {
    const isAuthPath = href.startsWith('/auth/');
    const prefix = isAuthPath
      ? 'Authentication request reached non-API endpoint.'
      : 'API request reached non-API endpoint.';
    throw Object.assign(
      new Error(
        `${prefix} Expected JSON but received HTML from ${url}. ` +
        'This usually means REACT_APP_API_URL points to the frontend URL (or missing /api), ' +
        `or your host rewrote /api/* to index.html.${railwayApiHint()}`
      ),
      { status: res.status, data: { raw: raw.slice(0, 200) } }
    );
  }
  if (!res.ok) {
    if (res.status === 401 && data.token_expired) {
      // Token expired mid-session — signal AuthContext to log out
      clearToken();
      window.dispatchEvent(new Event('mh-session-expired'));
    }
    throw Object.assign(new Error(data.error || `HTTP ${res.status}`), { data, status: res.status });
  }
  return data;
}

// The browser's IANA timezone ("Australia/Sydney"). The AI needs it to know what
// time it is for this user: the server runs in UTC, which for an Australian is
// yesterday for the first eleven hours of every day. Sent with every AI message
// rather than stored, so it follows the user when they travel.
const userTimezone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
};

/** Where this person first came from (set by the website, 30 days), so the
 *  admin panel can show sign-ups by source. A label like "google", never more. */
export function firstSource() {
  try {
    const v = JSON.parse(localStorage.getItem('mh_src') || 'null');
    if (v && v.s && Date.now() - v.t < 30 * 864e5) return String(v.s).slice(0, 60);
  } catch { /* ignore */ }
  try {
    const ref = document.referrer ? new URL(document.referrer).hostname : '';
    const q = new URLSearchParams(window.location.search);
    return q.get('utm_source') || q.get('ref') || ref || 'direct';
  } catch { return 'direct'; }
}

/** Where "Continue with Google" starts (a full-page redirect to Google). */
export function googleStartUrl(next = '/app') {
  return `${API_URL}/auth/google/start?next=${encodeURIComponent(next)}&src=${encodeURIComponent(firstSource())}`;
}

export const api = {
  // Auth
  googleExchange: (code) => apiFetch('/auth/google/exchange', { method: 'POST', body: JSON.stringify({ code }), skipAuth: true }),
  register: (name, email, password) =>
    apiFetch('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ name, email, password, source: firstSource() }),
      skipAuth: true,
    }),
  siteEvent: (body) => apiFetch('/site/event', { method: 'POST', body: JSON.stringify(body), skipAuth: true }).catch(() => {}),
  login: (email, password) =>
    apiFetch('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
      skipAuth: true,
    }),
  forgotPassword: (email) =>
    apiFetch('/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email }),
      skipAuth: true,
    }),
  resetPassword: (token, password) =>
    apiFetch('/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({ token, password }),
      skipAuth: true,
    }),
  verifyEmail: (token) =>
    apiFetch(`/auth/verify-email?token=${encodeURIComponent(token)}`, { skipAuth: true }),
  resendVerification: () =>
    apiFetch('/auth/resend-verification', { method: 'POST' }),
  me: () => apiFetch('/auth/me'),
  updateMe: (fields) => apiFetch('/auth/me', { method: 'PATCH', body: JSON.stringify(fields) }),
  changePassword: (current_password, new_password) =>
    apiFetch('/auth/change-password', { method: 'POST', body: JSON.stringify({ current_password, new_password }) }),
  changeEmail: (email, password) =>
    apiFetch('/auth/change-email', { method: 'POST', body: JSON.stringify({ email, password }) }),
  billingPortal: () => apiFetch('/stripe/billing-portal', { method: 'POST' }),
  deleteAccount: (password) =>
    apiFetch('/auth/me', { method: 'DELETE', body: JSON.stringify({ password }) }),

  // Hats
  getHats: () => apiFetch('/hats'),
  createHat: (data) => apiFetch('/hats', { method: 'POST', body: JSON.stringify(data) }),
  updateHat: (id, data) => apiFetch(`/hats/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteHat: (id) => apiFetch(`/hats/${id}`, { method: 'DELETE' }),
  reorderHats: (hat_ids) => apiFetch('/hats/reorder', { method: 'POST', body: JSON.stringify({ hat_ids }) }),

  // Tasks (hat_id is optional query param)
  getTasks: (hat_id) => apiFetch(hat_id != null ? `/tasks?hat_id=${hat_id}` : '/tasks'),
  getTasksForDate: (dateStr, hat_id) => {
    const base = `/tasks?view_date=${dateStr}`;
    return apiFetch(hat_id != null ? `${base}&hat_id=${hat_id}` : base);
  },
  getDoneTasks: (hat_id) => apiFetch(hat_id != null ? `/tasks/done?hat_id=${hat_id}` : '/tasks/done'),
  addTask: (data) => apiFetch('/tasks', { method: 'POST', body: JSON.stringify(data) }),
  updateTask: (id, data) => apiFetch(`/tasks/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteTask: (id) => apiFetch(`/tasks/${id}`, { method: 'DELETE' }),
  markDone: (id) => apiFetch(`/tasks/${id}/done`, { method: 'POST' }),
  unmarkDone: (id) => apiFetch(`/tasks/done/${id}/restore`, { method: 'POST' }),
  reorder: (tasks) => apiFetch('/tasks/reorder', { method: 'POST', body: JSON.stringify({ tasks }) }),
  incrementPomodoro: (taskId) => apiFetch(`/tasks/${taskId}/pomodoro`, { method: 'POST' }),

  // Natural voice (ElevenLabs, premium)
  voiceStatus: () => apiFetch('/voice/status'),
  voiceTopupCheckout: () => apiFetch('/voice/topup/checkout', { method: 'POST' }),
  voiceTrialStart: () => apiFetch('/voice/trial', { method: 'POST' }),
  voiceAddonCheckout: (tier) => apiFetch('/voice/addon/checkout', { method: 'POST', body: JSON.stringify({ tier }) }),
  // Like voiceSpeak, but hands back the open response so audio can start
  // playing while the rest is still arriving: { response } or { fallback, ... }.
  voiceSpeakStream: async (text, voice, signal) => {
    const res = await fetch(`${API_URL}/voice/speak`, {
      method: 'POST', headers: authHeaders(), body: JSON.stringify({ text, ...(voice ? { voice } : {}) }), signal,
    });
    if (res.ok && (res.headers.get('content-type') || '').includes('audio')) return { response: res };
    let data = {};
    try { data = await res.json(); } catch { /* not JSON */ }
    return { fallback: true, status: res.status, ...data };
  },
  // Resolves to { blob } with the audio, or { fallback: true, ... } when the
  // app should use the device voice instead. Never throws for an HTTP refusal.
  voiceSpeak: async (text, voice, signal) => {
    const res = await fetch(`${API_URL}/voice/speak`, {
      method: 'POST', headers: authHeaders(), body: JSON.stringify({ text, ...(voice ? { voice } : {}) }), signal,
    });
    if (res.ok && (res.headers.get('content-type') || '').includes('audio')) {
      return { blob: await res.blob() };
    }
    let data = {};
    try { data = await res.json(); } catch { /* not JSON */ }
    return { fallback: true, status: res.status, ...data };
  },

  // Analytics (premium)
  getAnalytics: () => apiFetch('/analytics'),

  // Export (pro + premium) — triggers a file download
  exportData: async (format = 'json') => {
    const href = `/export?format=${format}`;
    const url = `${API_URL}${href}`;
    const res = await fetch(url, { headers: authHeaders() });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { const d = await res.json(); msg = d.error || msg; } catch {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = `happen-export.${format}`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(blobUrl);
  },

  // Stripe / Tiers
  getTiers: () => apiFetch('/stripe/tiers'),
  getSubscription: () => apiFetch('/stripe/subscription'),
  createCheckoutSession: (tier) =>
    apiFetch('/stripe/create-checkout-session', { method: 'POST', body: JSON.stringify({ tier }) }),

  // Calendar sync (premium)
  calendarAuth: (provider) =>
    apiFetch(`/calendar/auth/${provider}`, { method: 'POST' }),
  calendarConnections: () => apiFetch('/calendar/connections'),
  calendarPush: (timezone, task_ids) =>
    apiFetch('/calendar/push', {
      method: 'POST',
      body: JSON.stringify({ timezone, ...(task_ids ? { task_ids } : {}) }),
    }),
  // Two-way: read meetings for a range of days, and pick up tasks whose
  // event was moved or deleted in the calendar. end is inclusive.
  calendarPull: (start, end, timezone) =>
    apiFetch('/calendar/pull', {
      method: 'POST',
      body: JSON.stringify({ start, end, timezone }),
    }),
  // Change one of the user's own meetings (after they confirmed it).
  calendarEditMeeting: (body) =>
    apiFetch('/calendar/meeting', { method: 'PUT', body: JSON.stringify(body) }),
  // Automatic sync: {add, change, remove: [task ids], timezone}.
  calendarAuto: (body) =>
    apiFetch('/calendar/auto', { method: 'POST', body: JSON.stringify(body) }),
  // What syncs with one connected calendar (partial update).
  calendarSetPrefs: (provider, changes) =>
    apiFetch(`/calendar/prefs/${provider}`, { method: 'PUT', body: JSON.stringify(changes) }),
  calendarDisconnect: (provider) =>
    apiFetch(`/calendar/disconnect/${provider}`, { method: 'DELETE' }),
  calendarDeleteEvent: (taskId) =>
    apiFetch(`/calendar/event/${taskId}`, { method: 'DELETE' }),

  // AI Chat (add / delete / bulk-modify tasks via natural language)
  chat: (message, hat_id, history, opts = {}) =>
    apiFetch('/chat', {
      method: 'POST',
      timeoutMs: AI_TIMEOUT_MS,
      body: JSON.stringify({
        message,
        ...(hat_id != null ? { hat_id } : {}),
        history: history || [],
        timezone: userTimezone(),
        // Only sent when on, so an old server never sees an unknown field.
        ...(opts.incognito ? { incognito: true } : {}),
        ...(opts.voice ? { voice: true } : {}),
      }),
    }),
  chatUndo: (undo_token) =>
    apiFetch('/chat/undo', {
      method: 'POST',
      body: JSON.stringify(undo_token != null ? { undo_token } : {}),
    }),

  // AI Coaching Hub (CBT, action, executive-function, charge, clarity coaches)
  coach: (coach_id, message, hat_id, history, opts = {}) =>
    apiFetch('/coach', {
      method: 'POST',
      timeoutMs: AI_TIMEOUT_MS,
      body: JSON.stringify({
        coach_id,
        message,
        ...(hat_id != null ? { hat_id } : {}),
        history: history || [],
        timezone: userTimezone(),
        // Only sent when on, so an old server never sees an unknown field.
        ...(opts.incognito ? { incognito: true } : {}),
        ...(opts.voice ? { voice: true } : {}),
        ...(opts.routine ? { routine: opts.routine } : {}),
      }),
    }),

  // Plan your year (/plan)
  getPlan: () => apiFetch('/plan'),
  // Counts only (no content, no cookies) for the admin panel's /plan funnel.
  planEvent: (event, extra) => apiFetch('/plan/event', { method: 'POST', body: JSON.stringify({ event, ...(extra || {}) }) }).catch(() => {}),
  planFocusIdeas: (body) => apiFetch('/plan/focus-ideas', { method: 'POST', timeoutMs: AI_TIMEOUT_MS, body: JSON.stringify(body) }),
  planHabitHelp: (body) => apiFetch('/plan/habit-help', { method: 'POST', timeoutMs: AI_TIMEOUT_MS, body: JSON.stringify(body) }),
  savePlan: (body) => apiFetch('/plan', { method: 'POST', body: JSON.stringify({ ...body, timezone: userTimezone() }) }),
  emailPlan: (body) => apiFetch('/plan/email', { method: 'POST', body: JSON.stringify({ ...body, timezone: userTimezone() }) }),
  planTrial: (body) => apiFetch('/plan/trial', { method: 'POST', body: JSON.stringify({ ...body, timezone: userTimezone() }) }),
  claimPlan: (token) => apiFetch('/plan/claim', { method: 'POST', body: JSON.stringify({ token }) }),

  // Daily routine reminder emails (morning plan / evening wind-down)
  getRoutine: () => apiFetch('/routine'),
  saveRoutine: (fields) => apiFetch('/routine', {
    method: 'PUT',
    body: JSON.stringify({ ...fields, timezone: userTimezone() }),
  }),

  // Timebox pool dismissals — synced across devices
  getDismissed: (date) => apiFetch(`/timebox/dismissed/${date}`),
  saveDismissed: (date, task_ids) =>
    apiFetch(`/timebox/dismissed/${date}`, {
      method: 'PUT',
      body: JSON.stringify({ task_ids }),
    }),

  // Saved chats — one auto-resumed thread per hub tool
  chatThreadGet: (toolId) => apiFetch(`/chat/thread/${encodeURIComponent(toolId)}`),
  chatThreadClear: (toolId) => apiFetch(`/chat/thread/${encodeURIComponent(toolId)}`, { method: 'DELETE' }),

  // Goals — the goal-setting framework (max 3 active per hat)
  getGoals: (all) => apiFetch(all ? '/goals?include=all' : '/goals'),
  createGoal: (data) => apiFetch('/goals', { method: 'POST', body: JSON.stringify(data) }),
  updateGoal: (id, data) => apiFetch(`/goals/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  checkinGoal: (id, note) =>
    apiFetch(`/goals/${id}/checkin`, { method: 'POST', body: JSON.stringify({ note: note || '' }) }),
  deleteGoal: (id) => apiFetch(`/goals/${id}`, { method: 'DELETE' }),
  addMilestone: (goalId, title) =>
    apiFetch(`/goals/${goalId}/milestones`, { method: 'POST', body: JSON.stringify({ title }) }),
  updateMilestone: (goalId, milestoneId, data) =>
    apiFetch(`/goals/${goalId}/milestones/${milestoneId}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteMilestone: (goalId, milestoneId) =>
    apiFetch(`/goals/${goalId}/milestones/${milestoneId}`, { method: 'DELETE' }),
  reorderMilestones: (goalId, ids) =>
    apiFetch(`/goals/${goalId}/milestones/reorder`, { method: 'PUT', body: JSON.stringify({ ids }) }),

  // Time blocks — named calendar time that isn't a task (server-synced)
  getBlocks: () => apiFetch('/blocks'),
  createBlock: (data) => apiFetch('/blocks', { method: 'POST', body: JSON.stringify(data) }),
  updateBlock: (id, data) => apiFetch(`/blocks/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteBlock: (id, date) =>
    apiFetch(`/blocks/${id}${date ? `?date=${encodeURIComponent(date)}` : ''}`, { method: 'DELETE' }),

  // AI memory — persistent notes the hub keeps between conversations
  coachMemoryList: () => apiFetch('/coach/memory'),
  coachMemoryDelete: (id) => apiFetch(`/coach/memory/${id}`, { method: 'DELETE' }),
  coachMemoryClear: () => apiFetch('/coach/memory', { method: 'DELETE' }),
};
