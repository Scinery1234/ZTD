import React, { useState, useRef, useEffect } from 'react';
import { api } from '../api';
import './HatBar.css';

const HAT_COLORS = [
  '#f97316', '#d97706', '#fbbf24', '#eab308',
  '#4facfe', '#43e97b', '#fa709a', '#fee140',
  '#ef4444', '#22c55e', '#3b82f6', '#8b5cf6',
];

const HAT_EMOJIS = ['🎩', '💼', '🏠', '❤️', '🎓', '💪', '🌿', '🎨', '🚀', '🧘', '🤝', '⭐'];

function EmojiColorPicker({ emoji, color, onEmojiChange, onColorChange }) {
  return (
    <div className="hat-picker">
      <div className="hat-emoji-grid">
        {HAT_EMOJIS.map((e) => (
          <button
            key={e}
            className={`hat-emoji-btn ${emoji === e ? 'selected' : ''}`}
            onClick={() => onEmojiChange(e)}
            type="button"
          >
            {e}
          </button>
        ))}
      </div>
      <div className="hat-color-grid">
        {HAT_COLORS.map((c) => (
          <button
            key={c}
            className={`hat-color-btn ${color === c ? 'selected' : ''}`}
            style={{ background: c }}
            onClick={() => onColorChange(c)}
            type="button"
          />
        ))}
      </div>
    </div>
  );
}

function HatBar({ hats, selectedHatIds, onToggleHat, onHatsChange, onHatDeleted }) {
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState('');
  const [newEmoji, setNewEmoji] = useState('🎩');
  const [newColor, setNewColor] = useState('#f97316');
  const [editingId, setEditingId] = useState(null);
  const [editName, setEditName] = useState('');
  const [editEmoji, setEditEmoji] = useState('🎩');
  const [editColor, setEditColor] = useState('#f97316');
  const [showPickerFor, setShowPickerFor] = useState(null); // 'new' | hat_id
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const inputRef = useRef(null);
  const editInputRef = useRef(null);

  useEffect(() => {
    if (adding && inputRef.current) inputRef.current.focus();
  }, [adding]);

  useEffect(() => {
    if (editingId && editInputRef.current) editInputRef.current.focus();
  }, [editingId]);

  // Run one change to the hats, saying so if it didn't work: without this a
  // refused delete looked like a button that does nothing.
  const run = async (what, fn) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (err) {
      setError(`Couldn't ${what}: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  const stopEditing = () => {
    setEditingId(null);
    setShowPickerFor(null);
    setError('');
  };

  const handleCreate = () => {
    if (!newName.trim()) return;
    run('add the hat', async () => {
      const hat = await api.createHat({ name: newName.trim(), emoji: newEmoji, color: newColor });
      onHatsChange([...hats, hat]);
      setAdding(false);
      setNewName('');
      setNewEmoji('🎩');
      setNewColor('#f97316');
      setShowPickerFor(null);
      onToggleHat(hat.id);
    });
  };

  const handleUpdate = (id) => run('save the hat', async () => {
    const hat = await api.updateHat(id, { name: editName, emoji: editEmoji, color: editColor });
    onHatsChange(hats.map((h) => (h.id === id ? hat : h)));
    stopEditing();
  });

  const handleDelete = (hat) => {
    if (!window.confirm(`Delete the hat "${hat.name}"? Its tasks and goals are kept, without a hat.`)) return;
    run('delete the hat', async () => {
      await api.deleteHat(hat.id);
      stopEditing();
      onHatDeleted(hat.id);
    });
  };

  const startEdit = (hat) => {
    setEditingId(hat.id);
    setEditName(hat.name);
    setEditEmoji(hat.emoji);
    setEditColor(hat.color);
    setAdding(false);
    setError('');
  };

  return (
    <div className="hat-bar">
      {/* All tasks pill */}
      <button
        className={`hat-pill all-pill ${selectedHatIds.size === 0 ? 'active' : ''}`}
        onClick={() => onToggleHat(null)}
      >
        <span className="hat-pill-emoji">🌐</span>
        <span className="hat-pill-name">All</span>
      </button>

      {/* Hat pills */}
      {hats.map((hat) =>
        editingId === hat.id ? (
          <div key={hat.id} className="hat-edit-inline">
            <button
              className="hat-emoji-trigger"
              style={{ background: editColor + '33', borderColor: editColor + '55' }}
              onClick={() => setShowPickerFor(showPickerFor === hat.id ? null : hat.id)}
              type="button"
            >
              {editEmoji}
            </button>
            {showPickerFor === hat.id && (
              <div className="hat-picker-popup">
                <EmojiColorPicker
                  emoji={editEmoji}
                  color={editColor}
                  onEmojiChange={setEditEmoji}
                  onColorChange={setEditColor}
                />
              </div>
            )}
            <input
              ref={editInputRef}
              className="hat-edit-input"
              value={editName}
              onChange={(e) => setEditName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleUpdate(hat.id);
                if (e.key === 'Escape') stopEditing();
              }}
              style={{ borderColor: editColor + '88' }}
            />
            <button className="hat-save-btn" onClick={() => handleUpdate(hat.id)} disabled={busy} title="Save" aria-label="Save hat">✓</button>
            <button className="hat-cancel-btn" onClick={stopEditing} title="Cancel" aria-label="Cancel">✕</button>
            <button className="hat-delete-btn" onClick={() => handleDelete(hat)} disabled={busy} title="Delete hat" aria-label={`Delete hat ${hat.name}`}>🗑</button>
          </div>
        ) : (
          <React.Fragment key={hat.id}>
          <button
            className={`hat-pill ${selectedHatIds.has(hat.id) ? 'active' : ''}`}
            style={selectedHatIds.has(hat.id)
              ? { background: hat.color + '22', borderColor: hat.color + '66', boxShadow: `inset 0 -3px 0 ${hat.color}` }
              : { boxShadow: `inset 0 -3px 0 ${hat.color}55` }}
            onClick={() => onToggleHat(hat.id)}
            onDoubleClick={() => startEdit(hat)}
            title="Double-click to rename or delete"
          >
            <span className="hat-pill-emoji">{hat.emoji}</span>
            <span className="hat-pill-name">{hat.name}</span>
          </button>
          {/* A phone has no double-click to discover: picking a hat shows its Edit. */}
          {selectedHatIds.size === 1 && selectedHatIds.has(hat.id) && (
            <button type="button" className="hat-add-btn" onClick={() => startEdit(hat)}
              title="Rename or delete" aria-label={`Edit hat ${hat.name}`}>
              Edit
            </button>
          )}
          </React.Fragment>
        )
      )}

      {/* Add new hat */}
      {adding ? (
        <div className="hat-edit-inline">
          <button
            className="hat-emoji-trigger"
            style={{ background: newColor + '33', borderColor: newColor + '55' }}
            onClick={() => setShowPickerFor(showPickerFor === 'new' ? null : 'new')}
            type="button"
          >
            {newEmoji}
          </button>
          {showPickerFor === 'new' && (
            <div className="hat-picker-popup">
              <EmojiColorPicker
                emoji={newEmoji}
                color={newColor}
                onEmojiChange={setNewEmoji}
                onColorChange={setNewColor}
              />
            </div>
          )}
          <input
            ref={inputRef}
            className="hat-edit-input"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Hat name…"
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleCreate();
              if (e.key === 'Escape') { setAdding(false); setShowPickerFor(null); }
            }}
            style={{ borderColor: newColor + '88' }}
          />
          <button className="hat-save-btn" onClick={handleCreate} disabled={busy}>✓</button>
          <button className="hat-cancel-btn" onClick={() => { setAdding(false); setShowPickerFor(null); }}>✕</button>
        </div>
      ) : (
        <button className="hat-add-btn" onClick={() => setAdding(true)} title="New hat">
          + Hat
        </button>
      )}
      {error && <div className="hat-error" role="alert">{error}</div>}
    </div>
  );
}

export default HatBar;
