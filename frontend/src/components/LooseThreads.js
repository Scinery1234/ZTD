import React, { useState, useRef, useEffect, useCallback } from 'react';
import { useAuth } from '../context/AuthContext';
import './LooseThreads.css';

const STORAGE_KEY = 'mh_loose_threads';
const TRASH_KEY   = 'mh_loose_threads_trash';
const MAX_OPEN    = 3;
const FONT_SIZES  = [12, 14, 16, 18, 20];
const DEFAULT_FONT_SIZE = 14;

const LT_LIMITS = { free: 3, pro: 10, premium: null };

function load(key) {
  try { return JSON.parse(localStorage.getItem(key) || '[]'); } catch { return []; }
}
function persist(key, data) {
  localStorage.setItem(key, JSON.stringify(data));
}
function generateId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2);
}

function formatDate(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);

  if (d.toDateString() === today.toDateString()) {
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
  if (d.toDateString() === yesterday.toDateString()) {
    return 'Yesterday';
  }
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

function getText(html) {
  return (html || '').replace(/<[^>]*>/g, ' ').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
}

// Hand the note to the main coach, ready to send: the idea becomes a goal,
// a smallest version, and a first step with a time.
function turnIntoPlan(text) {
  const idea = (text || '').trim();
  if (!idea) return;
  window.dispatchEvent(new CustomEvent('mh-open-ai-hub', {
    detail: {
      draft: `I've got an idea I'd like to make happen:\n\n"${idea.slice(0, 3000)}"\n\n`
        + 'Help me find the smallest version I could try, and the first step — and give it a time.',
    },
  }));
}

function getSnippet(html) {
  const text = html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
  return text.slice(0, 38) || null;
}

function NoteEditor({ note, onUpdate, onClose, onFontSize }) {
  const editorRef = useRef(null);
  const fontSize = note.fontSize || DEFAULT_FONT_SIZE;
  const sizeIdx = FONT_SIZES.indexOf(fontSize);

  useEffect(() => {
    if (editorRef.current) {
      editorRef.current.innerHTML = note.content;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [note.id]);

  const handleInput = useCallback(() => {
    if (editorRef.current) onUpdate(note.id, editorRef.current.innerHTML);
  }, [note.id, onUpdate]);

  const exec = (cmd) => {
    editorRef.current?.focus();
    document.execCommand(cmd, false, null);
  };

  const decreaseFont = (e) => {
    e.preventDefault();
    if (sizeIdx > 0) onFontSize(note.id, FONT_SIZES[sizeIdx - 1]);
  };

  const increaseFont = (e) => {
    e.preventDefault();
    if (sizeIdx < FONT_SIZES.length - 1) onFontSize(note.id, FONT_SIZES[sizeIdx + 1]);
  };

  return (
    <div className="lt-editor">
      <div className="lt-editor-header">
        <span className="lt-editor-date">{formatDate(note.createdAt || note.updatedAt)}</span>
        <button
          className="lt-plan-btn"
          onClick={() => turnIntoPlan(editorRef.current ? editorRef.current.innerText : getText(note.content))}
          title="Ask the coach to turn this into a first step"
        >✨ Turn into a plan</button>
        <button className="lt-close-btn" onClick={() => onClose(note.id)} title="Close">×</button>
      </div>
      <div className="lt-toolbar">
        <button className="lt-toolbar-btn" onMouseDown={e => { e.preventDefault(); exec('bold'); }} title="Bold">
          <strong>B</strong>
        </button>
        <button className="lt-toolbar-btn lt-toolbar-btn--italic" onMouseDown={e => { e.preventDefault(); exec('italic'); }} title="Italic">
          I
        </button>
        <button className="lt-toolbar-btn" onMouseDown={e => { e.preventDefault(); exec('insertUnorderedList'); }} title="Bullet list">
          •—
        </button>
        <button className="lt-toolbar-btn" onMouseDown={e => { e.preventDefault(); exec('insertOrderedList'); }} title="Numbered list">
          1.
        </button>
        <button className="lt-toolbar-btn lt-toolbar-btn--strike" onMouseDown={e => { e.preventDefault(); exec('strikeThrough'); }} title="Strikethrough">
          S
        </button>
        <div className="lt-toolbar-sep" />
        <button
          className="lt-toolbar-btn lt-toolbar-btn--font"
          onMouseDown={decreaseFont}
          disabled={sizeIdx === 0}
          title="Smaller text"
        >A−</button>
        <span className="lt-font-size-label">{fontSize}</span>
        <button
          className="lt-toolbar-btn lt-toolbar-btn--font"
          onMouseDown={increaseFont}
          disabled={sizeIdx === FONT_SIZES.length - 1}
          title="Larger text"
        >A+</button>
      </div>
      <div
        ref={editorRef}
        className="lt-editor-body"
        contentEditable
        suppressContentEditableWarning
        onInput={handleInput}
        data-placeholder="Write here…"
        style={{ fontSize: `${fontSize}px` }}
      />
    </div>
  );
}

export default function LooseThreads() {
  const { user, subscription } = useAuth();
  const tier  = subscription?.tier || user?.tier || 'free';
  const limit = LT_LIMITS[tier] ?? null;

  const [notes,     setNotes]     = useState(() => load(STORAGE_KEY));
  const [trash,     setTrash]     = useState(() => load(TRASH_KEY));
  const [openIds,   setOpenIds]   = useState([]);
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem('mh_lt_collapsed') === '1'; } catch { return false; }
  });
  const [trashOpen, setTrashOpen] = useState(false);

  const atLimit = limit !== null && notes.length >= limit;

  const saveNotes = (updated) => { setNotes(updated); persist(STORAGE_KEY, updated); };
  const saveTrash = (updated) => { setTrash(updated); persist(TRASH_KEY,   updated); };

  const createNote = () => {
    if (atLimit) return;
    const now  = Date.now();
    const note = { id: generateId(), content: '', createdAt: now, updatedAt: now, fontSize: DEFAULT_FONT_SIZE };
    saveNotes([note, ...notes]);
    setOpenIds(prev => [note.id, ...prev].slice(0, MAX_OPEN));
  };

  const openNote = (id) => {
    setOpenIds(prev => prev.includes(id) ? prev : [id, ...prev].slice(0, MAX_OPEN));
  };

  const closeNote = (id) => {
    setOpenIds(prev => prev.filter(x => x !== id));
  };

  const updateNote = useCallback((id, content) => {
    setNotes(prev => {
      const updated = prev.map(n => n.id === id ? { ...n, content, updatedAt: Date.now() } : n);
      persist(STORAGE_KEY, updated);
      return updated;
    });
  }, []);

  const updateFontSize = useCallback((id, fontSize) => {
    setNotes(prev => {
      const updated = prev.map(n => n.id === id ? { ...n, fontSize } : n);
      persist(STORAGE_KEY, updated);
      return updated;
    });
  }, []);

  const trashNote = (id) => {
    const note = notes.find(n => n.id === id);
    if (!note) return;
    closeNote(id);
    saveNotes(notes.filter(n => n.id !== id));
    saveTrash([{ ...note, deletedAt: Date.now() }, ...trash]);
  };

  const restoreNote = (id) => {
    const note = trash.find(n => n.id === id);
    if (!note) return;
    const { deletedAt, ...restored } = note;
    saveTrash(trash.filter(n => n.id !== id));
    saveNotes([restored, ...notes]);
  };

  const deleteForever = (id) => {
    saveTrash(trash.filter(n => n.id !== id));
  };

  const openNotes   = openIds.map(id => notes.find(n => n.id === id)).filter(Boolean);
  const closedNotes = notes.filter(n => !openIds.includes(n.id));

  return (
    <aside className={`lt-panel${collapsed ? ' lt-panel--collapsed' : ''}`}>
      <div className="lt-panel-header">
        {!collapsed && (
          <div className="lt-panel-title-row">
            <span className="lt-panel-title">Loose Threads</span>
            {limit !== null && (
              <span className={`lt-limit-badge${atLimit ? ' at-limit' : ''}`}>
                {notes.length}/{limit}
              </span>
            )}
          </div>
        )}
        <div className="lt-panel-actions">
          {!collapsed && (
            <button
              className={`lt-new-btn${atLimit ? ' disabled' : ''}`}
              onClick={createNote}
              title={atLimit ? `Limit reached (${limit} threads on ${tier} plan)` : 'New note'}
              disabled={atLimit}
            >
              + New
            </button>
          )}
          <button
            className="lt-collapse-btn"
            onClick={() => setCollapsed(c => {
              try { localStorage.setItem('mh_lt_collapsed', c ? '0' : '1'); } catch { /* ignore */ }
              return !c;
            })}
            title={collapsed ? 'Expand' : 'Collapse'}
          >
            {collapsed ? '«' : '»'}
          </button>
        </div>
      </div>

      {!collapsed && atLimit && (
        <div className="lt-limit-banner">
          <span>You've reached your {limit}-thread limit on the {tier} plan.</span>
          {tier === 'free' && <span className="lt-limit-hint"> Upgrade to Pro for 10 threads, or Premium for unlimited.</span>}
          {tier === 'pro'  && <span className="lt-limit-hint"> Upgrade to Premium for unlimited threads.</span>}
        </div>
      )}

      {!collapsed && (
        <div className="lt-panel-body">
          {openNotes.length === 0 && notes.length === 0 && (
            <div className="lt-empty">
              <p>No notes yet.</p>
              <button className="lt-empty-btn" onClick={createNote}>Create a note</button>
            </div>
          )}

          {openNotes.length === 0 && notes.length > 0 && (
            <div className="lt-hint">Click a note to open it.</div>
          )}

          <div className="lt-editors">
            {openNotes.map(note => (
              <NoteEditor
                key={note.id}
                note={note}
                onUpdate={updateNote}
                onClose={closeNote}
                onFontSize={updateFontSize}
              />
            ))}
          </div>

          {notes.length > 0 && (
            <div className="lt-list">
              {closedNotes.length > 0 && (
                <div className="lt-list-label">Notes</div>
              )}
              {closedNotes.map(note => (
                <div key={note.id} className="lt-list-item">
                  <button
                    className="lt-list-open"
                    onClick={() => openNote(note.id)}
                    disabled={openIds.length >= MAX_OPEN}
                    title={openIds.length >= MAX_OPEN ? 'Close a note to open another' : 'Open'}
                  >
                    <span className="lt-list-date-primary">{formatDate(note.createdAt || note.updatedAt)}</span>
                    {getSnippet(note.content) && (
                      <span className="lt-list-snippet">{getSnippet(note.content)}</span>
                    )}
                  </button>
                  <button className="lt-list-delete" onClick={() => trashNote(note.id)} title="Move to trash">
                    ×
                  </button>
                </div>
              ))}
            </div>
          )}

          {trash.length > 0 && (
            <div className="lt-trash-section">
              <button className="lt-trash-toggle" onClick={() => setTrashOpen(o => !o)}>
                <span>{trashOpen ? '▾' : '▸'}</span>
                <span>Trash</span>
                <span className="lt-trash-count">{trash.length}</span>
              </button>
              {trashOpen && (
                <div className="lt-trash-list">
                  {trash.map(note => (
                    <div key={note.id} className="lt-trash-item">
                      <div className="lt-trash-info">
                        <span className="lt-trash-date">{formatDate(note.deletedAt)}</span>
                        {getSnippet(note.content) && (
                          <span className="lt-list-snippet">{getSnippet(note.content)}</span>
                        )}
                      </div>
                      <div className="lt-trash-actions">
                        <button className="lt-trash-restore" onClick={() => restoreNote(note.id)} title="Restore">↩</button>
                        <button className="lt-trash-delete" onClick={() => deleteForever(note.id)} title="Delete forever">×</button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
