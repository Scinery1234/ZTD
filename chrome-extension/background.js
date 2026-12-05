// MadeHappen service worker: context menus, focus timer, keyboard commands.
import { api, AuthError } from './lib/api.js';
import { siteOrigin } from './lib/sites.js';
import * as smart from './lib/smart.js';

const MENU_ADD = 'mh-add-task';
const MENU_COACH = 'mh-ask-coach';

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: MENU_ADD, title: 'Add to MadeHappen', contexts: ['selection', 'page', 'link'] });
    chrome.contextMenus.create({ id: MENU_COACH, title: 'Talk this through with a coach', contexts: ['selection'] });
  });
});

const clean = (s, max) => (s || '').replace(/\s+/g, ' ').trim().slice(0, max);

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === MENU_COACH) {
    // sidePanel.open must run inside the click's user gesture, before any await.
    chrome.sidePanel.open({ windowId: tab.windowId });
    chrome.storage.session.set({ pendingCoachText: clean(info.selectionText, 2000) });
    return;
  }
  if (info.menuItemId === MENU_ADD) addFromPage(info, tab);
});

async function addFromPage(info, tab) {
  const url = info.linkUrl || info.pageUrl || tab?.url || '';
  const description = clean(info.selectionText, 200) || clean(tab?.title, 200) || url;
  const notes = [url, info.selectionText && info.selectionText.length > 200 ? clean(info.selectionText, 4000) : '']
    .filter(Boolean).join('\n\n');
  try {
    await api.addTask({ description, notes });
    notify('Added to MadeHappen', description);
  } catch (e) {
    notify(e instanceof AuthError ? 'Sign in to MadeHappen' : 'Could not add task',
      e instanceof AuthError ? 'Open the MadeHappen toolbar button to sign in.' : e.message);
  }
}

function notify(title, message) {
  chrome.notifications.create({ type: 'basic', iconUrl: 'icons/128.png', title, message: message || '' });
}

chrome.commands.onCommand.addListener((command, tab) => {
  if (command === 'open-side-panel' && tab) chrome.sidePanel.open({ windowId: tab.windowId });
});

// ── Focus timer ────────────────────────────────────────────────────────────
// State lives in storage so it survives the worker being shut down.
// focus = { taskId, description, minutes, endsAt }

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === 'focus:start') startFocus(msg).then(sendResponse);
  else if (msg?.type === 'focus:stop') stopFocus().then(sendResponse);
  else return false;
  return true;
});

async function startFocus({ taskId, description, minutes = 25 }) {
  const focus = { taskId, description, minutes, endsAt: Date.now() + minutes * 60000 };
  await chrome.storage.local.set({ focus });
  chrome.alarms.create('focus-end', { when: focus.endsAt });
  chrome.alarms.create('focus-tick', { periodInMinutes: 1 });
  await Promise.all([updateBadge(), syncBlockRules(), smart.resetSession()]);
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  smart.onActivePage(tab);
  return focus;
}

async function stopFocus() {
  await chrome.storage.local.remove('focus');
  await chrome.alarms.clear('focus-end');
  await chrome.alarms.clear('focus-tick');
  await chrome.action.setBadgeText({ text: '' });
  await Promise.all([syncBlockRules(), smart.resetSession()]);
  return null;
}

async function updateBadge() {
  const { focus } = await chrome.storage.local.get('focus');
  if (!focus) return chrome.action.setBadgeText({ text: '' });
  const mins = Math.max(0, Math.ceil((focus.endsAt - Date.now()) / 60000));
  await chrome.action.setBadgeBackgroundColor({ color: '#f97316' });
  await chrome.action.setBadgeText({ text: `${mins}m` });
}

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name === 'focus-tick') return updateBadge();
  if (alarm.name === 'smart-check') return smart.runCheck();
  if (alarm.name !== 'focus-end') return;
  const { focus } = await chrome.storage.local.get('focus');
  await stopFocus();
  if (!focus) return;
  if (focus.taskId) { try { await api.pomodoro(focus.taskId); } catch { /* offline: the session still counts locally */ } }
  const back = focus.drifts ? ` You came back to it ${focus.drifts === 1 ? 'once' : `${focus.drifts} times`} — that's the skill.` : '';
  notify('Focus session done 🎉', (focus.description ? `Nice work on “${focus.description}”. Take a short break.` : 'Take a short break.') + back);
});

// The browser may have been closed when a session ended.
chrome.runtime.onStartup.addListener(async () => {
  const { focus } = await chrome.storage.local.get('focus');
  if (focus && focus.endsAt <= Date.now()) return stopFocus();
  await Promise.all([updateBadge(), syncBlockRules()]);
});

// ── Site blocking during focus sessions ────────────────────────────────────
// blockedSites = ['youtube.com', ...], edited in Options. Each site is only
// blocked once the user has granted the extension access to it (asked for when
// they add it), which is what declarativeNetRequestWithHostAccess requires.
// Only top-level navigations are redirected, to blocked.html.


async function syncBlockRules() {
  const { focus, blockedSites = [] } = await chrome.storage.local.get(['focus', 'blockedSites']);
  const active = focus && focus.endsAt > Date.now();
  const sites = [];
  if (active) {
    for (const site of blockedSites) {
      if (await chrome.permissions.contains({ origins: [siteOrigin(site)] })) sites.push(site);
    }
  }
  const existing = await chrome.declarativeNetRequest.getDynamicRules();
  await chrome.declarativeNetRequest.updateDynamicRules({
    removeRuleIds: existing.map((r) => r.id),
    addRules: sites.map((site, i) => ({
      id: i + 1,
      priority: 1,
      action: { type: 'redirect', redirect: { extensionPath: `/blocked.html?site=${encodeURIComponent(site)}` } },
      condition: { requestDomains: [site], resourceTypes: ['main_frame'] },
    })),
  });
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && changes.blockedSites) syncBlockRules();
});
chrome.permissions.onAdded.addListener(syncBlockRules);
chrome.permissions.onRemoved.addListener(syncBlockRules);

// ── Smart focus (opt-in; needs the optional `tabs` permission) ────────────
chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  try { smart.onActivePage(await chrome.tabs.get(tabId), { switched: true }); } catch { /* tab closed */ }
});
chrome.tabs.onUpdated.addListener((_id, change, tab) => {
  if (tab.active && (change.status === 'complete' || change.title)) smart.onActivePage(tab);
});
chrome.windows.onFocusChanged.addListener(async (windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE) return;
  const [tab] = await chrome.tabs.query({ active: true, windowId });
  smart.onActivePage(tab);
});
chrome.notifications.onButtonClicked.addListener((id, index) => smart.onNotificationButton(id, index));
chrome.permissions.onRemoved.addListener(({ permissions = [] }) => {
  if (permissions.includes('tabs')) chrome.storage.local.set({ smartFocus: false });
});
