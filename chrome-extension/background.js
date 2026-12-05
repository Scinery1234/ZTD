// MadeHappen service worker: context menus, focus timer, keyboard commands.
import { api, AuthError } from './lib/api.js';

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
  await updateBadge();
  return focus;
}

async function stopFocus() {
  await chrome.storage.local.remove('focus');
  await chrome.alarms.clear('focus-end');
  await chrome.alarms.clear('focus-tick');
  await chrome.action.setBadgeText({ text: '' });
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
  if (alarm.name !== 'focus-end') return;
  const { focus } = await chrome.storage.local.get('focus');
  await stopFocus();
  if (!focus) return;
  if (focus.taskId) { try { await api.pomodoro(focus.taskId); } catch { /* offline: the session still counts locally */ } }
  notify('Focus session done 🎉', focus.description ? `Nice work on “${focus.description}”. Take a short break.` : 'Take a short break.');
});

chrome.runtime.onStartup.addListener(updateBadge);
