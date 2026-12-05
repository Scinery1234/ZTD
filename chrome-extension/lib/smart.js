// Smart focus: during an opted-in focus session, notice when the active tab
// seems unrelated to the task and ask, gently, whether it's part of the work.
// Imported by the service worker. Needs the optional `tabs` permission.
import { api } from './api.js';

const DWELL_MS = 45000;          // time on a page before it's judged
const MAX_AI_CHECKS = 20;        // per session; then only remembered answers are used
const SWITCH_WINDOW_MS = 120000; // tab-switch burst window...
const SWITCH_LIMIT = 8;          // ...and how many switches count as a burst
const SWITCH_QUIET_MS = 600000;  // don't mention switching more than every 10 min
const NEVER_CHECK = ['madehappen.app', 'localhost'];

export async function smartEnabled() {
  const { smartFocus } = await chrome.storage.local.get('smartFocus');
  return !!smartFocus && chrome.permissions.contains({ permissions: ['tabs'] });
}

async function activeFocus() {
  const { focus } = await chrome.storage.local.get('focus');
  return focus && focus.endsAt > Date.now() ? focus : null;
}

const taskKey = (focus) => String(focus.taskId || focus.description || '');

function hostOf(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return null;
    return u.hostname.replace(/^www\./, '');
  } catch { return null; }
}

/** Called whenever the active page may have changed. */
export async function onActivePage(tab, { switched = false } = {}) {
  if (!tab || !(await smartEnabled())) return;
  const focus = await activeFocus();
  if (!focus) return;
  if (switched) await noteSwitch(focus);
  const host = hostOf(tab.url || '');
  if (!host || NEVER_CHECK.some((h) => host === h || host.endsWith(`.${h}`))) {
    await chrome.alarms.clear('smart-check');
    return;
  }
  const { smartPending } = await chrome.storage.session.get('smartPending');
  if (smartPending && smartPending.tabId === tab.id && smartPending.host === host && smartPending.title === tab.title) return;
  await chrome.storage.session.set({ smartPending: { tabId: tab.id, host, title: tab.title || '' } });
  chrome.alarms.create('smart-check', { when: Date.now() + DWELL_MS });
}

/** The dwell alarm fired: judge the page if the user is still on it. */
export async function runCheck() {
  const { smartPending: p } = await chrome.storage.session.get('smartPending');
  const focus = await activeFocus();
  if (!p || !focus || !(await smartEnabled())) return;
  let tab;
  try { tab = await chrome.tabs.get(p.tabId); } catch { return; }
  if (!tab.active || hostOf(tab.url || '') !== p.host) return;

  const key = taskKey(focus);
  const s = await chrome.storage.local.get(['smartAllowed', 'smartVerdicts', 'blockedSites']);
  const allowed = (s.smartAllowed || {})[key] || [];
  if (allowed.includes(p.host) || (s.blockedSites || []).includes(p.host)) return;

  const sess = await chrome.storage.session.get(['smartNudged', 'smartChecks']);
  const nudged = sess.smartNudged || [];
  if (nudged.includes(p.host)) return; // one nudge per site per session

  const verdicts = s.smartVerdicts || {};
  const vKey = `${key}|${p.host}|${p.title}`;
  let result = verdicts[vKey];
  if (!result) {
    const checks = sess.smartChecks || 0;
    if (checks >= MAX_AI_CHECKS) return;
    await chrome.storage.session.set({ smartChecks: checks + 1 });
    try {
      result = await api.focusRelevance({ task_id: focus.taskId || undefined, task: focus.description, site: p.host, title: p.title });
    } catch { return; } // offline, signed out, AI unavailable: stay quiet
    verdicts[vKey] = result;
    // Keep the remembered verdicts small.
    const keys = Object.keys(verdicts);
    if (keys.length > 300) keys.slice(0, keys.length - 300).forEach((k) => delete verdicts[k]);
    await chrome.storage.local.set({ smartVerdicts: verdicts });
  }
  if (result.verdict !== 'unrelated') return;

  await chrome.storage.session.set({ smartNudged: [...nudged, p.host] });
  chrome.notifications.create(`smart-page|${p.tabId}|${p.host}`, {
    type: 'basic', iconUrl: 'icons/128.png', priority: 1,
    title: `Is this part of “${focus.description || 'your task'}”?`,
    message: result.reason || `${p.host} doesn't look connected to it.`,
    buttons: [{ title: 'Yes, it’s for this task' }, { title: 'No — back to it' }],
  });
}

async function noteSwitch(focus) {
  const now = Date.now();
  const s = await chrome.storage.session.get(['smartSwitches', 'smartSwitchNudgedAt']);
  const recent = (s.smartSwitches || []).filter((t) => now - t < SWITCH_WINDOW_MS);
  recent.push(now);
  await chrome.storage.session.set({ smartSwitches: recent });
  if (recent.length < SWITCH_LIMIT || now - (s.smartSwitchNudgedAt || 0) < SWITCH_QUIET_MS) return;
  await chrome.storage.session.set({ smartSwitchNudgedAt: now, smartSwitches: [] });
  chrome.notifications.create('smart-switch', {
    type: 'basic', iconUrl: 'icons/128.png', priority: 1,
    title: 'Lots of tab switching',
    message: `Feeling stuck on “${focus.description || 'your task'}”? The Action Coach can help you find a way in.`,
    buttons: [{ title: 'Talk to the Action Coach' }, { title: 'I’m fine' }],
  });
}

export async function onNotificationButton(id, index) {
  chrome.notifications.clear(id);
  if (id === 'smart-switch') {
    if (index === 0) await openCoach('I keep switching tabs and can’t settle into my task.');
    return;
  }
  if (!id.startsWith('smart-page|')) return;
  const [, tabId, host] = id.split('|');
  const focus = await activeFocus();
  if (index === 0 && focus) {
    // Remember the answer for this task, so the site is never questioned again.
    const { smartAllowed = {} } = await chrome.storage.local.get('smartAllowed');
    const key = taskKey(focus);
    smartAllowed[key] = [...new Set([...(smartAllowed[key] || []), host])];
    await chrome.storage.local.set({ smartAllowed });
  } else if (index === 1) {
    if (focus) await chrome.storage.local.set({ focus: { ...focus, drifts: (focus.drifts || 0) + 1 } });
    try {
      const tab = await chrome.tabs.get(Number(tabId));
      if (hostOf(tab.url || '') === host) await chrome.tabs.goBack(tab.id).catch(() => chrome.tabs.remove(tab.id));
    } catch { /* tab already gone */ }
  }
}

async function openCoach(text) {
  await chrome.storage.local.set({ lastCoach: 'action' });
  await chrome.storage.session.set({ pendingCoachText: text });
  try {
    const win = await chrome.windows.getLastFocused();
    await chrome.sidePanel.open({ windowId: win.id });
  } catch {
    // Not allowed outside a direct click in some Chrome versions: open as a tab.
    await chrome.tabs.create({ url: 'sidepanel.html' });
  }
}

/** Forget per-session state (called when a focus session starts or ends). */
export async function resetSession() {
  await chrome.alarms.clear('smart-check');
  await chrome.storage.session.remove(['smartPending', 'smartNudged', 'smartChecks', 'smartSwitches', 'smartSwitchNudgedAt']);
}
