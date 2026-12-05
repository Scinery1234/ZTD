import { getSettings, clearSession, DEFAULT_API_BASE } from './lib/api.js';
import { normalizeSite, siteOrigin } from './lib/sites.js';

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

// ── Focus blocking list ────────────────────────────────────────────────────

async function loadSites() {
  const { blockedSites = [] } = await chrome.storage.local.get('blockedSites');
  const ul = $('#sites');
  ul.replaceChildren();
  if (!blockedSites.length) {
    const li = document.createElement('li'); li.className = 'muted'; li.textContent = 'No sites yet.'; ul.append(li);
  }
  for (const site of blockedSites) {
    const ok = await chrome.permissions.contains({ origins: [siteOrigin(site)] });
    const li = document.createElement('li'); li.className = 'task';
    const name = document.createElement('span'); name.className = 'desc'; name.textContent = site;
    li.append(name);
    if (!ok) {
      const fix = document.createElement('button'); fix.className = 'btn'; fix.textContent = 'Allow blocking';
      fix.title = 'Chrome needs your OK before MadeHappen can block this site';
      fix.onclick = async () => { await chrome.permissions.request({ origins: [siteOrigin(site)] }); loadSites(); };
      li.append(fix);
    }
    const rm = document.createElement('button'); rm.className = 'btn ghost'; rm.textContent = '✕'; rm.title = 'Remove';
    rm.onclick = async () => {
      const { blockedSites: cur = [] } = await chrome.storage.local.get('blockedSites');
      await chrome.storage.local.set({ blockedSites: cur.filter((s) => s !== site) });
      // Hand the access back to Chrome; the custom server's own origin is never a listed site.
      await chrome.permissions.remove({ origins: [siteOrigin(site)] }).catch(() => {});
      loadSites();
    };
    li.append(rm);
    ul.append(li);
  }
}

$('#addSite').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('#siteStatus').textContent = '';
  const site = normalizeSite($('#site').value);
  if (!site) { $('#siteStatus').textContent = 'Enter a site like youtube.com'; return; }
  // Must run inside the click's user gesture, before other awaits.
  const granted = await chrome.permissions.request({ origins: [siteOrigin(site)] });
  const { blockedSites = [] } = await chrome.storage.local.get('blockedSites');
  if (!blockedSites.includes(site)) await chrome.storage.local.set({ blockedSites: [...blockedSites, site] });
  if (!granted) $('#siteStatus').textContent = `Added, but Chrome wasn't given permission — ${site} won't be blocked until you allow it.`;
  $('#site').value = '';
  loadSites();
});

loadSites();

// ── Smart focus ────────────────────────────────────────────────────────────
let smartOn = false;

async function loadSmart() {
  const { smartFocus } = await chrome.storage.local.get('smartFocus');
  const on = smartOn = !!smartFocus && await chrome.permissions.contains({ permissions: ['tabs'] });
  $('#smartToggle').textContent = on ? 'Turn off smart focus' : 'Turn on smart focus';
  $('#smartToggle').className = on ? 'btn' : 'btn primary';
  $('#smartStatus').textContent = on ? 'On' : '';
}

$('#smartToggle').addEventListener('click', async () => {
  // No await before permissions.request: it must run inside the click.
  if (smartOn) {
    await chrome.storage.local.set({ smartFocus: false });
    await chrome.permissions.remove({ permissions: ['tabs'] });
  } else {
    const granted = await chrome.permissions.request({ permissions: ['tabs'] });
    await chrome.storage.local.set({ smartFocus: granted });
    if (!granted) $('#smartStatus').textContent = 'Chrome permission not given, so smart focus stays off.';
  }
  loadSmart();
});

$('#smartForget').addEventListener('click', async () => {
  await chrome.storage.local.remove(['smartAllowed', 'smartVerdicts']);
  $('#smartStatus').textContent = 'Forgotten.';
});

loadSmart();
