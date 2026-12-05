import { api, COACHES, detectCrisis } from './lib/api.js';
import { $, h, taskList, focusBanner, crisisCard, withSession } from './lib/ui.js';

const root = $('#root');
let tab = 'coach';

document.querySelectorAll('[data-tab]').forEach((b) => b.addEventListener('click', () => {
  tab = b.dataset.tab; show();
}));

function show() {
  document.querySelectorAll('[data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
  return withSession(root, tab === 'coach' ? renderCoach : renderToday);
}

// ── Today ──────────────────────────────────────────────────────────────────
async function renderToday() {
  const [tasks, banner] = await Promise.all([api.tasks(), focusBanner(renderToday)]);
  root.replaceChildren(...[banner, h('div', { class: 'list' }, taskList(tasks, { onChange: renderToday }))].filter(Boolean));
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
