import { api } from './lib/api.js';
import { $, h, taskList, focusBanner, withSession } from './lib/ui.js';

const root = $('#root');

$('#panel').addEventListener('click', async () => {
  const win = await chrome.windows.getCurrent();
  await chrome.sidePanel.open({ windowId: win.id });
  window.close();
});

async function render() {
  const [tasks, banner] = await Promise.all([api.tasks(), focusBanner(render)]);
  const err = h('div', { class: 'error' });
  const input = h('input', { type: 'text', placeholder: 'Add a task…  e.g. Call Sam @work !today' });
  const form = h('form', { class: 'stack pad', onsubmit: async (e) => {
    e.preventDefault();
    const value = input.value.trim();
    if (!value) return;
    input.disabled = true; err.textContent = '';
    try { await api.quickAdd(value); await render(); }
    catch (ex) { err.textContent = ex.message; input.disabled = false; }
  } }, input, err,
  h('div', { class: 'muted' }, '@category  !urgent / !today  ~daily  — separate several with commas'));
  root.replaceChildren(...[banner, form, h('div', { id: 'list' }, taskList(tasks, { onChange: render, limit: 12 }))].filter(Boolean));
  $('input', form).focus();
}

withSession(root, render);
