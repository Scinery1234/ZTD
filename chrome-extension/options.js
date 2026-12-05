import { getSettings, clearSession, DEFAULT_API_BASE } from './lib/api.js';

const $ = (s) => document.querySelector(s);

async function load() {
  const { apiBase, user } = await getSettings();
  $('#apiBase').value = apiBase;
  $('#account').textContent = user ? `Signed in as ${user.email} (${user.tier_name || user.tier})` : 'Not signed in.';
  $('#signout').disabled = !user;
}

$('#signout').addEventListener('click', async () => { await clearSession(); load(); });

$('#save').addEventListener('click', async () => {
  const raw = $('#apiBase').value.trim().replace(/\/$/, '') || DEFAULT_API_BASE;
  let url;
  try { url = new URL(raw); } catch { $('#status').textContent = 'That is not a valid address.'; return; }
  // A custom server needs its own host permission, asked for at the moment of saving.
  const granted = await chrome.permissions.request({ origins: [`${url.origin}/*`] });
  if (!granted) { $('#status').textContent = 'Permission to reach that server was not granted.'; return; }
  const { apiBase } = await getSettings();
  await chrome.storage.local.set({ apiBase: raw });
  if (apiBase !== raw) await clearSession(); // a token from one server is meaningless on another
  $('#status').textContent = 'Saved.';
  load();
});

load();
