import React, { useState, useRef, useEffect } from 'react';
import { useSortable } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { asSubtaskList, newSubtaskId } from '../utils/arrays';
import { isCollapsed, saveCollapsed } from '../utils/collapsedSubtasks';
import { useAuth } from '../context/AuthContext';
import { startRoutine } from '../routines';
import SubtaskEditor from './SubtaskEditor';
import './TaskItem.css';

// The task's hat, shown in the row and changeable from it. Hovering the pill
// opens the list of hats (a short delay so brushing past doesn't flash it); one
// click picks. Touch screens have no hover, so a tap opens it instead. Moving to
// the list is allowed a moment's grace so the pointer can travel from the pill.
const HAT_OPEN_DELAY = 140;   // ms
const HAT_CLOSE_DELAY = 220;  // ms
const ARCHIVE_DELAY = 700;    // ms a ticked subtask stays before it's archived

function HatSwitcher({ hats, hatId, onChange }) {
  const [open, setOpen] = useState(false);
  const timer = useRef(null);
  const wrapRef = useRef(null);
  const current = hats.find((h) => h.id === hatId) || null;

  const canHover = typeof window !== 'undefined' && window.matchMedia
    && window.matchMedia('(hover: hover) and (pointer: fine)').matches;

  const later = (fn, ms) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(fn, ms);
  };
  useEffect(() => () => clearTimeout(timer.current), []);

  // Close on a click anywhere else, or Escape.
  useEffect(() => {
    if (!open) return undefined;
    const onDoc = (e) => { if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false); };
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const pick = (id) => {
    setOpen(false);
    if (id !== hatId) onChange(id);
  };

  return (
    <span
      className="hat-switch"
      ref={wrapRef}
      onMouseEnter={canHover ? () => later(() => setOpen(true), HAT_OPEN_DELAY) : undefined}
      onMouseLeave={canHover ? () => later(() => setOpen(false), HAT_CLOSE_DELAY) : undefined}
      onPointerDown={(e) => e.stopPropagation()}
    >
      <button
        type="button"
        className={`hat-switch__pill${current ? '' : ' hat-switch__pill--none'}`}
        style={current?.color ? { '--hat': current.color } : undefined}
        onClick={(e) => { e.stopPropagation(); setOpen((v) => !v); }}
        aria-haspopup="menu"
        aria-expanded={open}
        title={current ? `Hat: ${current.name} — change` : 'Choose a hat'}
      >
        {current ? (
          <>
            <span className="hat-switch__emoji" aria-hidden="true">{current.emoji}</span>
            <span className="hat-switch__name">{current.name}</span>
          </>
        ) : '＋ hat'}
      </button>
      {open && (
        <span className="hat-switch__menu" role="menu" aria-label="Move to hat">
          {hats.map((h) => (
            <button
              key={h.id}
              type="button"
              role="menuitemradio"
              aria-checked={h.id === hatId}
              className={`hat-switch__opt${h.id === hatId ? ' hat-switch__opt--on' : ''}`}
              style={{ '--hat': h.color || '#f97316' }}
              onClick={(e) => { e.stopPropagation(); pick(h.id); }}
            >
              <span className="hat-switch__emoji" aria-hidden="true">{h.emoji}</span>
              <span className="hat-switch__name">{h.name}</span>
              {h.id === hatId && <span className="hat-switch__tick" aria-hidden="true">✓</span>}
            </button>
          ))}
        </span>
      )}
    </span>
  );
}

const editFields = (task) => ({
  description: task.description,
  category: task.category || '',
  priority: task.priority || '',
  recurring: task.recurring || '',
  due: task.due || '',
  hat_id: task.hat_id ?? null,
  subtasks: asSubtaskList(task.subtasks),
  notes: task.notes || '',
});

// Mounted when editing starts, so it always opens on the task as it is now, and
// saves only what was changed: a subtask ticked or added since the list loaded
// (here or by a coach) is never put back to how it was.
function TaskEditForm({ task, hats, tier, onSave, onCancel }) {
  const [editData, setEditData] = useState(() => editFields(task));
  const original = useRef(editData);

  const handleSave = () => {
    const next = { ...editData, subtasks: asSubtaskList(editData.subtasks) };
    const changes = {};
    Object.keys(next).forEach((k) => {
      if (JSON.stringify(next[k]) !== JSON.stringify(original.current[k])) changes[k] = next[k];
    });
    if (Object.keys(changes).length) onSave(changes);
    else onCancel();
  };

  return (
    <div className="task-item editing">
      <div className="task-edit-form">
        <div className="edit-section">
          <label className="edit-label">Description</label>
          <input
            type="text"
            value={editData.description}
            onChange={(e) => setEditData({ ...editData, description: e.target.value })}
            className="edit-input"
            placeholder="Task description"
            autoFocus
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleSave();
              else if (e.key === 'Escape') onCancel();
            }}
          />
        </div>

        <div className="edit-section">
          <label className="edit-label">Details</label>
          <div className="edit-fields">
            <div className="edit-field-group">
              <label className="edit-field-label">Category</label>
              <input
                type="text"
                value={editData.category}
                onChange={(e) => setEditData({ ...editData, category: e.target.value })}
                className="edit-field"
                placeholder="e.g. work"
                onKeyDown={(e) => { if (e.key === 'Enter') handleSave(); }}
              />
            </div>
            <div className="edit-field-group">
              <label className="edit-field-label">Priority</label>
              <select
                value={editData.priority}
                onChange={(e) => setEditData({ ...editData, priority: e.target.value })}
                className="edit-field"
              >
                <option value="">None</option>
                <option value="urgent">Urgent</option>
                <option value="today">Today</option>
                <option value="tomorrow">Tomorrow</option>
                <option value="later">Later</option>
              </select>
            </div>
            <div className="edit-field-group">
              <label className="edit-field-label">Recurring</label>
              <select
                value={editData.recurring}
                onChange={(e) => setEditData({ ...editData, recurring: e.target.value })}
                className="edit-field"
              >
                <option value="">None</option>
                <option value="daily">Daily</option>
                <option value="weekly">Weekly</option>
                <option value="monthly">Monthly</option>
              </select>
            </div>
            <div className="edit-field-group">
              <label className="edit-field-label">Due Date</label>
              <input
                type="text"
                value={editData.due}
                onChange={(e) => setEditData({ ...editData, due: e.target.value })}
                className="edit-field"
                placeholder="tomorrow, next Friday…"
                onKeyDown={(e) => { if (e.key === 'Enter') handleSave(); }}
              />
            </div>
            {hats && hats.length > 0 && (
              <div className="edit-field-group">
                <label className="edit-field-label">Hat</label>
                <select
                  className="edit-field"
                  value={editData.hat_id ?? ''}
                  onChange={(e) => setEditData({ ...editData, hat_id: e.target.value ? Number(e.target.value) : null })}
                >
                  <option value="">No Hat</option>
                  {hats.map(h => (
                    <option key={h.id} value={h.id}>{h.emoji} {h.name}</option>
                  ))}
                </select>
              </div>
            )}
          </div>
        </div>

        {/* Subtasks editor */}
        <div className="edit-section">
          <label className="edit-label">Subtasks</label>
          <SubtaskEditor
            subtasks={editData.subtasks}
            onChange={(fn) => setEditData((d) => ({ ...d, subtasks: fn(d.subtasks) }))}
          />
        </div>

        {/* Notes (premium only) */}
        {tier === 'premium' ? (
          <div className="edit-section">
            <label className="edit-label">Notes</label>
            <textarea
              className="edit-notes-textarea"
              value={editData.notes}
              onChange={(e) => setEditData({ ...editData, notes: e.target.value })}
              placeholder="Add detailed notes, links, context…"
              rows={4}
            />
          </div>
        ) : (
          <div className="edit-section edit-notes-upgrade">
            <span className="edit-label">Notes</span>
            <span className="edit-notes-upgrade-text">Premium feature — upgrade to add rich notes to tasks</span>
          </div>
        )}

        <div className="edit-actions">
          <span className="edit-hint">Enter to save · Esc to cancel</span>
          <button onClick={onCancel} className="btn-cancel">Cancel</button>
          <button onClick={handleSave} className="btn-save">Save</button>
        </div>
      </div>
    </div>
  );
}

const TaskItem = ({
  id,
  task,
  taskId,
  isEditing,
  onEdit,
  onCancelEdit,
  onUpdate,
  onDelete,
  onMarkDone,
  onUnmarkDone,
  onCategoryClick,
  onPinPomodoro,
  viewMode,
  hats,
  selectMode,
  selected,
  onToggleSelect,
}) => {
  const { user, subscription } = useAuth();
  const tier = subscription?.tier || user?.tier || 'free';
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id: id || `task-${taskId}` });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
  };

  const [notesExpanded, setNotesExpanded] = useState(false);

  // Local subtask state for view-mode toggling (without a full save)
  const [localSubtasks, setLocalSubtasks] = useState(() => asSubtaskList(task.subtasks));
  const [addingSubtask, setAddingSubtask] = useState(false);
  const [newSubtaskText, setNewSubtaskText] = useState('');
  const [collapsed, setCollapsed] = useState(() => isCollapsed(taskId));
  const [showArchived, setShowArchived] = useState(false);
  // Just ticked: stays in place, crossed out, for a moment before it moves to
  // the archive, so it's clear what happened and the next row doesn't jump
  // under the pointer.
  const [leaving, setLeaving] = useState(() => new Set());
  const leaveTimers = useRef([]);
  useEffect(() => () => leaveTimers.current.forEach(clearTimeout), []);

  const setSubtasksCollapsed = (value) => {
    setCollapsed(value);
    saveCollapsed(taskId, value);
  };

  // Inline due-date editing straight from the list row (no full edit mode).
  const [dueEditing, setDueEditing] = useState(false);
  const dueInputRef = useRef(null);
  const commitDue = (value) => {
    setDueEditing(false);
    const v = (value || '').trim();
    if (v !== (task.due || '')) onUpdate({ due: v });
  };
  const dueEditable = viewMode === 'active' && !selectMode;

  // A bare date input only takes focus when clicked — the calendar itself sits
  // behind a tiny icon. Pop it open so one tap on the badge is enough.
  const openPicker = (el) => {
    try { el?.showPicker?.(); } catch { /* unsupported / not user-activated */ }
  };
  useEffect(() => {
    if (dueEditing) openPicker(dueInputRef.current);
  }, [dueEditing]);

  // Sync local subtasks if task prop changes
  React.useEffect(() => {
    setLocalSubtasks(asSubtaskList(task.subtasks));
  }, [task.subtasks]);

  const getPriorityClass = (priority) => ({
    urgent: 'priority-urgent',
    today: 'priority-today',
    tomorrow: 'priority-tomorrow',
    later: 'priority-later',
  }[priority] || '');

  const formatDate = (dateString) => {
    if (!dateString) return '';
    const date = new Date(dateString + 'T00:00:00');
    // Older tasks can hold words that were never understood as a date.
    if (Number.isNaN(date.getTime())) return dateString;
    return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  };

  const isOverdue = () => {
    if (!task.due) return false;
    const dueDate = new Date(task.due + 'T00:00:00');
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    return dueDate < today;
  };

  // ---- Subtask helpers ----
  const toggleSubtaskInView = (stId) => {
    const wasDone = localSubtasks.find((s) => s.id === stId)?.done;
    setLeaving((prev) => {
      const next = new Set(prev);
      if (wasDone) next.delete(stId); else next.add(stId);
      return next;
    });
    if (!wasDone) {
      leaveTimers.current.push(setTimeout(() => setLeaving((prev) => {
        const next = new Set(prev);
        next.delete(stId);
        return next;
      }), ARCHIVE_DELAY));
    }
    const updated = localSubtasks.map((s) => s.id === stId ? { ...s, done: !s.done } : s);
    setLocalSubtasks(updated);
    onUpdate({ subtasks: updated });
  };

  const addSubtaskInView = () => {
    if (!newSubtaskText.trim()) return;
    const updated = [...localSubtasks, { id: newSubtaskId(), text: newSubtaskText.trim(), done: false }];
    setLocalSubtasks(updated);
    setNewSubtaskText('');
    setAddingSubtask(false);
    onUpdate({ subtasks: updated });
  };

  if (isEditing) {
    return <TaskEditForm task={task} hats={hats} tier={tier} onSave={onUpdate} onCancel={onCancelEdit} />;
  }

  // ---- View mode ----
  const doneCount = localSubtasks.filter((s) => s.done).length;
  const totalCount = localSubtasks.length;
  const progress = totalCount > 0 ? (doneCount / totalCount) * 100 : 0;
  // A finished task is itself the archive, so it shows its whole checklist.
  const archives = viewMode === 'active';
  const shownSubtasks = archives
    ? localSubtasks.filter((s) => !s.done || leaving.has(s.id)) : localSubtasks;
  const archivedSubtasks = archives
    ? localSubtasks.filter((s) => s.done && !leaving.has(s.id)) : [];
  const canTick = viewMode === 'active' && !selectMode;
  const subtaskRow = (st) => (
    <label key={st.id} className={`subtask-item ${st.done ? 'done' : ''}`}>
      <input
        type="checkbox"
        checked={st.done}
        onChange={() => canTick && toggleSubtaskInView(st.id)}
        onClick={(e) => e.stopPropagation()}
        disabled={!canTick}
      />
      <span className="subtask-text">{st.text}</span>
    </label>
  );

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={`task-item ${getPriorityClass(task.priority)} ${isOverdue() ? 'overdue' : ''} ${isDragging ? 'dragging' : ''} ${selectMode && selected ? 'bulk-selected' : ''}`}
      onDoubleClick={() => {
        if (viewMode === 'active' && !selectMode) onEdit();
      }}
      onClick={() => {
        if (selectMode && onToggleSelect) onToggleSelect();
      }}
    >
      <div className="task-content">
        {viewMode === 'active' && selectMode && (
          <input
            type="checkbox"
            className="task-select-box"
            checked={Boolean(selected)}
            onChange={() => onToggleSelect && onToggleSelect()}
            onClick={(e) => e.stopPropagation()}
            aria-label={`Select "${task.description}"`}
          />
        )}
        {viewMode === 'active' && !selectMode && (
          <div className="drag-handle" {...attributes} {...listeners}>
            <span className="drag-icon">⠿</span>
          </div>
        )}

        {viewMode === 'active' && !selectMode && (
          <button
            className="task-done-circle"
            onClick={(e) => { e.stopPropagation(); onMarkDone(); }}
            title="Mark done"
          />
        )}

        <div className="task-main">
          <div className="task-description">{task.description}</div>

          <div className="task-meta">
            {viewMode === 'active' && !selectMode && Array.isArray(hats) && hats.length > 0 && (
              <HatSwitcher
                hats={hats}
                hatId={task.hat_id ?? null}
                onChange={(id) => onUpdate({ hat_id: id })}
              />
            )}
            {task.category && (
              <span
                className="task-category clickable-category"
                onDoubleClick={(e) => {
                  e.stopPropagation();
                  if (onCategoryClick && viewMode === 'active' && !selectMode) onCategoryClick(task.category);
                }}
                title="Double-click to filter by category"
              >
                {task.category}
              </span>
            )}
            {task.priority && (
              <span className={`task-priority ${getPriorityClass(task.priority)}`}>
                {task.priority}
              </span>
            )}
            {task.recurring && (
              <span className="task-recurring">↺ {task.recurring}</span>
            )}
            {task.milestone_id != null && (
              <span className="task-goal-pill" title="Works toward a goal milestone">🎯</span>
            )}
            {dueEditing ? (
              <input
                type="date"
                className="task-due-input"
                defaultValue={task.due || ''}
                autoFocus
                ref={dueInputRef}
                onClick={(e) => { e.stopPropagation(); openPicker(e.currentTarget); }}
                onPointerDown={(e) => e.stopPropagation()}
                onChange={(e) => commitDue(e.target.value)}
                onBlur={(e) => commitDue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') commitDue(e.target.value);
                  if (e.key === 'Escape') setDueEditing(false);
                }}
              />
            ) : task.due ? (
              <span
                className={`task-due ${isOverdue() ? 'overdue' : ''} ${dueEditable ? 'editable' : ''}`}
                onClick={dueEditable ? (e) => { e.stopPropagation(); setDueEditing(true); } : undefined}
                onPointerDown={dueEditable ? (e) => e.stopPropagation() : undefined}
                title={dueEditable ? 'Click to change the due date' : undefined}
                role={dueEditable ? 'button' : undefined}
              >
                {isOverdue() ? '⚠ ' : ''}
                {formatDate(task.due)}
              </span>
            ) : dueEditable ? (
              <button
                type="button"
                className="task-due-add"
                onClick={(e) => { e.stopPropagation(); setDueEditing(true); }}
                onPointerDown={(e) => e.stopPropagation()}
                title="Add a due date"
              >＋ due</button>
            ) : null}
            {totalCount > 0 && (
              <button
                type="button"
                className="subtask-progress-pill"
                aria-expanded={!collapsed}
                onClick={(e) => { e.stopPropagation(); setSubtasksCollapsed(!collapsed); }}
                onDoubleClick={(e) => e.stopPropagation()}
                title={collapsed ? 'Show subtasks' : 'Hide subtasks'}
              >
                <span aria-hidden="true">{collapsed ? '▸' : '▾'}</span>
                {' '}{doneCount}/{totalCount} subtasks
              </button>
            )}
            {tier === 'premium' && task.pomodoro_count > 0 && (
              <span className="task-pomodoro-pill" title="Focus sessions logged">
                🍅 ×{task.pomodoro_count}
              </span>
            )}
            {task.notes && (
              <button
                className="task-notes-pill"
                onClick={(e) => { e.stopPropagation(); setNotesExpanded(x => !x); }}
                title={notesExpanded ? 'Hide notes' : 'Show notes'}
              >
                📝
              </button>
            )}
          </div>

          {/* Notes preview */}
          {task.notes && notesExpanded && (
            <div className="task-notes-preview">
              {task.notes}
            </div>
          )}

          {/* Subtask checklist */}
          {totalCount > 0 && !collapsed && (
            <div className="subtask-list" onDoubleClick={(e) => e.stopPropagation()}>
              {totalCount > 1 && (
                <div className="subtask-progress-bar">
                  <div className="subtask-progress-fill" style={{ width: `${progress}%` }} />
                </div>
              )}
              {shownSubtasks.map(subtaskRow)}
              {archivedSubtasks.length > 0 && (
                <>
                  <button
                    type="button"
                    className="subtask-archive-toggle"
                    aria-expanded={showArchived}
                    onClick={(e) => { e.stopPropagation(); setShowArchived((v) => !v); }}
                  >
                    <span aria-hidden="true">{showArchived ? '▾' : '▸'}</span> Archived subtasks ({archivedSubtasks.length})
                  </button>
                  {showArchived && archivedSubtasks.map(subtaskRow)}
                </>
              )}
            </div>
          )}

          {/* Inline add-subtask (active mode only) */}
          {viewMode === 'active' && addingSubtask && (
            <div className="subtask-add-row" onClick={(e) => e.stopPropagation()}>
              <input
                className="subtask-add-input"
                autoFocus
                value={newSubtaskText}
                onChange={(e) => setNewSubtaskText(e.target.value)}
                placeholder="Subtask…"
                onKeyDown={(e) => {
                  if (e.key === 'Enter') addSubtaskInView();
                  if (e.key === 'Escape') { setAddingSubtask(false); setNewSubtaskText(''); }
                }}
              />
              <button className="subtask-add-confirm" onClick={addSubtaskInView}>✓</button>
              <button className="subtask-add-cancel" onClick={() => { setAddingSubtask(false); setNewSubtaskText(''); }}>✕</button>
            </div>
          )}
        </div>

        {viewMode === 'active' && !selectMode && (
          <div className="task-actions">
            {(tier === 'pro' || tier === 'premium') && onPinPomodoro && (
              <button
                className="btn-pomodoro"
                onClick={(e) => { e.stopPropagation(); onPinPomodoro(task); }}
                title="Focus with Pomodoro"
              >🍅</button>
            )}
            <button
              className="btn-stuck"
              onClick={(e) => { e.stopPropagation(); startRoutine('stuck', task); }}
              title="I'm stuck: talk it through with the Action Coach"
              aria-label={`I'm stuck on "${task.description}"`}
            >⚡<span className="btn-stuck__label">Stuck</span></button>
            <button
              className="btn-subtask"
              onClick={(e) => { e.stopPropagation(); setSubtasksCollapsed(false); setAddingSubtask(true); }}
              title="Add subtask"
            >+</button>
            <button onClick={(e) => { e.stopPropagation(); onDelete(); }} className="btn-delete" title="Delete">✕</button>
          </div>
        )}
        {viewMode === 'done' && onUnmarkDone && (
          <div className="task-actions">
            <button onClick={(e) => { e.stopPropagation(); onUnmarkDone(); }} className="btn-restore" title="Move back to active">↩</button>
          </div>
        )}
      </div>
    </div>
  );
};

export default TaskItem;
