// Shown instead of a blocked site during a focus session.
const $ = (s) => document.querySelector(s);
const site = new URLSearchParams(location.search).get('site') || '';
const siteUrl = `https://${site}`;
$('#site').textContent = site || 'This site';
document.querySelectorAll('.site').forEach((el) => { el.textContent = site || 'the site'; });

const { focus } = await chrome.storage.local.get('focus');
if (!focus || focus.endsAt <= Date.now()) {
  // Session already over (e.g. stale tab): just go where the user was heading.
  if (site) location.replace(siteUrl);
} else {
  $('#task').textContent = focus.description || 'Focus session';
  const tick = () => {
    const s = Math.max(0, Math.round((focus.endsAt - Date.now()) / 1000));
    $('#left').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    if (s === 0 && site) location.replace(siteUrl);
  };
  tick(); setInterval(tick, 1000);
}

$('#back').addEventListener('click', () => {
  if (history.length > 1) history.back(); else window.close();
});

$('#coach').addEventListener('click', async () => {
  const win = await chrome.windows.getCurrent();
  await chrome.sidePanel.open({ windowId: win.id });
  await chrome.storage.local.set({ lastCoach: 'action' });
  await chrome.storage.session.set({
    pendingCoachText: `I'm in a focus session on "${focus?.description || 'my task'}" and keep drifting to ${site || 'other sites'}.`,
  });
});

$('#end').addEventListener('click', async () => {
  await chrome.runtime.sendMessage({ type: 'focus:stop' });
  if (site) location.replace(siteUrl);
});
