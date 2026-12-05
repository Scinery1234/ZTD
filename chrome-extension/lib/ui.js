// UI pieces shared by the popup and side panel.
import { api, getSettings, AuthError, CRISIS_RESOURCES } from './api.js';

export const $ = (sel, root = document) => root.querySelector(sel);
export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

/** Renders the sign-in form into `root`; resolves once signed in. */
export function renderLogin(root) {
  return new Promise((resolve) => {
    const err = h('div', { class: 'error' });
    const email = h('input', { type: 'email', placeholder: 'Email', autocomplete: 'username', required: true });
    const pw = h('input', { type: 'password', placeholder: 'Password', autocomplete: 'current-password', required: true });
    const submit = h('button', { class: 'btn primary', type: 'submit' }, 'Sign in');
    const form = h('form', { class: 'stack pad', onsubmit: async (e) => {
      e.preventDefault(); err.textContent = ''; submit.disabled = true;
      try { resolve(await api.login(email.value.trim(), pw.value)); }
      catch (ex) { err.textContent = ex.message; submit.disabled = false; }
    } },
      h('div', { class: 'muted' }, 'Sign in with your MadeHappen account.'),
      email, pw, err, submit,
      h('div', { class: 'muted' }, 'No account? ',
        h('a', { href: 'https://madehappen.app/register', target: '_blank' }, 'Create one'), ' · ',
        h('a', { href: 'options.html', target: '_blank' }, 'Server settings')));
    root.replaceChildren(form);
    email.focus();
  });
}

/** Today-first ordering: urgent, today, overdue/due-today, then the rest in the app's order. */
export function rankTasks(tasks) {
  const today = new Date().toISOString().slice(0, 10);
  const score = (t) => (t.priority === 'urgent' ? 0 : t.priority === 'today' ? 1 : t.due && t.due <= today ? 2 : 3);
  return [...tasks].sort((a, b) => score(a) - score(b) || a.position - b.position);
}

/** Task list with complete + focus actions. `onChange` re-renders the caller. */
export function taskList(tasks, { onChange, limit = 50 } = {}) {
  if (!tasks.length) return h('div', { class: 'empty' }, 'Nothing on your list. Enjoy the space ✨');
  return h('ul', { class: 'tasks' }, rankTasks(tasks).slice(0, limit).map((t) => {
    const li = h('li', { class: 'task' },
      h('button', { class: 'check', title: 'Mark done', onclick: async () => {
        li.style.opacity = .4;
        try { await api.done(t.id); onChange?.(); } catch (e) { li.style.opacity = 1; alert(e.message); }
      } }),
      h('span', { class: 'desc', title: t.description }, t.description),
      t.priority && h('span', { class: `pill ${t.priority}` }, t.priority),
      h('button', { class: 'btn ghost', title: 'Focus on this for 25 minutes', onclick: async () => {
        await chrome.runtime.sendMessage({ type: 'focus:start', taskId: t.id, description: t.description, minutes: 25 });
        onChange?.();
      } }, '▶'));
    return li;
  }));
}

/** Banner for the running focus session, or null. */
export async function focusBanner(onChange) {
  const { focus } = await chrome.storage.local.get('focus');
  if (!focus) return null;
  const left = h('span', { class: 'muted', style: 'color:#fff' });
  const tick = () => {
    const s = Math.max(0, Math.round((focus.endsAt - Date.now()) / 1000));
    left.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };
  tick(); const iv = setInterval(tick, 1000);
  return h('div', { class: 'focus' }, '⏱', h('span', { class: 'desc' }, focus.description || 'Focus session'), left,
    h('button', { class: 'btn', onclick: async () => {
      clearInterval(iv); await chrome.runtime.sendMessage({ type: 'focus:stop' }); onChange?.();
    } }, 'Stop'));
}

export function crisisCard() {
  return h('div', { class: 'crisis stack' },
    h('strong', {}, "💙 You're not alone. Please reach out to someone who can help:"),
    CRISIS_RESOURCES.map((r) => h('div', { class: 'row' },
      h('span', {}, `${r.name} — ${r.desc}`), h('a', { href: `tel:${r.num.replace(/\s/g, '')}` }, r.num))),
    h('span', { class: 'muted' }, 'MadeHappen coaches are AI, not a replacement for professional care.'));
}

/** Runs `fn` signed in, showing the login form first when needed. */
export async function withSession(root, fn) {
  const { token } = await getSettings();
  if (!token) await renderLogin(root);
  try { await fn(); }
  catch (e) {
    if (e instanceof AuthError) { await renderLogin(root); return fn(); }
    root.replaceChildren(h('div', { class: 'pad error' }, e.message));
  }
}
