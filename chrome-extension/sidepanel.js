import { api, COACHES, detectCrisis, memorySource, MEMORY_MAX_CHARS, MEMORY_MAX_NOTES } from './lib/api.js';
import { $, h, taskList, focusBanner, crisisCard, withSession } from './lib/ui.js';

const root = $('#root');
let tab = 'coach';

document.querySelectorAll('[data-tab]').forEach((b) => b.addEventListener('click', () => {
  tab = b.dataset.tab; show();
}));

function show() {
  document.querySelectorAll('[data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
  return withSession(root, { coach: renderCoach, today: renderToday, memory: renderMemory }[tab]);
}

// ── Today ──────────────────────────────────────────────────────────────────
async function renderToday() {
  const [tasks, banner] = await Promise.all([api.tasks(), focusBanner(renderToday)]);
  root.replaceChildren(...[banner, h('div', { class: 'list' }, taskList(tasks, { onChange: renderToday }))].filter(Boolean));
}

// ── Memory ─────────────────────────────────────────────────────────────────
// What every coach remembers about the user. Same notes as the web app.
async function renderMemory() {
  const notes = await api.memoryList();
  const err = h('div', { class: 'error', style: 'padding:0 12px' });
  const box = h('textarea', { maxlength: MEMORY_MAX_CHARS, placeholder: 'Add something to remember… e.g. “I work best in the mornings.”' });
  const addBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Add');
  const add = async (e) => {
    e?.preventDefault();
    const text = box.value.trim();
    if (!text) return;
    addBtn.disabled = true; err.textContent = '';
    try { await api.memoryAdd(text); await renderMemory(); }
    catch (ex) { err.textContent = ex.message; addBtn.disabled = false; }
  };
  box.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) add(e); });

  const list = h('div', { class: 'list' },
    notes.length ? notes.map(noteView) : h('div', { class: 'empty' },
      'Nothing saved yet. As you talk with the coaches, goals and anything you ask them to remember appear here — or add a note yourself.'));

  let confirming = false;
  const clearBtn = h('button', { class: 'btn', onclick: async () => {
    if (!confirming) { confirming = true; clearBtn.textContent = 'Yes, forget everything'; clearBtn.style.color = 'var(--danger)'; return; }
    await api.memoryClear(); renderMemory();
  } }, 'Forget everything');

  root.replaceChildren(
    h('div', { class: 'note', style: 'border:none' },
      'What your coaches remember between conversations, shared by all of them. Notes you add or edit are marked “You” and treated as accurate.'),
    h('form', { class: 'memadd', onsubmit: add }, box, addBtn), err, list,
    notes.length ? h('div', { class: 'row pad', style: 'border-top:1px solid var(--line);margin:0' },
      clearBtn, h('span', { class: 'muted count' }, `${notes.length} of ${MEMORY_MAX_NOTES}`)) : null);

  function noteView(n) {
    const el = h('div', { class: 'mem' });
    const read = () => el.replaceChildren(
      h('div', { class: 'meta' }, h('span', {}, memorySource(n.coach_id)), h('span', {}, (n.created_at || '').slice(0, 10))),
      h('div', { class: 'text' }, n.content),
      h('div', { class: 'tools' },
        h('button', { class: 'btn ghost', title: 'Edit', onclick: edit }, '✎'),
        h('button', { class: 'btn ghost', title: 'Forget this', onclick: async () => {
          el.style.opacity = .4;
          try { await api.memoryDelete(n.id); el.remove(); } catch (ex) { el.style.opacity = 1; alert(ex.message); }
        } }, '✕')));
    const edit = () => {
      el.classList.add('editing');
      const ta = h('textarea', { maxlength: MEMORY_MAX_CHARS, rows: 3 }); ta.value = n.content;
      const count = h('span', { class: 'muted count' }, `${n.content.length}/${MEMORY_MAX_CHARS}`);
      const e2 = h('div', { class: 'error' });
      const cancel = () => { el.classList.remove('editing'); read(); };
      const save = async () => {
        const text = ta.value.trim();
        if (!text) { e2.textContent = 'A note can’t be empty — delete it instead.'; return; }
        if (text === n.content) return cancel();
        try { n = await api.memoryUpdate(n.id, text); cancel(); } catch (ex) { e2.textContent = ex.message; }
      };
      ta.addEventListener('input', () => { count.textContent = `${ta.value.length}/${MEMORY_MAX_CHARS}`; });
      ta.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); save(); }
        if (e.key === 'Escape') cancel();
      });
      el.replaceChildren(ta, e2, h('div', { class: 'row' },
        h('button', { class: 'btn primary', onclick: save }, 'Save'), h('button', { class: 'btn', onclick: cancel }, 'Cancel'), count));
      ta.focus();
    };
    read();
    return el;
  }
}

// ── Coach ──────────────────────────────────────────────────────────────────
// Conversations are the same server-side threads the web and iOS apps use,
// so a chat started here continues on any device.
let coachId = 'guide';
let messages = [];

async function renderCoach() {
  const { lastCoach } = await chrome.storage.local.get('lastCoach');
  coachId = lastCoach || coachId;
  const select = h('select', { onchange: async () => {
    coachId = select.value; await chrome.storage.local.set({ lastCoach: coachId }); renderCoach();
  } }, COACHES.map((c) => h('option', { value: c.id, selected: c.id === coachId }, `${c.icon}  ${c.name}`)));

  const chat = h('div', { class: 'chat' }, h('div', { class: 'msg assistant typing' }, '…'));
  const box = h('textarea', { placeholder: 'Type your message…  (Enter to send)' });
  const send = h('button', { class: 'btn primary' }, 'Send');
  root.replaceChildren(
    h('div', { class: 'pad', style: 'padding-bottom:0' }, select), chat,
    h('form', { class: 'composer', onsubmit: (e) => { e.preventDefault(); submit(); } }, box, send),
    h('div', { class: 'note' }, 'AI coaching, not therapy. In crisis? Lifeline 13 11 14 · Emergency 000'));

  const draw = () => {
    chat.replaceChildren(...(messages.length ? messages : [{ role: 'assistant', content: 'Hi, I’m here. What’s on your mind?' }])
      .map((m) => m.crisis ? crisisCard() : h('div', { class: `msg ${m.role}` }, m.content)));
    chat.scrollTop = chat.scrollHeight;
  };

  const thread = await api.coachThread(coachId);
  messages = (thread.messages || []).filter((m) => (m.role === 'user' || m.role === 'assistant') && m.content)
    .map((m) => ({ role: m.role, content: m.content }));
  draw();

  async function submit(text = box.value.trim()) {
    if (!text || send.disabled) return;
    box.value = ''; send.disabled = true;
    const history = messages.filter((m) => !m.crisis);
    messages.push({ role: 'user', content: text });
    if (detectCrisis(text)) messages.push({ crisis: true });
    draw();
    chat.append(h('div', { class: 'msg assistant typing' }, '···'));
    chat.scrollTop = chat.scrollHeight;
    try {
      const res = await api.coach(coachId, text, history);
      messages.push({ role: 'assistant', content: res.reply });
      const added = res.tasks_added || [];
      if (added.length) messages.push({ role: 'assistant', content: `✅ Added ${added.length} task${added.length > 1 ? 's' : ''} to your list.` });
    } catch (e) {
      messages.push({ role: 'assistant', content: `Sorry — ${e.message}` });
    }
    send.disabled = false; draw(); box.focus();
  }

  box.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); } });

  // Text sent from the "Talk this through with a coach" context menu.
  const { pendingCoachText } = await chrome.storage.session.get('pendingCoachText');
  if (pendingCoachText) {
    await chrome.storage.session.remove('pendingCoachText');
    box.value = `I just read this and want to talk it through:\n\n“${pendingCoachText}”`;
    box.focus();
  }
}

chrome.storage.session.onChanged.addListener((changes) => {
  if (changes.pendingCoachText?.newValue) { tab = 'coach'; show(); }
});

show();
