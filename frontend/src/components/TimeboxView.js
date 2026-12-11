import React, { useState, useRef, useEffect, useCallback } from 'react';
import { DndContext, closestCenter, PointerSensor, useSensor, useSensors } from '@dnd-kit/core';
import { useSortable, SortableContext, verticalListSortingStrategy, arrayMove } from '@dnd-kit/sortable';
import { CSS as DndCSS } from '@dnd-kit/utilities';
import { asSubtaskList } from '../utils/arrays';
import { api } from '../api';
import './TimeboxView.css';

// Sensor that won't activate when the user clicks inside an input/button
class SmartPointerSensor extends PointerSensor {
  static activators = [
    {
      eventName: 'onPointerDown',
      handler: ({ nativeEvent: event }) => {
        const tag = event.target?.tagName;
        if (!event.isPrimary || event.button !== 0 ||
            tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'BUTTON' || tag === 'SELECT') {
          return false;
        }
        return true;
      },
    },
  ];
}

// ── Constants ───────────────────────────────────────────────────────────────
const PX_PER_HOUR = 64;
const PX_PER_MIN = PX_PER_HOUR / 60;
const OVERFLOW_HOURS = 5; // hours of next-day shown at bottom of grid
const GRID_HOURS = 24 + OVERFLOW_HOURS;
const GRID_HEIGHT = GRID_HOURS * PX_PER_HOUR;
const MAX_GRID_MINS = GRID_HOURS * 60; // 1740
const SNAP = 15; // minutes
const LONG_PRESS_MS = 300; // ms before a touch-hold becomes a drag
const UNDO_DEPTH = 20;     // scheduling changes kept on the timebox undo stack
const TOUCH_SLOP = 14; // px of finger jitter tolerated during the hold
const AUTOSCROLL_ZONE = 56; // px from a grid edge that triggers auto-scroll while dragging
const AUTOSCROLL_MAX = 16; // max px scrolled per frame

// ── Helpers ──────────────────────────────────────────────────────────────────
function parseMinutes(hhmm) {
  if (!hhmm) return 0;
  const [h, m] = hhmm.split(':').map(Number);
  return h * 60 + m;
}

function formatTime(totalMinutes) {
  const clamped = Math.max(0, Math.min(1439, totalMinutes));
  const h = Math.floor(clamped / 60);
  const m = clamped % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

// Like formatTime but allows hours > 23 (for window-end in extended zone)
function formatExtendedTime(totalMinutes) {
  const mins = Math.max(0, totalMinutes);
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

function timeToY(hhmm) {
  return parseMinutes(hhmm) * PX_PER_MIN;
}

function yToMinutes(y, snap = SNAP) {
  return Math.round(y / PX_PER_MIN / snap) * snap;
}

function snapMinutes(mins, snap = SNAP) {
  return Math.round(mins / snap) * snap;
}

function addDays(dateStr, n) {
  const d = new Date(dateStr + 'T00:00:00');
  d.setDate(d.getDate() + n);
  return toLocalDateStr(d);
}

// Grid position (in minutes, 0–1740) for a task on a given column date.
// Tasks on the next calendar day (00:00–05:00) appear in the extended area (1440–1740).
function taskGridMinutes(task, date) {
  const mins = parseMinutes(task.scheduled_time);
  if (task.scheduled_date && task.scheduled_date !== date && mins < OVERFLOW_HOURS * 60) {
    return mins + 1440;
  }
  return mins;
}

// Convert a grid minute position to the correct scheduled_time + scheduled_date for storage.
function gridMinsToSchedule(gridMins, date) {
  if (gridMins >= 1440) {
    return { scheduled_time: formatTime(gridMins - 1440), scheduled_date: addDays(date, 1) };
  }
  return { scheduled_time: formatTime(gridMins), scheduled_date: date };
}

// Human-readable time for grid positions that may exceed midnight
function formatGridTime(gridMins) {
  if (gridMins >= 1440) return formatTime(gridMins - 1440) + ' +1';
  return formatTime(gridMins);
}

function getRelativeY(e, el) {
  const rect = el.getBoundingClientRect();
  return e.clientY - rect.top + el.scrollTop;
}

function getPointerY(e) {
  if (e.touches && e.touches.length) return e.touches[0].clientY;
  if (e.changedTouches && e.changedTouches.length) return e.changedTouches[0].clientY;
  return e.clientY;
}

function getPointerX(e) {
  if (e.touches && e.touches.length) return e.touches[0].clientX;
  if (e.changedTouches && e.changedTouches.length) return e.changedTouches[0].clientX;
  return e.clientX;
}

// Signed px/frame to scroll a container whose edge the pointer is near (0 = not near an edge)
function edgeScrollSpeed(clientY, rect) {
  if (clientY < rect.top + AUTOSCROLL_ZONE) {
    const f = Math.min(1, (rect.top + AUTOSCROLL_ZONE - clientY) / AUTOSCROLL_ZONE);
    return -Math.ceil(f * AUTOSCROLL_MAX);
  }
  if (clientY > rect.bottom - AUTOSCROLL_ZONE) {
    const f = Math.min(1, (clientY - (rect.bottom - AUTOSCROLL_ZONE)) / AUTOSCROLL_ZONE);
    return Math.ceil(f * AUTOSCROLL_MAX);
  }
  return 0;
}

// Whether a task is placed on a specific day's grid (not stale from another day)
function isOnDaysGrid(task, date) {
  if (!task.scheduled_time) return false;
  const nextDay = addDays(date, 1);
  if (task.scheduled_date === date) return true;
  if (!task.scheduled_date && task.due === date) return true;
  if (task.scheduled_date === nextDay && parseMinutes(task.scheduled_time) < OVERFLOW_HOURS * 60) return true;
  return false;
}

// Advance cursor past blocked slots in grid minutes (0–1740) — used by auto-schedule
function advancePastBlockedGrid(cursor, dur, blocked) {
  let c = cursor;
  let changed = true;
  while (changed) {
    changed = false;
    for (const b of blocked) {
      if (c < b.end && c + dur > b.start) { c = b.end; changed = true; }
    }
  }
  return c;
}

// Hop: find nearest free slot (before or after) in grid minutes.

// Push: insert dragged task at desiredStart and cascade-shift overlapping tasks forward.
// otherTasks: [{id, origStart, dur, locked}] — original positions at drag start.
// Returns {[id]: newGridStart} for all otherTasks, or null if a locked task is in the way
// or a pushed task would exceed windowEnd.
function computePushLayout(desiredStart, duration, otherTasks, windowEnd) {
  const sorted = [...otherTasks].sort((a, b) => a.origStart - b.origStart);
  const result = {};
  let cursor = desiredStart + duration;
  for (const t of sorted) {
    if (t.origStart + t.dur <= desiredStart) {
      result[t.id] = t.origStart; // ends before drop point — no conflict
    } else if (t.origStart < cursor) {
      if (t.locked) return null; // can't shift a locked task
      result[t.id] = cursor;
      cursor += t.dur;
    } else {
      result[t.id] = t.origStart; // after cursor — no conflict
    }
  }
  // Reject if any pushed task exceeds the window
  for (const t of sorted) {
    if (result[t.id] !== t.origStart && result[t.id] + t.dur > windowEnd) return null;
  }
  return result;
}

function formatDateLabel(dateStr) {
  const d = new Date(dateStr + 'T00:00:00');
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const diff = Math.floor((d - today) / 86400000);
  const dayName = d.toLocaleDateString('en-US', { weekday: 'short' });
  const label = d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  if (diff === 0) return `Today — ${label}`;
  if (diff === 1) return `Tomorrow — ${label}`;
  return `${dayName} — ${label}`;
}

function toLocalDateStr(d) {
  const y = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${mo}-${day}`;
}

function getWeekDates(startOffset = 0) {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(today);
    d.setDate(today.getDate() + startOffset + i);
    return toLocalDateStr(d);
  });
}

function useNowMinutes() {
  const [nowMinutes, setNowMinutes] = useState(() => {
    const n = new Date();
    return n.getHours() * 60 + n.getMinutes();
  });
  useEffect(() => {
    const interval = setInterval(() => {
      const n = new Date();
      setNowMinutes(n.getHours() * 60 + n.getMinutes());
    }, 60000);
    return () => clearInterval(interval);
  }, []);
  return nowMinutes;
}

// ── localStorage helpers ──────────────────────────────────────────────────────
function loadDayWindows() {
  try { return JSON.parse(localStorage.getItem('mh_day_windows') || '{}'); }
  catch { return {}; }
}
function saveDayWindows(v) { localStorage.setItem('mh_day_windows', JSON.stringify(v)); }

// Blocks used to live in localStorage (device-only, one-off). They're now
// server-synced rules; this reads any legacy entries once so nothing is lost.
const LEGACY_BLOCKS_KEY = 'mh_blocked_times';

function loadLegacyBlocks() {
  try { return JSON.parse(localStorage.getItem(LEGACY_BLOCKS_KEY) || '[]'); }
  catch { return []; }
}
function clearLegacyBlocks() {
  try { localStorage.removeItem(LEGACY_BLOCKS_KEY); } catch { /* ignore */ }
}

const WEEKDAYS = [0, 1, 2, 3, 4];   // Mon–Fri (weekdayIndex maps Mon→0)

/** 0 = Monday … 6 = Sunday for a YYYY-MM-DD string (local time). */
function weekdayIndex(dateStr) {
  const d = new Date(`${dateStr}T00:00:00`);
  return (d.getDay() + 6) % 7;
}

/** Does a block rule produce an occurrence on this date? */
function blockOccursOn(block, dateStr) {
  if ((block.exceptions || []).includes(dateStr)) return false;
  const rec = block.recurrence || 'none';
  if (rec === 'none') return block.date === dateStr;

  const from = block.recur_from || block.date;
  if (from && dateStr < from) return false;
  if (block.recur_until && dateStr > block.recur_until) return false;

  if (rec === 'daily') return true;
  if (rec === 'weekdays') return WEEKDAYS.includes(weekdayIndex(dateStr));
  if (rec === 'weekly') return (block.recur_days || []).includes(weekdayIndex(dateStr));
  return false;
}

/**
 * Expand block rules into the concrete slots shown on one day. Keeps the shape
 * the grid already expects ({date, start, end, label}) and adds the rule id so
 * a slot can be renamed, skipped, or deleted as a whole series.
 */
function blocksForDate(blocks, dateStr) {
  return (blocks || [])
    .filter(b => blockOccursOn(b, dateStr))
    .map(b => ({
      id: b.id,
      date: dateStr,
      start: b.start,
      end: b.end,
      label: b.label || '',
      recurring: (b.recurrence || 'none') !== 'none',
    }));
}

// ── Calendar events (two-way sync) ───────────────────────────────────────────
// Meetings read from the user's Google Calendar / Outlook: {provider, id, date,
// start, end, title}, one piece per day. Read-only here; they block time.
function calEventsForDate(events, dateStr) {
  return (events || []).filter(e => e.date === dateStr);
}

/** Busy ranges in grid minutes (0–1740): this day, plus the next day's early
 *  hours that show in the overflow zone. */
function calBusyGrid(events, dateStr) {
  const next = addDays(dateStr, 1);
  return (events || []).flatMap(e => {
    if (e.date === dateStr) return [{ start: parseMinutes(e.start), end: parseMinutes(e.end) }];
    if (e.date === next) return [{ start: 1440 + parseMinutes(e.start), end: 1440 + parseMinutes(e.end) }];
    return [];
  });
}

function loadMit() {
  try { return JSON.parse(localStorage.getItem('mh_mit_tasks') || '[]'); }
  catch { return []; }
}
function saveMit(ids) { localStorage.setItem('mh_mit_tasks', JSON.stringify([...ids])); }

function loadDismissed(dateStr) {
  try {
    const all = JSON.parse(localStorage.getItem('mh_dismissed') || '{}');
    return new Set(all[dateStr] || []);
  } catch { return new Set(); }
}
function saveDismissed(dateStr, ids) {
  try {
    const all = JSON.parse(localStorage.getItem('mh_dismissed') || '{}');
    all[dateStr] = [...ids];
    // Prune entries older than 30 days
    const cutoff = new Date(); cutoff.setDate(cutoff.getDate() - 30);
    for (const key of Object.keys(all)) {
      if (key < toLocalDateStr(cutoff)) delete all[key];
    }
    localStorage.setItem('mh_dismissed', JSON.stringify(all));
  } catch {}
}

// ── Slot popup (shown after grid drag) ───────────────────────────────────────
function SlotPopup({ slot, date, onAddTask, onBlockTime, onCancel }) {
  const [desc, setDesc] = useState('');
  const [priority, setPriority] = useState('');
  const [repeat, setRepeat] = useState('none');   // blocks only; tasks ignore it
  const inputRef = useRef(null);

  useEffect(() => {
    setTimeout(() => inputRef.current?.focus(), 30);
  }, []);

  const duration = slot.endMin - slot.startMin;

  const handleAddTask = async () => {
    if (!desc.trim()) return;
    const { scheduled_time, scheduled_date } = gridMinsToSchedule(slot.startMin, date);
    await onAddTask({
      description: desc.trim(),
      priority,
      duration,
      scheduled_time,
      scheduled_date,
      due: scheduled_date,
    });
    onCancel();
  };

  // The typed text doubles as the blocked-slot label ("Lunch", "School run"),
  // so blocking time can be named in the same breath as creating it.
  const handleBlockTime = () => {
    onBlockTime(slot.startMin, slot.endMin, desc.trim(), repeat);
    onCancel();
  };

  // Clamp popup to viewport
  const popupTop = Math.min(slot.screenY, window.innerHeight - 220);
  const popupLeft = Math.min(slot.screenX + 12, window.innerWidth - 260);

  return (
    <>
      <div className="slot-popup-backdrop" onClick={onCancel} />
      <div className="slot-popup" style={{ top: popupTop, left: popupLeft }}>
        <div className="slot-popup-time">
          {formatGridTime(slot.startMin)} – {formatGridTime(slot.endMin)}
          <span className="slot-popup-dur">{duration}m</span>
        </div>
        <input
          ref={inputRef}
          className="slot-popup-input"
          placeholder="Task name…"
          value={desc}
          onChange={e => setDesc(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter') handleAddTask();
            if (e.key === 'Escape') onCancel();
          }}
        />
        <select
          className="slot-popup-priority"
          value={priority}
          onChange={e => setPriority(e.target.value)}
        >
          <option value="">No priority</option>
          <option value="urgent">Urgent</option>
          <option value="today">Today</option>
          <option value="tomorrow">Tomorrow</option>
          <option value="later">Later</option>
        </select>
        {/* Repeat applies to blocked time only — a task keeps its own recurrence */}
        <select
          className="slot-popup-priority"
          value={repeat}
          onChange={(e) => setRepeat(e.target.value)}
          aria-label="Repeat this block"
          title="Repeat (blocked time only)"
        >
          <option value="none">Doesn't repeat</option>
          <option value="daily">Every day</option>
          <option value="weekdays">Every weekday</option>
          <option value="weekly">Weekly on this day</option>
        </select>
        <div className="slot-popup-actions">
          <button
            className="slot-popup-btn slot-popup-btn--task"
            onClick={handleAddTask}
            disabled={!desc.trim()}
          >
            + Add Task
          </button>
          <button
            className="slot-popup-btn slot-popup-btn--block"
            onClick={handleBlockTime}
            title={desc.trim() ? `Block this time as “${desc.trim()}”`
                               : 'Block this time (type a name above to label it)'}
          >
            {repeat === 'none' ? 'Block Time' : 'Block (repeats)'}
          </button>
          <button className="slot-popup-btn slot-popup-btn--cancel" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
    </>
  );
}

// ── TaskEditModal subtask drag row ────────────────────────────────────────────
function SortableModalSubtaskRow({ st, onUpdate, onRemove, onAddNew, shouldFocus, onFocused }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: st.id });
  const inputRef = useRef(null);

  useEffect(() => {
    if (shouldFocus && inputRef.current) {
      inputRef.current.focus();
      onFocused();
    }
  }, [shouldFocus]); // eslint-disable-line

  return (
    <div
      ref={setNodeRef}
      style={{ transform: DndCSS.Transform.toString(transform), transition, opacity: isDragging ? 0.4 : 1 }}
      className="tef-subtask-row"
    >
      <span className="tef-subtask-drag" {...attributes} {...listeners}>⠿</span>
      <input
        ref={inputRef}
        className="tef-subtask-input"
        value={st.text}
        placeholder="Subtask…"
        onChange={e => onUpdate(st.id, e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter') { e.preventDefault(); onAddNew(); }
          if (e.key === 'Backspace' && st.text === '') onRemove(st.id);
        }}
      />
      <button className="tef-subtask-remove" onClick={() => onRemove(st.id)}>✕</button>
    </div>
  );
}

// ── TaskEditModal ─────────────────────────────────────────────────────────────
let _stIdCounter = Date.now();
const newStId = () => `st-${++_stIdCounter}`;

// ── Changing a meeting (opt-in) ──────────────────────────────────────────────
// Two steps: edit (time, length, name), then confirm. Nothing reaches the
// calendar until the user presses "Change in Google Calendar".
function minsBetween(start, end) { return parseMinutes(end) - parseMinutes(start); }

function MeetingEditModal({ edit, onChange, onConfirm, onClose }) {
  const { event, to, title, step, notify, error, saving } = edit;
  const source = event.provider === 'google' ? 'Google Calendar' : 'your calendar';
  const nameChanged = title.trim() !== event.title;
  const timeChanged = to.date !== event.date || to.start !== event.start || to.end !== event.end;
  const invalid = !title.trim() ? 'The meeting needs a name.'
    : parseMinutes(to.end) <= parseMinutes(to.start) ? 'The meeting has to end after it starts.'
    : null;
  const when = (d, s, e) => `${formatDateLabel(d)}, ${s}–${e} (${minsBetween(s, e)} min)`;

  return (
    <>
      <div className="tef-backdrop" onClick={saving ? undefined : onClose} />
      <div className="tef-modal mef-modal" role="dialog" aria-modal="true" aria-labelledby="mef-title">
        <div className="tef-header">
          <span className="tef-title" id="mef-title">
            {step === 'edit' ? 'Change meeting' : 'Confirm the change'}
          </span>
          <button className="tef-close" onClick={onClose} disabled={saving} aria-label="Close">✕</button>
        </div>

        {step === 'edit' ? (
          <div className="tef-body">
            <div className="tef-field">
              <label className="tef-label" htmlFor="mef-name">Name</label>
              <input id="mef-name" className="tef-input" value={title} autoFocus
                     onChange={e => onChange({ title: e.target.value })} />
            </div>
            <div className="tef-row">
              <div className="tef-field">
                <label className="tef-label" htmlFor="mef-date">Date</label>
                <input id="mef-date" type="date" className="tef-input" value={to.date}
                       onChange={e => e.target.value && onChange({ to: { ...to, date: e.target.value } })} />
              </div>
              <div className="tef-field">
                <label className="tef-label" htmlFor="mef-start">Starts</label>
                <input id="mef-start" type="time" step="300" className="tef-input" value={to.start}
                       onChange={e => {
                         // Moving the start keeps the length, like dragging does.
                         const len = minsBetween(to.start, to.end);
                         const s = parseMinutes(e.target.value);
                         if (Number.isNaN(s)) return;
                         onChange({ to: { ...to, start: e.target.value,
                           end: s + len >= 1440 ? '24:00' : formatTime(s + len) } });
                       }} />
              </div>
              <div className="tef-field">
                <label className="tef-label" htmlFor="mef-end">Ends</label>
                <input id="mef-end" type="time" step="300" className="tef-input"
                       value={to.end === '24:00' ? '23:59' : to.end}
                       onChange={e => e.target.value && onChange({ to: { ...to, end: e.target.value } })} />
              </div>
            </div>
            {invalid && <p className="mef-error">{invalid}</p>}
          </div>
        ) : (
          <div className="tef-body">
            <p className="mef-lead">This changes <strong>{event.title}</strong> in {source}:</p>
            <dl className="mef-diff">
              {timeChanged && (<>
                <dt>Time</dt>
                <dd><s>{when(event.date, event.start, event.end)}</s><br />{when(to.date, to.start, to.end)}</dd>
              </>)}
              {nameChanged && (<>
                <dt>Name</dt>
                <dd><s>{event.title}</s><br />{title.trim()}</dd>
              </>)}
            </dl>
            {event.recurring && (
              <p className="mef-note">↻ This is a repeating meeting. Only this occurrence changes.</p>
            )}
            {event.has_guests && (
              <label className="mef-check">
                <input type="checkbox" checked={notify} onChange={e => onChange({ notify: e.target.checked })} />
                Email the guests about this change
              </label>
            )}
            {error && <p className="mef-error" role="alert">{error}</p>}
          </div>
        )}

        <div className="tef-footer">
          {step === 'edit' ? (<>
            <button className="tef-btn tef-btn--cancel" onClick={onClose}>Cancel</button>
            <button className="tef-btn tef-btn--save" disabled={!!invalid || (!timeChanged && !nameChanged)}
                    onClick={() => onChange({ step: 'confirm', error: null })}>Review change</button>
          </>) : (<>
            <button className="tef-btn tef-btn--cancel" disabled={saving}
                    onClick={() => onChange({ step: 'edit', error: null })}>Back</button>
            <button className="tef-btn tef-btn--save" disabled={saving || !!invalid} onClick={onConfirm}>
              {saving ? 'Changing…' : `Change in ${source}`}
            </button>
          </>)}
        </div>
      </div>
    </>
  );
}

function TaskEditModal({ task, hats, onSave, onClose }) {
  const [editData, setEditData] = useState({
    description: task.description,
    category: task.category || '',
    priority: task.priority || '',
    hat_id: task.hat_id ?? '',
    subtasks: asSubtaskList(task.subtasks).map((s) => ({ ...s })),
  });

  const handleSave = () => {
    onSave(task.id, {
      description: editData.description.trim() || task.description,
      category: editData.category.trim(),
      priority: editData.priority,
      hat_id: editData.hat_id !== '' ? Number(editData.hat_id) : null,
      subtasks: editData.subtasks,
    });
  };

  const [focusId, setFocusId] = useState(null);

  const addSubtask = () => {
    const id = newStId();
    setFocusId(id);
    setEditData(d => ({ ...d, subtasks: [...d.subtasks, { id, text: '', done: false }] }));
  };

  const updateSubtask = (stId, text) =>
    setEditData(d => ({ ...d, subtasks: d.subtasks.map(s => s.id === stId ? { ...s, text } : s) }));

  const removeSubtask = (stId) =>
    setEditData(d => ({ ...d, subtasks: d.subtasks.filter(s => s.id !== stId) }));

  const reorderSubtasks = ({ active, over }) => {
    if (!over || active.id === over.id) return;
    setEditData(d => {
      const oldIdx = d.subtasks.findIndex(s => s.id === active.id);
      const newIdx = d.subtasks.findIndex(s => s.id === over.id);
      return { ...d, subtasks: arrayMove(d.subtasks, oldIdx, newIdx) };
    });
  };

  const subtaskSensors = useSensors(useSensor(SmartPointerSensor, { activationConstraint: { distance: 6 } }));

  return (
    <>
      <div className="tef-backdrop" onClick={onClose} />
      <div className="tef-modal">
        <div className="tef-header">
          <span className="tef-title">Edit Task</span>
          <button className="tef-close" onClick={onClose}>✕</button>
        </div>

        <div className="tef-body">
          <div className="tef-field">
            <label className="tef-label">Description</label>
            <input
              className="tef-input"
              value={editData.description}
              onChange={e => setEditData(d => ({ ...d, description: e.target.value }))}
              onKeyDown={e => { if (e.key === 'Enter') handleSave(); if (e.key === 'Escape') onClose(); }}
              autoFocus
            />
          </div>

          <div className="tef-row">
            <div className="tef-field">
              <label className="tef-label">Category</label>
              <input
                className="tef-input"
                value={editData.category}
                onChange={e => setEditData(d => ({ ...d, category: e.target.value }))}
                placeholder="e.g. work"
              />
            </div>
            <div className="tef-field">
              <label className="tef-label">Priority</label>
              <select
                className="tef-select"
                value={editData.priority}
                onChange={e => setEditData(d => ({ ...d, priority: e.target.value }))}
              >
                <option value="">None</option>
                <option value="urgent">Urgent</option>
                <option value="today">Today</option>
                <option value="tomorrow">Tomorrow</option>
                <option value="later">Later</option>
              </select>
            </div>
          </div>

          {hats && hats.length > 0 && (
            <div className="tef-field">
              <label className="tef-label">Hat</label>
              <select
                className="tef-select"
                value={editData.hat_id}
                onChange={e => setEditData(d => ({ ...d, hat_id: e.target.value }))}
              >
                <option value="">No Hat</option>
                {hats.map(h => (
                  <option key={h.id} value={h.id}>{h.emoji} {h.name}</option>
                ))}
              </select>
            </div>
          )}

          <div className="tef-field">
            <label className="tef-label">Subtasks</label>
            <div className="tef-subtasks">
              <DndContext sensors={subtaskSensors} collisionDetection={closestCenter} onDragEnd={reorderSubtasks}>
                <SortableContext items={editData.subtasks.map(s => s.id)} strategy={verticalListSortingStrategy}>
                  {editData.subtasks.map((st, i) => (
                    <SortableModalSubtaskRow
                      key={st.id}
                      st={st}
                      onUpdate={updateSubtask}
                      onRemove={removeSubtask}
                      onAddNew={addSubtask}
                      shouldFocus={focusId === st.id}
                      onFocused={() => setFocusId(null)}
                    />
                  ))}
                </SortableContext>
              </DndContext>
              <button className="tef-subtask-add" onClick={addSubtask}>+ Add subtask</button>
            </div>
          </div>
        </div>

        <div className="tef-footer">
          <button className="tef-btn tef-btn--cancel" onClick={onClose}>Cancel</button>
          <button className="tef-btn tef-btn--save" onClick={handleSave}>Save</button>
        </div>
      </div>
    </>
  );
}

// ── TimeboxDayColumn ─────────────────────────────────────────────────────────
function TimeboxDayColumn({ date, tasks, hats, dayWindow, onWindowChange, blocks, calEvents, canEditMeetings, onProposeMeetingChange, onBlockCreate, onBlockRename, onBlockDelete, mitIds, onToggleMit, onUpdateTask, onAddTask, onApplyTaskUpdates, onMarkDone, isWeekView, onEditTask, dismissedIds, onCalendarDeleteEvent, autoRemovesEvents, onPinPomodoro, externalDragPreview }) {
  const gridRef = useRef(null);
  const wrapperRef = useRef(null);
  const dragRafRef = useRef(null);
  const blockDragRef = useRef(null);
  const [dragging, setDragging] = useState(null);
  const [meetingPreview, setMeetingPreview] = useState(null);   // {key, startMin, endMin} while dragging a meeting
  const meetingPreviewRef = useRef(null);
  const [localTasks, setLocalTasks] = useState(tasks);
  const [localWindow, setLocalWindow] = useState(dayWindow);
  const [blockDrag, setBlockDrag] = useState(null);
  const [pendingSlot, setPendingSlot] = useState(null);
  const [unscheduledOpen, setUnscheduledOpen] = useState(true);
  const [dragOverMins, setDragOverMins] = useState(null);
  const [editingBlockIdx, setEditingBlockIdx] = useState(null);   // blocked-slot being named

  // Refs so drag handlers always read the latest state without re-registering listeners
  const localTasksRef = useRef(localTasks);
  const localWindowRef = useRef(localWindow);

  useEffect(() => { setLocalTasks(tasks); }, [tasks]);
  useEffect(() => { setLocalWindow(dayWindow); }, [dayWindow]);
  useEffect(() => { localTasksRef.current = localTasks; }, [localTasks]);
  useEffect(() => { localWindowRef.current = localWindow; }, [localWindow]);

  const todayStr = toLocalDateStr(new Date());
  const nextDay = addDays(date, 1);
  // Tasks that appear ON the grid for this day — including next-day tasks in the overflow area
  const columnTasks = localTasks.filter(t => {
    if (t.scheduled_date === date) return true;
    if (!t.scheduled_date && t.due === date) return true;
    if (t.scheduled_date === nextDay && t.scheduled_time &&
        parseMinutes(t.scheduled_time) < OVERFLOW_HOURS * 60) return true;
    return false;
  });
  const scheduled = columnTasks.filter(t => t.scheduled_time);

  // Task pool inside the column: only for week view (today's column).
  // Day view shows the pool in a sidebar managed by TimeboxView.
  const showTaskPool = isWeekView && date === todayStr;
  const unscheduled = showTaskPool
    ? localTasks.filter(t => !t.scheduled_time)
    : [];

  const windowStart = parseMinutes(localWindow.start);
  const windowEnd = parseMinutes(localWindow.end);

  // Auto-scroll to window start on mount
  useEffect(() => {
    if (wrapperRef.current) {
      wrapperRef.current.scrollTop = Math.max(0, timeToY(localWindow.start) - 40);
    }
  }, []); // eslint-disable-line

  // ── Auto-schedule ──────────────────────────────────────────────────────────
  const handleAutoSchedule = useCallback(async () => {
    const nextDayDate = addDays(date, 1);
    // Exclude tasks already on today's grid, locked, and dismissed
    const pool = localTasks.filter(t =>
      !isOnDaysGrid(t, date) && !t.locked && !(dismissedIds && dismissedIds.has(t.id))
    );
    const ordered = [...pool].sort((a, b) => (a.position ?? 9999) - (b.position ?? 9999));
    // Build blocked list in grid minutes (0–1740) so we can schedule past midnight
    const allBlockedGrid = [
      ...[
        ...blocksForDate(blocks, date),
        ...blocksForDate(blocks, nextDayDate).map(b => ({ ...b, _next: true })),
      ].map(b => {
        const offset = b._next ? 1440 : 0;
        return { start: parseMinutes(b.start) + offset, end: parseMinutes(b.end) + offset };
      }),
      ...calBusyGrid(calEvents, date),
      ...localTasks
        .filter(t => isOnDaysGrid(t, date))
        .map(t => {
          const gs = taskGridMinutes(t, date);
          return { start: gs, end: gs + (t.duration || 30) };
        }),
    ];
    const now = new Date();
    const nowMins = now.getHours() * 60 + now.getMinutes();
    const isToday = date === toLocalDateStr(now);
    let cursor = isToday ? Math.max(windowStart, snapMinutes(nowMins)) : windowStart;
    const updates = [];
    for (const task of ordered) {
      const dur = task.duration || 30;
      const slotStart = advancePastBlockedGrid(cursor, dur, allBlockedGrid);
      if (slotStart + dur > windowEnd) continue;
      const scheduled = gridMinsToSchedule(slotStart, date);
      updates.push({ id: task.id, ...scheduled });
      cursor = slotStart + dur;
      allBlockedGrid.push({ start: slotStart, end: slotStart + dur });
    }
    if (updates.length === 0) return;
    const updatedMap = {};
    updates.forEach(u => { updatedMap[u.id] = u; });
    setLocalTasks(prev => prev.map(t => updatedMap[t.id] ? { ...t, ...updatedMap[t.id] } : t));
    await Promise.all(updates.map(u =>
      api.updateTask(u.id, { scheduled_time: u.scheduled_time, scheduled_date: u.scheduled_date })
    ));
    if (onApplyTaskUpdates) onApplyTaskUpdates(updates);
  }, [localTasks, blocks, calEvents, date, windowStart, windowEnd, dismissedIds, onApplyTaskUpdates]);

  // ── Task / window drag ─────────────────────────────────────────────────────
  const startPointerDrag = useCallback((type, extra, e) => {
    if (e) { e.preventDefault(); e.stopPropagation(); }
    // extra.startY is used when called from the long-press path (e is null)
    const { startY: explicitY, ...rest } = extra;
    const startY = explicitY !== undefined ? explicitY : getPointerY(e);
    // Remember grid scroll position so auto-scroll during the drag maps to minutes
    const startScrollTop = wrapperRef.current ? wrapperRef.current.scrollTop : 0;
    setDragging({ type, startY, startScrollTop, ...rest });
  }, []);

  // Long-press drag for touch: hold 400ms without moving to enter drag mode.
  // During the hold window, finger movement is delegated to the grid's scrollTop
  // so scrolling still works even when the finger lands on a task block.
  const handleTaskTouchStart = useCallback((task, gridMins, e) => {
    // Let resize handles and action buttons handle their own touches
    if (e.target.classList.contains('timebox-task-resize-top') ||
        e.target.classList.contains('timebox-task-resize-bottom') ||
        e.target.closest?.('button')) return;

    const touch = e.touches[0];
    const startX = touch.clientX;
    const startY = touch.clientY;
    let prevY = startY;
    const el = e.currentTarget;
    let done = false;
    let scrollMode = false;

    const cleanup = () => {
      if (done) return;
      done = true;
      el.classList.remove('timebox-task--pressing');
      clearTimeout(timer);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onEnd);
    };

    const onMove = (me) => {
      if (done) return;
      const t = me.touches[0];
      if (!t) { cleanup(); return; }
      const dy = t.clientY - prevY;
      if (!scrollMode && (Math.abs(t.clientX - startX) > TOUCH_SLOP || Math.abs(t.clientY - startY) > TOUCH_SLOP)) {
        // Movement detected — cancel long press, switch to manual scroll mode
        scrollMode = true;
        clearTimeout(timer);
        el.classList.remove('timebox-task--pressing');
      }
      if (scrollMode && wrapperRef.current) {
        // Manually scroll the grid since touch-action:none blocks native scroll
        wrapperRef.current.scrollTop -= dy;
      }
      prevY = t.clientY;
    };

    const onEnd = cleanup;

    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      el.classList.remove('timebox-task--pressing');
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onEnd);
      if (navigator.vibrate) navigator.vibrate(10); // haptic cue where supported
      // Compute origTaskPositions at drag-start time (most accurate)
      const origTaskPositions = {};
      localTasksRef.current.forEach(t => {
        if (t.scheduled_time && isOnDaysGrid(t, date))
          origTaskPositions[t.id] = taskGridMinutes(t, date);
      });
      startPointerDrag('task-move', {
        taskId: task.id, origMin: gridMins, duration: task.duration || 30,
        // Anchor the drag where the finger is NOW (it may have drifted within
        // the slop during the hold) so the task doesn't jump on activation.
        origTaskPositions, startY: prevY,
      }, null);
    }, LONG_PRESS_MS);

    el.classList.add('timebox-task--pressing');
    document.addEventListener('touchmove', onMove, { passive: true });
    document.addEventListener('touchend', onEnd, { once: true });
    document.addEventListener('touchcancel', onEnd, { once: true });
  }, [date, startPointerDrag]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!dragging) return;
    let lastClientY = dragging.startY;
    let autoScrollRaf = null;

    const applyFromPointer = () => {
        // Include any grid scrolling since drag start (auto-scroll near edges),
        // so on-screen position keeps mapping to the right time.
        const scrollDelta = wrapperRef.current
          ? wrapperRef.current.scrollTop - (dragging.startScrollTop || 0)
          : 0;
        const deltaY = (lastClientY - dragging.startY) + scrollDelta;
        const deltaMins = yToMinutes(deltaY);
        const wStart = parseMinutes(localWindowRef.current.start);
        const wEnd = parseMinutes(localWindowRef.current.end);
        if (dragging.type === 'window-start') {
          const newMin = Math.max(0, Math.min(wEnd - 60, snapMinutes(dragging.origMin + deltaMins)));
          const newW = { ...localWindowRef.current, start: formatTime(newMin) };
          localWindowRef.current = newW;
          setLocalWindow(newW);
        } else if (dragging.type === 'window-end') {
          const newMin = Math.max(wStart + 60, Math.min(MAX_GRID_MINS, snapMinutes(dragging.origMin + deltaMins)));
          const newW = { ...localWindowRef.current, end: formatExtendedTime(newMin) };
          localWindowRef.current = newW;
          setLocalWindow(newW);
        } else if (dragging.type === 'task-move') {
          const dur = dragging.duration || 30;
          const rawMin = Math.max(0, Math.min(MAX_GRID_MINS - dur, snapMinutes(dragging.origMin + deltaMins)));
          const wEndMin = parseMinutes(localWindowRef.current.end);
          const otherTasks = Object.entries(dragging.origTaskPositions || {})
            .filter(([id]) => Number(id) !== dragging.taskId)
            .map(([id, origStart]) => {
              const t = localTasksRef.current.find(t => t.id === Number(id));
              return t ? { id: Number(id), origStart, dur: t.duration || 30, locked: Boolean(t.locked) } : null;
            })
            .filter(Boolean);
          const pushResult = computePushLayout(rawMin, dur, otherTasks, wEndMin);
          let finalStart;
          let siblingsMap = {};
          if (pushResult !== null) {
            finalStart = rawMin;
            siblingsMap = pushResult;
          } else {
            // Push failed — follow cursor but clamp so we never overlap a locked task.
            const lockedZones = otherTasks
              .filter(t => t.locked)
              .map(t => ({ start: t.origStart, end: t.origStart + t.dur }));
            let clamped = rawMin;
            for (const zone of lockedZones) {
              if (clamped < zone.end && clamped + dur > zone.start) {
                const beforePos = Math.max(0, zone.start - dur);
                const afterPos = zone.end;
                clamped = Math.abs(rawMin - beforePos) <= Math.abs(rawMin - afterPos)
                  ? beforePos : afterPos;
              }
            }
            finalStart = Math.max(0, Math.min(MAX_GRID_MINS - dur, clamped));
            otherTasks.forEach(t => { siblingsMap[t.id] = t.origStart; });
          }
          setLocalTasks(prev => prev.map(t => {
            if (t.id === dragging.taskId) return { ...t, ...gridMinsToSchedule(finalStart, date) };
            const ns = siblingsMap[t.id];
            return ns !== undefined ? { ...t, ...gridMinsToSchedule(ns, date) } : t;
          }));
        } else if (dragging.type === 'meeting-move' || dragging.type === 'meeting-resize-bottom') {
          const len = dragging.origEnd - dragging.origStart;
          let startMin = dragging.origStart;
          let endMin = dragging.origEnd;
          if (dragging.type === 'meeting-move') {
            startMin = Math.max(0, Math.min(MAX_GRID_MINS - len, snapMinutes(dragging.origStart + deltaMins)));
            endMin = startMin + len;
          } else {
            endMin = Math.max(dragging.origStart + SNAP, Math.min(MAX_GRID_MINS, snapMinutes(dragging.origEnd + deltaMins)));
          }
          const preview = { key: dragging.key, startMin, endMin };
          meetingPreviewRef.current = preview;
          setMeetingPreview(preview);
        } else if (dragging.type === 'task-resize-bottom') {
          const newEndMin = Math.max(dragging.origMin + SNAP, Math.min(MAX_GRID_MINS, snapMinutes(dragging.origEndMin + deltaMins)));
          const newDur = newEndMin - dragging.origMin;
          setLocalTasks(prev => prev.map(t => t.id === dragging.taskId ? { ...t, duration: newDur } : t));
        } else if (dragging.type === 'task-resize-top') {
          const newStartMin = Math.max(0, Math.min(dragging.origEndMin - SNAP, snapMinutes(dragging.origMin + deltaMins)));
          const newDur = dragging.origEndMin - newStartMin;
          const resized = gridMinsToSchedule(newStartMin, date);
          setLocalTasks(prev => prev.map(t => t.id === dragging.taskId ? { ...t, ...resized, duration: newDur } : t));
        }
    };

    // Auto-scroll while the pointer sits near the grid's top/bottom edge, so
    // tasks can be dragged to times that are off-screen (crucial on touch).
    const autoScrollTick = () => {
      autoScrollRaf = null;
      const wrap = wrapperRef.current;
      if (!wrap) return;
      const speed = edgeScrollSpeed(lastClientY, wrap.getBoundingClientRect());
      if (speed !== 0) {
        const before = wrap.scrollTop;
        wrap.scrollTop = before + speed;
        if (wrap.scrollTop !== before) applyFromPointer();
        autoScrollRaf = requestAnimationFrame(autoScrollTick);
      }
    };

    const onMove = (e) => {
      lastClientY = getPointerY(e);
      if (e.cancelable) e.preventDefault();
      if (dragRafRef.current) cancelAnimationFrame(dragRafRef.current);
      dragRafRef.current = requestAnimationFrame(() => {
        dragRafRef.current = null;
        applyFromPointer();
      });
      if (autoScrollRaf === null && wrapperRef.current &&
          edgeScrollSpeed(lastClientY, wrapperRef.current.getBoundingClientRect()) !== 0) {
        autoScrollRaf = requestAnimationFrame(autoScrollTick);
      }
    };
    const onUp = async (e) => {
      if (autoScrollRaf !== null) { cancelAnimationFrame(autoScrollRaf); autoScrollRaf = null; }
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onUp);
      if (dragging.type === 'window-start' || dragging.type === 'window-end') {
        onWindowChange(date, localWindowRef.current);
      } else if (dragging.type === 'meeting-move' || dragging.type === 'meeting-resize-bottom') {
        const preview = meetingPreviewRef.current;
        meetingPreviewRef.current = null;
        setMeetingPreview(null);
        const ev = dragging.event;
        const moved = preview && (preview.startMin !== dragging.origStart || preview.endMin !== dragging.origEnd);
        if (!moved) {
          onProposeMeetingChange(ev, { date: ev.date, start: ev.start, end: ev.end }, 'edit');
        } else {
          const start = gridMinsToSchedule(preview.startMin, date);
          let targetDate = start.scheduled_date;
          if (isWeekView && dragging.type === 'meeting-move') {
            const el = document.elementFromPoint(getPointerX(e), getPointerY(e));
            const col = el?.closest('[data-date]');
            if (col && col.getAttribute('data-date') !== date) targetDate = col.getAttribute('data-date');
          }
          const startOfDay = parseMinutes(start.scheduled_time);
          const endOfDay = startOfDay + (preview.endMin - preview.startMin);
          // Meetings stay within one day here; past midnight is clamped to it.
          const end = endOfDay >= 1440 ? '24:00' : formatTime(endOfDay);
          onProposeMeetingChange(ev, { date: targetDate, start: start.scheduled_time, end }, 'confirm');
        }
      } else if (dragging.type === 'task-move' || dragging.type === 'task-resize-bottom' || dragging.type === 'task-resize-top') {
        const updated = localTasksRef.current.find(t => t.id === dragging.taskId);
        if (updated) {
          let savedDate = updated.scheduled_date;
          if (isWeekView && dragging.type === 'task-move') {
            // touchend has no clientX/Y — read the last touch position
            const el = document.elementFromPoint(getPointerX(e), getPointerY(e));
            const col = el?.closest('[data-date]');
            if (col && col.getAttribute('data-date') !== date) savedDate = col.getAttribute('data-date');
          }
          const allUpdates = [{ id: updated.id, scheduled_time: updated.scheduled_time, scheduled_date: savedDate, duration: updated.duration }];
          // Also save sibling tasks that were pushed during a move
          if (dragging.type === 'task-move' && dragging.origTaskPositions) {
            for (const [idStr, origStart] of Object.entries(dragging.origTaskPositions)) {
              const tid = Number(idStr);
              if (tid === updated.id) continue;
              const t = localTasksRef.current.find(t => t.id === tid);
              if (!t || !t.scheduled_time) continue;
              if (taskGridMinutes(t, date) !== origStart)
                allUpdates.push({ id: t.id, scheduled_time: t.scheduled_time, scheduled_date: t.scheduled_date });
            }
          }
          await Promise.all(allUpdates.map(u => api.updateTask(u.id, u)));
          if (onApplyTaskUpdates) onApplyTaskUpdates(allUpdates);
        }
      }
      setDragging(null);
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
    document.addEventListener('touchmove', onMove, { passive: false });
    document.addEventListener('touchend', onUp);
    return () => {
      if (dragRafRef.current) { cancelAnimationFrame(dragRafRef.current); dragRafRef.current = null; }
      if (autoScrollRaf !== null) { cancelAnimationFrame(autoScrollRaf); autoScrollRaf = null; }
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onUp);
    };
  }, [dragging, date, onWindowChange, onApplyTaskUpdates, isWeekView]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep ref in sync so onUp can read the latest position without closing over stale state
  useEffect(() => { blockDragRef.current = blockDrag; }, [blockDrag]);

  // ── Grid drag (task or block creation) ───────────────────────────────────
  // Depends only on whether drag is active (not on blockDrag itself) so that
  // setBlockDrag calls inside onMove don't churn event listener registration.
  const isBlockDragging = !!blockDrag;
  useEffect(() => {
    if (!isBlockDragging) return;
    const onMove = (e) => {
      if (!wrapperRef.current) return;
      if (e.cancelable) e.preventDefault();
      const clientY = getPointerY(e);
      const y = getRelativeY({ clientY }, wrapperRef.current);
      const mins = snapMinutes(Math.max(0, Math.min(MAX_GRID_MINS, yToMinutes(y))));
      const screenX = e.touches?.[0]?.clientX ?? e.changedTouches?.[0]?.clientX ?? (blockDragRef.current?.screenX ?? 0);
      const screenY = e.touches?.[0]?.clientY ?? e.changedTouches?.[0]?.clientY ?? (blockDragRef.current?.screenY ?? 0);
      setBlockDrag(prev => prev ? { ...prev, endMin: mins, screenX, screenY } : null);
    };
    const onUp = (e) => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onUp);
      const bd = blockDragRef.current;
      if (bd) {
        const start = Math.min(bd.startMin, bd.endMin);
        const end = Math.max(bd.startMin, bd.endMin);
        if (end - start >= SNAP) {
          const ex = e.changedTouches?.[0]?.clientX ?? e.clientX;
          const ey = e.changedTouches?.[0]?.clientY ?? e.clientY;
          setPendingSlot({
            startMin: start,
            endMin: end,
            screenX: ex,
            screenY: ey,
          });
        }
      }
      setBlockDrag(null);
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
    document.addEventListener('touchmove', onMove, { passive: false });
    document.addEventListener('touchend', onUp);
    return () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onUp);
    };
  }, [isBlockDragging]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleGridMouseDown = (e) => {
    if (e.target !== gridRef.current) return;
    if (!wrapperRef.current) return;
    const y = getRelativeY(e, wrapperRef.current);
    const mins = snapMinutes(Math.max(0, Math.min(MAX_GRID_MINS, yToMinutes(y))));
    setBlockDrag({ startMin: mins, endMin: mins, screenX: e.clientX, screenY: e.clientY });
  };

  // ── Double-click / double-tap an empty slot → add-task popup ──────────────
  const openSlotAt = useCallback((clientX, clientY) => {
    if (!wrapperRef.current) return;
    // Floor to the 15-min slot containing the point (rounding would jump to
    // the next slot when you tap in its lower half)
    const y = getRelativeY({ clientY }, wrapperRef.current);
    const startMin = Math.max(0, Math.min(MAX_GRID_MINS - 30,
      Math.floor(y / PX_PER_MIN / SNAP) * SNAP));
    setPendingSlot({ startMin, endMin: startMin + 30, screenX: clientX, screenY: clientY });
  }, []);

  const handleGridDoubleClick = (e) => {
    if (e.target !== gridRef.current) return;
    openSlotAt(e.clientX, e.clientY);
  };

  // Touch double-tap detection. Browsers don't emit dblclick for touch here
  // (and the grid's touch-action: pan-y suppresses double-tap zoom), so track
  // two quick, nearby taps on the empty grid ourselves.
  const gridTouchRef = useRef(null);   // current touch: {x, y, moved}
  const lastGridTapRef = useRef(null); // previous completed tap: {x, y, t}

  const handleGridTouchStart = (e) => {
    if (e.target !== gridRef.current) { gridTouchRef.current = null; return; }
    const t = e.touches[0];
    gridTouchRef.current = { x: t.clientX, y: t.clientY, moved: false };
  };

  const handleGridTouchMove = (e) => {
    const g = gridTouchRef.current;
    if (!g) return;
    const t = e.touches[0];
    if (!t) return;
    if (Math.abs(t.clientX - g.x) > 10 || Math.abs(t.clientY - g.y) > 10) g.moved = true;
  };

  const handleGridTouchEnd = (e) => {
    const g = gridTouchRef.current;
    gridTouchRef.current = null;
    if (!g || g.moved || e.target !== gridRef.current) {
      lastGridTapRef.current = null; // a scroll or non-grid touch breaks the pair
      return;
    }
    const now = Date.now();
    const prev = lastGridTapRef.current;
    if (prev && now - prev.t < 350 &&
        Math.abs(g.x - prev.x) < 40 && Math.abs(g.y - prev.y) < 40) {
      lastGridTapRef.current = null;
      if (e.cancelable) e.preventDefault(); // no ghost click
      openSlotAt(g.x, g.y);
    } else {
      lastGridTapRef.current = { x: g.x, y: g.y, t: now };
    }
  };


  const handleConfirmBlock = (startMin, endMin, label = '', recurrence = 'none') => {
    const payload = {
      start: formatTime(startMin), end: formatTime(endMin), label, recurrence,
    };
    if (recurrence === 'none') {
      payload.date = date;
    } else {
      payload.recur_from = date;                    // series starts from this day
      if (recurrence === 'weekly') payload.recur_days = [weekdayIndex(date)];
    }
    onBlockCreate(payload);
  };

  // ── HTML5 drag-from-sidebar handlers ──────────────────────────────────────
  const handleGridDragOver = (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    if (!wrapperRef.current) return;
    const y = getRelativeY(e, wrapperRef.current);
    const mins = snapMinutes(Math.max(0, Math.min(MAX_GRID_MINS, yToMinutes(y))));
    setDragOverMins(mins);
  };

  const handleGridDragLeave = () => setDragOverMins(null);

  const handleGridDrop = async (e) => {
    e.preventDefault();
    setDragOverMins(null);
    const taskJson = e.dataTransfer.getData('application/task-json');
    if (!taskJson || !wrapperRef.current) return;
    const task = JSON.parse(taskJson);
    const y = getRelativeY(e, wrapperRef.current);
    const rawMins = snapMinutes(Math.max(0, Math.min(MAX_GRID_MINS - (task.duration || 30), yToMinutes(y))));
    const updates = gridMinsToSchedule(rawMins, date);
    setLocalTasks(prev => {
      const exists = prev.some(t => t.id === task.id);
      if (exists) return prev.map(t => t.id === task.id ? { ...t, ...updates } : t);
      return [...prev, { ...task, ...updates }];
    });
    await onUpdateTask(task.id, updates);
  };

  const handleUnschedule = async (task) => {
    const updates = { scheduled_time: null, scheduled_date: null };
    setLocalTasks(prev => prev.map(t => t.id === task.id ? { ...t, ...updates } : t));
    await onUpdateTask(task.id, updates);
    const hasCalEvent = task.gcal_event_id || task.ms_event_id;
    // With automatic removal on, the calendar event goes by itself; no need to ask.
    if (hasCalEvent && onCalendarDeleteEvent && !autoRemovesEvents) {
      const calName = task.gcal_event_id ? 'Google Calendar' : 'Outlook';
      if (window.confirm(`Also remove this event from ${calName}?`)) {
        await onCalendarDeleteEvent(task.id);
      }
    }
  };

  const handleMarkDone = async (task) => {
    setLocalTasks(prev => prev.filter(t => t.id !== task.id));
    try {
      if (onMarkDone) await onMarkDone(task.id);
    } catch (err) {
      setLocalTasks(prev => [...prev, task]);
    }
  };

  const handleToggleLock = async (task) => {
    const locked = !task.locked;
    setLocalTasks(prev => prev.map(t => t.id === task.id ? { ...t, locked } : t));
    await onUpdateTask(task.id, { locked });
  };

  // ── Render ─────────────────────────────────────────────────────────────────
  const hourLabels = Array.from({ length: GRID_HOURS }, (_, h) => h);
  const dateBlockedForDay = blocksForDate(blocks, date);
  const isToday = date === toLocalDateStr(new Date());
  const nowMinutes = useNowMinutes();

  return (
    <div className={`timebox-day-column ${isWeekView ? 'week-col' : ''}`} data-date={date}>
      {/* Column header */}
      <div className={`timebox-col-header ${isToday ? 'today' : ''}`}>
        <div className="timebox-col-date">{formatDateLabel(date)}</div>
        <div className="timebox-col-actions">
          <span className="timebox-mit-count">⭐ {[...mitIds].filter(id => columnTasks.some(t => t.id === id)).length}/3</span>
          <button className="timebox-auto-btn" onClick={handleAutoSchedule} title="Auto-schedule tasks">
            ⚡ Auto
          </button>
        </div>
      </div>

      {/* Grid */}
      <div className="timebox-grid-wrapper" ref={wrapperRef}
        onDragOver={handleGridDragOver}
        onDrop={handleGridDrop}
        onDragLeave={handleGridDragLeave}
      >
        <div className="timebox-grid" ref={gridRef} onMouseDown={handleGridMouseDown}
          onDoubleClick={handleGridDoubleClick}
          onTouchStart={handleGridTouchStart}
          onTouchMove={handleGridTouchMove}
          onTouchEnd={handleGridTouchEnd}
          style={{ height: GRID_HEIGHT }}>

          {/* Drag-from-sidebar preview (HTML5 on desktop, touch drag on mobile) */}
          {(dragOverMins !== null || externalDragPreview) && (
            <div
              className="timebox-drag-preview"
              style={{
                top: (externalDragPreview ? externalDragPreview.mins : dragOverMins) * PX_PER_MIN,
                height: (externalDragPreview ? (externalDragPreview.duration || 30) : 30) * PX_PER_MIN,
              }}
            />
          )}

          {/* Hour lines + labels (24 normal + 5 next-day overflow) */}
          {hourLabels.map(h => {
            const isOverflow = h >= 24;
            const displayH = isOverflow ? h - 24 : h;
            return (
              <React.Fragment key={h}>
                <div
                  className={`timebox-hour-label${isOverflow ? ' overflow-hour' : ''}`}
                  style={{ top: h * PX_PER_HOUR }}
                >
                  {String(displayH).padStart(2, '0')}
                </div>
                <div className="timebox-hour-line" style={{ top: h * PX_PER_HOUR }} />
                <div className="timebox-halfhour-line" style={{ top: h * PX_PER_HOUR + PX_PER_HOUR / 2 }} />
              </React.Fragment>
            );
          })}

          {/* Inactive overlays — stop at midnight; overflow zone styled separately */}
          <div className="timebox-inactive" style={{ top: 0, height: timeToY(localWindow.start) }} />
          <div className="timebox-inactive" style={{ top: timeToY(localWindow.end), height: Math.max(0, GRID_HEIGHT - timeToY(localWindow.end)) }} />

          {/* Midnight divider + next-day overflow zone */}
          <div className="timebox-nextday-zone" style={{ top: 24 * PX_PER_HOUR, height: OVERFLOW_HOURS * PX_PER_HOUR }} />
          <div className="timebox-midnight-line" style={{ top: 24 * PX_PER_HOUR }}>
            <span className="timebox-midnight-label">↑ {addDays(date, 1).slice(5).replace('-', '/')} ↓</span>
          </div>

          {/* Blocks — click the label to name it, ✕ to remove */}
          {dateBlockedForDay.map((b) => (
            <div
              key={b.id}
              className="timebox-blocked"
              style={{ top: timeToY(b.start), height: Math.max(8, timeToY(b.end) - timeToY(b.start)) }}
            >
              {editingBlockIdx === b.id ? (
                <input
                  className="timebox-blocked-input"
                  autoFocus
                  defaultValue={b.label || ''}
                  placeholder="Name this block…"
                  onClick={(e) => e.stopPropagation()}
                  onMouseDown={(e) => e.stopPropagation()}
                  onBlur={(e) => { onBlockRename(b, e.target.value.trim()); setEditingBlockIdx(null); }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') { onBlockRename(b, e.target.value.trim()); setEditingBlockIdx(null); }
                    if (e.key === 'Escape') setEditingBlockIdx(null);
                  }}
                />
              ) : (
                <span
                  className="timebox-blocked-label"
                  onClick={(e) => { e.stopPropagation(); setEditingBlockIdx(b.id); }}
                  onMouseDown={(e) => e.stopPropagation()}
                  title="Click to name this block"
                >
                  {b.recurring && <span className="timebox-blocked-recur" title="Repeats">↻ </span>}
                  {b.label ? b.label : 'Blocked'} · {b.start}–{b.end}
                </span>
              )}
              <button
                className="timebox-blocked-remove"
                onClick={(e) => { e.stopPropagation(); onBlockDelete(b); }}
                onMouseDown={(e) => e.stopPropagation()}
                title={b.recurring ? 'Remove this or the whole series' : 'Remove block'}
              >✕</button>
            </div>
          ))}

          {/* Meetings from Google Calendar / Outlook — read-only busy time */}
          {[
            ...calEventsForDate(calEvents, date).map(e => ({ ...e, offset: 0 })),
            ...calEventsForDate(calEvents, addDays(date, 1))
              .filter(e => parseMinutes(e.start) < OVERFLOW_HOURS * 60)
              .map(e => ({ ...e, offset: 1440 })),
          ].map(e => {
            const key = `${e.provider}-${e.id}-${e.date}`;
            const origStart = e.offset + parseMinutes(e.start);
            const origEnd = e.offset + parseMinutes(e.end);
            const preview = meetingPreview && meetingPreview.key === key ? meetingPreview : null;
            const startMin = preview ? preview.startMin : origStart;
            const endMin = preview ? preview.endMin : origEnd;
            const top = startMin * PX_PER_MIN;
            const height = Math.max(8, (endMin - startMin) * PX_PER_MIN);
            const source = e.provider === 'google' ? 'Google Calendar' : 'Outlook';
            const editable = canEditMeetings && e.editable && e.offset === 0;
            const startDrag = (type) => (ev) => {
              if (ev.button !== undefined && ev.button !== 0) return;
              startPointerDrag(type, { key, event: e, origStart, origEnd }, ev);
            };
            const label = preview
              ? `${formatGridTime(startMin)}–${formatGridTime(endMin)}`
              : `${e.title} · ${e.start}–${e.end}`;
            return (
              <div
                key={key}
                className={`timebox-calevent timebox-calevent--${e.provider}${editable ? ' timebox-calevent--editable' : ''}${preview ? ' timebox-calevent--dragging' : ''}`}
                style={{ top, height }}
                title={editable
                  ? `${e.title} · ${e.start}–${e.end}. Drag to move, or click to change. You'll confirm before ${source} changes.`
                  : `${e.title} · ${e.start}–${e.end} · from ${source}.`}
                role={editable ? 'button' : undefined}
                tabIndex={editable ? 0 : undefined}
                onKeyDown={editable ? (ev) => {
                  if (ev.key === 'Enter' || ev.key === ' ') {
                    ev.preventDefault();
                    onProposeMeetingChange(e, { date: e.date, start: e.start, end: e.end }, 'edit');
                  }
                } : undefined}
                onClick={(ev) => ev.stopPropagation()}
                onMouseDown={editable ? startDrag('meeting-move') : (ev) => ev.stopPropagation()}
              >
                <span className="timebox-calevent-label">{label}</span>
                {editable && (
                  <div className="timebox-calevent-resize" onMouseDown={startDrag('meeting-resize-bottom')}
                       aria-hidden="true" />
                )}
              </div>
            );
          })}

          {/* Active drag preview */}
          {blockDrag && blockDrag.endMin !== blockDrag.startMin && (
            <div
              className="timebox-blocked timebox-blocked--preview"
              style={{
                top: Math.min(blockDrag.startMin, blockDrag.endMin) * PX_PER_MIN,
                height: Math.abs(blockDrag.endMin - blockDrag.startMin) * PX_PER_MIN,
              }}
            />
          )}

          {/* Current time indicator */}
          {isToday && (
            <div className="timebox-now-line" style={{ top: nowMinutes * PX_PER_MIN }}>
              <div className="timebox-now-dot" />
            </div>
          )}

          {/* Window bars */}
          <div
            className="window-bar window-bar--start"
            style={{ top: timeToY(localWindow.start) }}
            onMouseDown={(e) => startPointerDrag('window-start', { origMin: parseMinutes(localWindow.start) }, e)}
            onTouchStart={(e) => startPointerDrag('window-start', { origMin: parseMinutes(localWindow.start) }, e)}
          >
            <span className="window-bar-label">▲ {localWindow.start}</span>
          </div>
          <div
            className="window-bar window-bar--end"
            style={{ top: timeToY(localWindow.end) }}
            onMouseDown={(e) => startPointerDrag('window-end', { origMin: parseMinutes(localWindow.end) }, e)}
            onTouchStart={(e) => startPointerDrag('window-end', { origMin: parseMinutes(localWindow.end) }, e)}
          >
            <span className="window-bar-label">▼ {formatGridTime(parseMinutes(localWindow.end))}</span>
          </div>

          {/* Scheduled task blocks */}
          {scheduled.map(task => {
            const isMit = mitIds.has(task.id);
            const isLocked = Boolean(task.locked);
            const gridMins = taskGridMinutes(task, date);
            const taskTop = gridMins * PX_PER_MIN;
            const taskHeight = Math.max(22, (task.duration || 30) * PX_PER_MIN);
            // Short blocks lose their touch resize handles (CSS) — fingers get
            // target-adjusted onto them and steal the move gesture.
            const isShort = taskHeight < 48;
            const taskHat = hats?.find(h => h.id === task.hat_id);
            return (
              <div
                key={task.id}
                className={`timebox-task priority-${task.priority || 'none'} ${isMit ? 'mit' : ''} ${isLocked ? 'locked' : ''} ${isShort ? 'timebox-task--short' : ''}`}
                style={{ top: taskTop, height: taskHeight, ...(taskHat?.color ? { borderLeft: `3px solid ${taskHat.color}` } : {}) }}
                onDoubleClick={(e) => { e.stopPropagation(); onEditTask(task); }}
                onMouseDown={(e) => {
                  if (isLocked) return;
                  if (e.target.classList.contains('timebox-task-resize-top') ||
                    e.target.classList.contains('timebox-task-resize-bottom')) return;
                  const origTaskPositions = {};
                  localTasks.forEach(t => {
                    if (t.scheduled_time && isOnDaysGrid(t, date))
                      origTaskPositions[t.id] = taskGridMinutes(t, date);
                  });
                  startPointerDrag('task-move', {
                    taskId: task.id,
                    origMin: gridMins,
                    duration: task.duration || 30,
                    origTaskPositions,
                  }, e);
                }}
                onTouchStart={(e) => {
                  if (isLocked) return;
                  handleTaskTouchStart(task, gridMins, e);
                }}
              >
                <div
                  className="timebox-task-resize-top"
                  onMouseDown={(e) => { if (isLocked) return; startPointerDrag('task-resize-top', {
                    taskId: task.id,
                    origMin: gridMins,
                    origEndMin: gridMins + (task.duration || 30),
                  }, e); }}
                  onTouchStart={(e) => { if (isLocked) return; startPointerDrag('task-resize-top', { taskId: task.id, origMin: gridMins, origEndMin: gridMins + (task.duration || 30) }, e); }}
                />
                <div className="timebox-task-body">
                  <span className="timebox-task-desc">{task.description}</span>
                  <div className="timebox-task-meta">
                    <span className="timebox-task-duration">{task.duration || 30}m</span>
                    <button
                      className="timebox-task-done-btn"
                      onMouseDown={(e) => e.stopPropagation()}
                      onTouchStart={(e) => e.stopPropagation()}
                      onClick={(e) => { e.stopPropagation(); handleMarkDone(task); }}
                      title="Mark as complete"
                    >✓</button>
                    <button
                      className="timebox-task-edit-btn"
                      onMouseDown={(e) => e.stopPropagation()}
                      onTouchStart={(e) => e.stopPropagation()}
                      onClick={(e) => { e.stopPropagation(); onEditTask(task); }}
                      title="Edit task"
                    >✎</button>
                    <button
                      className={`timebox-lock-btn ${isLocked ? 'active' : ''}`}
                      onMouseDown={(e) => e.stopPropagation()}
                      onTouchStart={(e) => e.stopPropagation()}
                      onClick={(e) => { e.stopPropagation(); handleToggleLock(task); }}
                      title={isLocked ? 'Unlock task' : 'Lock task in time'}
                    >{isLocked ? '🔒' : '🔓'}</button>
                    <button
                      className={`timebox-mit-btn ${isMit ? 'active' : ''} ${!isMit && mitIds.size >= 3 ? 'disabled' : ''}`}
                      onMouseDown={(e) => e.stopPropagation()}
                      onTouchStart={(e) => e.stopPropagation()}
                      onClick={(e) => { e.stopPropagation(); onToggleMit(task.id); }}
                      title={isMit ? 'Remove from MIT' : 'Mark as Most Important Task'}
                    >⭐</button>
                    {onPinPomodoro && (
                      <button
                        className="timebox-task-pom-btn"
                        onMouseDown={(e) => e.stopPropagation()}
                        onTouchStart={(e) => e.stopPropagation()}
                        onClick={(e) => { e.stopPropagation(); onPinPomodoro(task); }}
                        title="Start Pomodoro for this task"
                      >🍅</button>
                    )}
                    <button
                      className="timebox-task-unschedule"
                      onMouseDown={(e) => e.stopPropagation()}
                      onTouchStart={(e) => e.stopPropagation()}
                      onClick={(e) => { e.stopPropagation(); handleUnschedule(task); }}
                      title="Remove from schedule"
                    >×</button>
                  </div>
                </div>
                <div
                  className="timebox-task-resize-bottom"
                  onMouseDown={(e) => { if (isLocked) return; startPointerDrag('task-resize-bottom', {
                    taskId: task.id,
                    origMin: gridMins,
                    origEndMin: gridMins + (task.duration || 30),
                  }, e); }}
                  onTouchStart={(e) => { if (isLocked) return; startPointerDrag('task-resize-bottom', { taskId: task.id, origMin: gridMins, origEndMin: gridMins + (task.duration || 30) }, e); }}
                />
              </div>
            );
          })}
        </div>
      </div>

      {/* Slot popup (fixed position, rendered outside scroll container) */}
      {pendingSlot && (
        <SlotPopup
          slot={pendingSlot}
          date={date}
          onAddTask={onAddTask}
          onBlockTime={handleConfirmBlock}
          onCancel={() => setPendingSlot(null)}
        />
      )}


      {/* Task pool — all unscheduled tasks (always shown in day view / today's week col) */}
      {showTaskPool && (
        <div className="timebox-unscheduled">
          <button className="timebox-unscheduled-toggle" onClick={() => setUnscheduledOpen(o => !o)}>
            <span>{unscheduledOpen ? '▾' : '▸'}</span>
            Task Pool
            {unscheduled.length > 0 && (
              <span className="timebox-unscheduled-count">{unscheduled.length}</span>
            )}
          </button>
          {unscheduledOpen && (
            <div className="timebox-unscheduled-list">
              {unscheduled.length === 0 ? (
                <div className="timebox-pool-empty">All tasks are scheduled ✓</div>
              ) : (
                unscheduled.map(task => {
                  const unschedHat = hats?.find(h => h.id === task.hat_id);
                  return (
                  <div key={task.id} className={`timebox-unscheduled-chip priority-${task.priority || 'none'} ${mitIds.has(task.id) ? 'mit' : ''}`}
                    style={unschedHat?.color ? { borderLeft: `3px solid ${unschedHat.color}` } : undefined}>
                    <span className="timebox-chip-desc">{task.description}</span>
                    <span className="timebox-chip-dur">{task.duration || 30}m</span>
                    <button
                      className={`timebox-mit-btn ${mitIds.has(task.id) ? 'active' : ''} ${!mitIds.has(task.id) && mitIds.size >= 3 ? 'disabled' : ''}`}
                      onClick={() => onToggleMit(task.id)}
                      title="Toggle Most Important Task"
                    >⭐</button>
                  </div>
                  );
                })
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── SidebarQuickAdd ───────────────────────────────────────────────────────────
// Add a task straight into the pool from the timebox sidebar. Sends the raw
// text as `input` so the same @category !priority ~recurring ^due shorthand the
// main add box understands works here too. New tasks land unscheduled (no time),
// so they appear in the pool ready to drag onto the grid.
function SidebarQuickAdd({ onAddTask }) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  if (!onAddTask) return null;

  const submit = async (e) => {
    e.preventDefault();
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    try {
      await onAddTask({ input: value });
      setText('');
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="timebox-sidebar-add" onSubmit={submit}>
      <input
        className="timebox-sidebar-add-input"
        type="text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Add a task…"
        disabled={busy}
        aria-label="Add a task to the pool"
      />
      <button
        className="timebox-sidebar-add-btn"
        type="submit"
        disabled={busy || !text.trim()}
        title="Add to pool"
        aria-label="Add task to pool"
      >＋</button>
    </form>
  );
}

// ── SortablePoolChip ─────────────────────────────────────────────────────────
function SortablePoolChip({ task, hats, mitIds, onDismiss, onEdit, onToggleMit, onScheduleNow, onMarkDone, onTouchDragStart }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: task.id });
  const handleRef = useRef(null);
  const lastMouseDownTarget = useRef(null);
  const hat = hats?.find(h => h.id === task.hat_id);

  // Long-press touch drag → schedule on the grid. HTML5 drag events never fire
  // for touch on iOS/iPadOS, so this is the only touch path onto the calendar.
  // During the hold, finger movement is delegated to the sidebar's scroll
  // (touch-action: none on the chip blocks native scrolling).
  const handleChipTouchStart = (e) => {
    if (!onTouchDragStart) return;
    if (handleRef.current?.contains(e.target) || e.target.closest?.('button')) return;
    const touch = e.touches[0];
    const startX = touch.clientX;
    const startY = touch.clientY;
    let lastX = startX;
    let lastY = startY;
    let prevX = startX;
    let prevY = startY;
    const el = e.currentTarget;
    const scrollEl = el.closest('.timebox-task-sidebar-body');
    let done = false;
    let scrollMode = false;

    const cleanup = () => {
      if (done) return;
      done = true;
      el.classList.remove('timebox-sidebar-chip--pressing');
      clearTimeout(timer);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onEnd);
    };

    const onMove = (me) => {
      if (done) return;
      const t = me.touches[0];
      if (!t) { cleanup(); return; }
      const dx = t.clientX - prevX;
      const dy = t.clientY - prevY;
      if (!scrollMode && (Math.abs(t.clientX - startX) > TOUCH_SLOP || Math.abs(t.clientY - startY) > TOUCH_SLOP)) {
        scrollMode = true;
        clearTimeout(timer);
        el.classList.remove('timebox-sidebar-chip--pressing');
      }
      if (scrollMode && scrollEl) {
        // The pool scrolls vertically on tablet/desktop and horizontally on
        // phones — delegate both axes; only the scrollable one will move.
        scrollEl.scrollTop -= dy;
        scrollEl.scrollLeft -= dx;
      }
      prevX = t.clientX;
      prevY = t.clientY;
      lastX = t.clientX;
      lastY = t.clientY;
    };

    const onEnd = cleanup;

    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      el.classList.remove('timebox-sidebar-chip--pressing');
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onEnd);
      if (navigator.vibrate) navigator.vibrate(10);
      onTouchDragStart(task, { x: lastX, y: lastY });
    }, LONG_PRESS_MS);

    el.classList.add('timebox-sidebar-chip--pressing');
    document.addEventListener('touchmove', onMove, { passive: true });
    document.addEventListener('touchend', onEnd, { once: true });
    document.addEventListener('touchcancel', onEnd, { once: true });
  };

  return (
    <div
      ref={setNodeRef}
      style={{
        transform: DndCSS.Transform.toString(transform),
        transition,
        opacity: isDragging ? 0.4 : 1,
        ...(hat?.color ? { borderLeft: `3px solid ${hat.color}` } : {}),
      }}
      className={`timebox-sidebar-chip priority-${task.priority || 'none'} ${mitIds.has(task.id) ? 'mit' : ''}`}
      draggable
      onMouseDown={(e) => { lastMouseDownTarget.current = e.target; }}
      onDragStart={(e) => {
        if (handleRef.current?.contains(lastMouseDownTarget.current)) {
          e.preventDefault();
          return;
        }
        e.dataTransfer.setData('application/task-json', JSON.stringify(task));
        e.dataTransfer.effectAllowed = 'move';
      }}
      onTouchStart={handleChipTouchStart}
      title="Drag onto the grid to schedule"
    >
      <span ref={handleRef} className="timebox-pool-drag-handle" {...attributes} {...listeners} title="Drag to reorder">⠿</span>
      <button className="timebox-chip-dismiss" onClick={(e) => { e.stopPropagation(); onDismiss(task.id); }} title="Remove from today's pool">×</button>
      <span className="timebox-chip-desc">{task.description}</span>
      <div className="timebox-chip-row">
        <span className="timebox-chip-dur">{task.duration || 30}m</span>
        {onMarkDone && (
          <button
            className="timebox-chip-done-btn"
            onMouseDown={(e) => e.stopPropagation()}
            onTouchStart={(e) => e.stopPropagation()}
            onClick={(e) => { e.stopPropagation(); onMarkDone(task.id); }}
            title="Mark done"
            aria-label={`Mark "${task.description}" done`}
          >✓</button>
        )}
        {onScheduleNow && (
          <button
            className="timebox-chip-schedule-btn"
            onMouseDown={(e) => e.stopPropagation()}
            onTouchStart={(e) => e.stopPropagation()}
            onClick={(e) => { e.stopPropagation(); onScheduleNow(task); }}
            title="Schedule at next available slot"
          >⚡</button>
        )}
        <button className="timebox-task-edit-btn" onClick={(e) => { e.stopPropagation(); onEdit(task); }} title="Edit task">✎</button>
        <button
          className={`timebox-mit-btn ${mitIds.has(task.id) ? 'active' : ''} ${!mitIds.has(task.id) && mitIds.size >= 3 ? 'disabled' : ''}`}
          onClick={(e) => { e.stopPropagation(); onToggleMit(task.id); }}
          title="Toggle Most Important Task"
        >⭐</button>
      </div>
    </div>
  );
}

// ── TimeboxView (main) ────────────────────────────────────────────────────────
function TimeboxView({ tasks, hats, onUpdate, onAddTask, onApplyTaskUpdates, onMarkDone, maxHistoryDays = 14, onSyncToCalendar, onCalendarDeleteEvent, calendarConnected, calendarSyncNonce = 0, autoRemovesEvents = false, canEditMeetings = false, onPinPomodoro }) {
  const [subView, setSubView] = useState('day');
  const [dayOffset, setDayOffset] = useState(0);
  const [mitIds, setMitIds] = useState(() => new Set(loadMit()));
  const [dayWindows, setDayWindows] = useState(loadDayWindows);
  const [blocks, setBlocks] = useState([]);   // server-synced block rules
  const [calEvents, setCalEvents] = useState([]);   // meetings from connected calendars
  const [meetingEdit, setMeetingEdit] = useState(null);   // the meeting being changed, see MeetingEditModal
  const [weekStartOffset, setWeekStartOffset] = useState(0);
  const [editingTask, setEditingTask] = useState(null);
  const [undoStack, setUndoStack] = useState([]);   // scheduling snapshots
  const containerRef = useRef(null);
  const [dismissed, setDismissed] = useState(() => {
    const d = new Date(); d.setDate(d.getDate() + 0);
    return loadDismissed(toLocalDateStr(d));
  });
  const [futureTasks, setFutureTasks] = useState(null);
  const poolSensors = useSensors(useSensor(SmartPointerSensor, { activationConstraint: { distance: 6 } }));

  // Touch drag from the sidebar pool onto the day grid (HTML5 DnD is mouse-only).
  // State carries {task, overMins}; the ghost follows the finger via direct DOM
  // updates so we only re-render when the snapped target time changes.
  const [chipDrag, setChipDrag] = useState(null);
  const chipDragRef = useRef(null);
  const chipGhostRef = useRef(null);
  const chipGhostPosRef = useRef({ x: 0, y: 0 });
  useEffect(() => { chipDragRef.current = chipDrag; }, [chipDrag]);

  const handleChipTouchDragStart = useCallback((task, pos) => {
    chipGhostPosRef.current = pos;
    setChipDrag({ task, overMins: null });
  }, []);

  // On mobile, scroll to bring the grid into view when this view first mounts
  useEffect(() => {
    if (!window.matchMedia('(max-width: 700px)').matches) return;
    const grid = containerRef.current?.querySelector('.timebox-grid-wrapper');
    if (!grid) return;
    const rect = grid.getBoundingClientRect();
    if (rect.top > window.innerHeight - 80) {
      grid.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const weekDates = getWeekDates(weekStartOffset);
  const selectedDay = (() => { const d = new Date(); d.setDate(d.getDate() + dayOffset); return toLocalDateStr(d); })();

  // ── Two-way calendar sync: read the days on screen ─────────────────────────
  // Shows meetings from Google Calendar / Outlook, and brings back any task
  // whose event was moved or deleted there. Re-reads when the visible days
  // change, after a push (calendarSyncNonce), and when the tab regains focus.
  const pullStart = subView === 'week' ? weekDates[0] : selectedDay;
  const pullEnd = addDays(subView === 'week' ? weekDates[6] : selectedDay, 1);
  const lastPullRef = useRef(0);
  const pullCalendars = useCallback(async () => {
    if (!calendarConnected) { setCalEvents([]); return; }
    lastPullRef.current = Date.now();
    try {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      const result = await api.calendarPull(pullStart, pullEnd, timezone);
      setCalEvents(result.events || []);
      if (result.tasks?.length && onApplyTaskUpdates) onApplyTaskUpdates(result.tasks);
    } catch (err) {
      console.error('Could not read calendars:', err);
    }
  }, [calendarConnected, pullStart, pullEnd, onApplyTaskUpdates]);

  useEffect(() => { pullCalendars(); }, [pullCalendars, calendarSyncNonce]);

  useEffect(() => {
    const onFocus = () => {
      if (Date.now() - lastPullRef.current > 60 * 1000) pullCalendars();
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [pullCalendars]);

  const proposeMeetingChange = useCallback((event, to, step) => {
    setMeetingEdit({ event, to, title: event.title, step, notify: true, error: null, saving: false });
  }, []);

  const confirmMeetingChange = useCallback(async () => {
    const m = meetingEdit;
    if (!m) return;
    setMeetingEdit(prev => ({ ...prev, saving: true, error: null }));
    try {
      await api.calendarEditMeeting({
        provider: m.event.provider,
        event_id: m.event.id,
        from: { date: m.event.date, start: m.event.start, end: m.event.end },
        to: m.to,
        ...(m.title.trim() !== m.event.title ? { title: m.title.trim() } : {}),
        notify_guests: Boolean(m.event.has_guests && m.notify),
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      });
      setMeetingEdit(null);
    } catch (err) {
      setMeetingEdit(prev => prev && ({ ...prev, saving: false,
        error: err.message || 'Could not change the meeting.' }));
    }
    pullCalendars();   // show the calendar as it is now, either way
  }, [meetingEdit, pullCalendars]);

  const canGoBack = weekStartOffset > -maxHistoryDays;
  const canGoForward = weekStartOffset < 90; // allow up to 90 days forward for everyone

  // Drive the active pool-chip touch drag: move the ghost, track the snapped
  // grid target, auto-scroll the grid near its edges, schedule on release.
  const isChipDragging = !!chipDrag;
  useEffect(() => {
    if (!isChipDragging) return;
    let autoScrollRaf = null;
    let lastX = chipGhostPosRef.current.x;
    let lastY = chipGhostPosRef.current.y;
    // Chip drags enter the grid through its TOP edge, which sits inside the
    // auto-scroll zone — scrolling up immediately would drag the calendar
    // toward midnight. Only arm upward scrolling once the finger has been
    // properly inside the grid; downward (day/evening) is always armed.
    let topArmed = false;

    const getWrapper = () =>
      containerRef.current?.querySelector('.timebox-day-layout .timebox-grid-wrapper');

    const gatedSpeed = (y, rect) => {
      if (y > rect.top + AUTOSCROLL_ZONE) topArmed = true;
      const speed = edgeScrollSpeed(y, rect);
      return speed < 0 && !topArmed ? 0 : speed;
    };

    const updateTarget = () => {
      const wrap = getWrapper();
      const drag = chipDragRef.current;
      if (!wrap || !drag) return;
      const rect = wrap.getBoundingClientRect();
      let overMins = null;
      if (lastX >= rect.left && lastX <= rect.right && lastY >= rect.top && lastY <= rect.bottom) {
        const y = lastY - rect.top + wrap.scrollTop;
        const dur = drag.task.duration || 30;
        overMins = Math.max(0, Math.min(MAX_GRID_MINS - dur, yToMinutes(y)));
      }
      if (overMins !== drag.overMins) {
        setChipDrag(prev => (prev ? { ...prev, overMins } : prev));
      }
    };

    const autoScrollTick = () => {
      autoScrollRaf = null;
      const wrap = getWrapper();
      if (!wrap) return;
      const rect = wrap.getBoundingClientRect();
      if (lastX < rect.left || lastX > rect.right) return;
      const speed = gatedSpeed(lastY, rect);
      if (speed !== 0) {
        const before = wrap.scrollTop;
        wrap.scrollTop = before + speed;
        if (wrap.scrollTop !== before) updateTarget();
        autoScrollRaf = requestAnimationFrame(autoScrollTick);
      }
    };

    const onMove = (e) => {
      if (e.cancelable) e.preventDefault();
      const t = e.touches[0];
      if (!t) return;
      lastX = t.clientX;
      lastY = t.clientY;
      chipGhostPosRef.current = { x: lastX, y: lastY };
      if (chipGhostRef.current) {
        chipGhostRef.current.style.left = `${lastX}px`;
        chipGhostRef.current.style.top = `${lastY}px`;
      }
      updateTarget();
      const wrap = getWrapper();
      if (autoScrollRaf === null && wrap) {
        const rect = wrap.getBoundingClientRect();
        if (lastX >= rect.left && lastX <= rect.right && gatedSpeed(lastY, rect) !== 0) {
          autoScrollRaf = requestAnimationFrame(autoScrollTick);
        }
      }
    };

    const stop = (commit) => {
      if (autoScrollRaf !== null) { cancelAnimationFrame(autoScrollRaf); autoScrollRaf = null; }
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onCancel);
      const drag = chipDragRef.current;
      if (commit && drag && drag.overMins != null) {
        onUpdate(drag.task.id, gridMinsToSchedule(drag.overMins, selectedDay));
      }
      setChipDrag(null);
    };
    const onEnd = () => stop(true);
    const onCancel = () => stop(false);

    document.addEventListener('touchmove', onMove, { passive: false });
    document.addEventListener('touchend', onEnd);
    document.addEventListener('touchcancel', onCancel);
    return () => {
      if (autoScrollRaf !== null) cancelAnimationFrame(autoScrollRaf);
      document.removeEventListener('touchmove', onMove);
      document.removeEventListener('touchend', onEnd);
      document.removeEventListener('touchcancel', onCancel);
    };
  }, [isChipDragging]); // eslint-disable-line react-hooks/exhaustive-deps

  const goBack = () => setWeekStartOffset(o => Math.max(o - 7, -maxHistoryDays));
  const goForward = () => setWeekStartOffset(o => Math.min(o + 7, 90));
  const goToToday = () => setWeekStartOffset(0);

  const weekRangeLabel = (() => {
    const first = new Date(weekDates[0] + 'T00:00:00');
    const last = new Date(weekDates[6] + 'T00:00:00');
    return `${first.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })} – ${last.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })}`;
  })();

  const getWindowForDate = (date) =>
    dayWindows[date] || { start: '07:00', end: '24:00' };

  const handleWindowChange = useCallback((date, newWindow) => {
    setDayWindows(prev => {
      const next = { ...prev, [date]: newWindow };
      saveDayWindows(next);
      return next;
    });
  }, []);

  // ── Blocks: named calendar time that never enters the task list ───────────
  const refreshBlocks = useCallback(async () => {
    try { setBlocks(await api.getBlocks()); }
    catch (err) { console.error('Could not load blocks:', err); }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      let existing = [];
      try { existing = await api.getBlocks(); } catch { return; }
      // One-time migration of blocks that used to live in this device's
      // localStorage, so upgrading doesn't silently lose them.
      const legacy = loadLegacyBlocks();
      if (legacy.length) {
        for (const b of legacy) {
          if (!b?.date || !b?.start || !b?.end) continue;
          try {
            await api.createBlock({ date: b.date, start: b.start, end: b.end,
                                    label: b.label || '', recurrence: 'none' });
          } catch { /* skip anything malformed */ }
        }
        clearLegacyBlocks();
        try { existing = await api.getBlocks(); } catch { /* keep what we have */ }
      }
      if (!cancelled) setBlocks(existing);
    })();
    return () => { cancelled = true; };
  }, []);

  const handleBlockCreate = useCallback(async (payload) => {
    try { await api.createBlock(payload); await refreshBlocks(); }
    catch (err) { alert(err.message || 'Could not save that block'); }
  }, [refreshBlocks]);

  const handleBlockRename = useCallback(async (block, label) => {
    if ((block.label || '') === label) return;
    try { await api.updateBlock(block.id, { label }); await refreshBlocks(); }
    catch (err) { console.error('Block rename failed:', err); }
  }, [refreshBlocks]);

  const handleBlockDelete = useCallback(async (block) => {
    // A repeat needs to know whether the user means this day or the series.
    let onlyThisDay = false;
    if (block.recurring) {
      onlyThisDay = window.confirm(
        `"${block.label || 'Blocked'}" repeats.\n\nOK = remove just ${block.date}.\n` +
        'Cancel = remove the whole repeating block.');
    }
    try {
      await api.deleteBlock(block.id, onlyThisDay ? block.date : undefined);
      await refreshBlocks();
    } catch (err) { console.error('Block delete failed:', err); }
  }, [refreshBlocks]);

  // ── Undo for scheduling changes ────────────────────────────────────────────
  // Every persisted schedule change (drag, auto-schedule, quick-schedule, clear)
  // funnels through here first. `tasks` still holds the pre-change values at
  // this point, so we can snapshot them before the new state lands.
  const tasksRef = useRef(tasks);
  useEffect(() => { tasksRef.current = tasks; }, [tasks]);

  const pushUndo = useCallback((ids, label) => {
    const idSet = new Set(ids);
    const before = tasksRef.current
      .filter(t => idSet.has(t.id))
      .map(t => ({ id: t.id, scheduled_time: t.scheduled_time ?? null,
                   scheduled_date: t.scheduled_date ?? null, duration: t.duration }));
    if (before.length === 0) return;
    setUndoStack(prev => [...prev.slice(-(UNDO_DEPTH - 1)), { label, before }]);
  }, []);

  const trackedApplyTaskUpdates = useCallback((updates) => {
    if (Array.isArray(updates) && updates.length) {
      pushUndo(updates.map(u => u.id), updates.length > 1 ? 'schedule change' : 'move');
    }
    if (onApplyTaskUpdates) onApplyTaskUpdates(updates);
  }, [onApplyTaskUpdates, pushUndo]);

  const handleUndo = useCallback(async () => {
    const entry = undoStack[undoStack.length - 1];
    if (!entry) return;
    setUndoStack(prev => prev.slice(0, -1));
    for (const t of entry.before) {
      await onUpdate(t.id, {
        scheduled_time: t.scheduled_time,
        scheduled_date: t.scheduled_date,
        ...(t.duration != null ? { duration: t.duration } : {}),
      });
    }
  }, [undoStack, onUpdate]);

  // Clear the day: send everything scheduled on this date back to the pool.
  const handleClearDay = useCallback(async () => {
    const onDay = tasks.filter(t => isOnDaysGrid(t, selectedDay));
    if (onDay.length === 0) return;
    if (!window.confirm(
      `Clear ${onDay.length} scheduled task${onDay.length === 1 ? '' : 's'} from this day? `
      + 'They go back to the task pool — nothing is deleted.')) return;
    pushUndo(onDay.map(t => t.id), 'clear day');
    for (const t of onDay) {
      await onUpdate(t.id, { scheduled_time: null, scheduled_date: null });
    }
  }, [tasks, selectedDay, onUpdate, pushUndo]);

  const handleQuickSchedule = useCallback(async (task) => {
    const date = selectedDay;
    const win = dayWindows[date] || { start: '07:00', end: '24:00' };
    const wStart = parseMinutes(win.start);
    const wEnd = parseMinutes(win.end);
    const now = new Date();
    const isToday = date === toLocalDateStr(now);
    const nowMins = now.getHours() * 60 + now.getMinutes();
    const taskSource = (dayOffset > 0 && futureTasks) ? futureTasks : tasks;
    const allBlocked = [
      ...blocksForDate(blocks, date)
        .map(b => ({ start: parseMinutes(b.start), end: parseMinutes(b.end) })),
      ...calBusyGrid(calEvents, date),
      ...taskSource
        .filter(t => isOnDaysGrid(t, date))
        .map(t => { const gs = taskGridMinutes(t, date); return { start: gs, end: gs + (t.duration || 30) }; }),
    ];
    const cursor = isToday ? Math.max(wStart, snapMinutes(nowMins)) : wStart;
    const dur = task.duration || 30;
    const slot = advancePastBlockedGrid(cursor, dur, allBlocked);
    if (slot + dur > wEnd) return;
    const scheduled = gridMinsToSchedule(slot, date);
    pushUndo([task.id], 'schedule');
    await onUpdate(task.id, { scheduled_time: scheduled.scheduled_time, scheduled_date: scheduled.scheduled_date });
  }, [selectedDay, dayWindows, blocks, calEvents, tasks, futureTasks, dayOffset, onUpdate, pushUndo]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleToggleMit = (taskId) => {
    setMitIds(prev => {
      const next = new Set(prev);
      if (next.has(taskId)) {
        next.delete(taskId);
      } else if (next.size < 3) {
        next.add(taskId);
      }
      saveMit(next);
      return next;
    });
  };


  useEffect(() => {
    const d = new Date(); d.setDate(d.getDate() + dayOffset);
    const dateStr = toLocalDateStr(d);
    // Instant paint from the local cache, then hydrate from the server so
    // dismissals made on another device apply here too.
    const local = loadDismissed(dateStr);
    setDismissed(local);
    let alive = true;
    api.getDismissed(dateStr)
      .then((res) => {
        if (!alive) return;
        const merged = new Set([...(res.task_ids || []), ...local]);
        setDismissed(merged);
        saveDismissed(dateStr, merged);
        // Push local-only dismissals up so other devices see them as well.
        if (merged.size > (res.task_ids || []).length) {
          api.saveDismissed(dateStr, [...merged]).catch(() => {});
        }
      })
      .catch(() => {});
    if (dayOffset > 0) {
      setFutureTasks(null);
      api.getTasksForDate(dateStr).then(setFutureTasks).catch(() => setFutureTasks(null));
    } else {
      setFutureTasks(null);
    }
    return () => { alive = false; };
  }, [dayOffset]);

  const handleDismiss = (taskId) => {
    const d = new Date(); d.setDate(d.getDate() + dayOffset);
    const dateStr = toLocalDateStr(d);
    setDismissed(prev => {
      const next = new Set(prev);
      next.add(taskId);
      saveDismissed(dateStr, next);
      api.saveDismissed(dateStr, [...next]).catch(() => {});
      return next;
    });
  };

  const handlePoolDragEnd = useCallback((event) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const taskSource = (dayOffset > 0 && futureTasks) ? futureTasks : tasks;
    const pool = taskSource.filter(t => !isOnDaysGrid(t, selectedDay) && !dismissed.has(t.id));
    const oldIdx = pool.findIndex(t => t.id === active.id);
    const newIdx = pool.findIndex(t => t.id === over.id);
    if (oldIdx === -1 || newIdx === -1) return;
    const reordered = arrayMove(pool, oldIdx, newIdx);
    const posUpdates = reordered.map((t, i) => ({ id: t.id, position: i }));
    if (onApplyTaskUpdates) onApplyTaskUpdates(posUpdates);
    api.reorder(posUpdates).catch(() => {});
  }, [dayOffset, futureTasks, tasks, selectedDay, dismissed, onApplyTaskUpdates]);

  const sharedProps = {
    tasks,
    hats,
    blocks,
    calEvents,
    canEditMeetings,
    onProposeMeetingChange: proposeMeetingChange,
    onBlockCreate: handleBlockCreate,
    onBlockRename: handleBlockRename,
    onBlockDelete: handleBlockDelete,
    mitIds,
    onToggleMit: handleToggleMit,
    onUpdateTask: onUpdate,
    onAddTask,
    onApplyTaskUpdates: trackedApplyTaskUpdates,
    onMarkDone,
    onEditTask: setEditingTask,
    onCalendarDeleteEvent,
    autoRemovesEvents,
    onPinPomodoro,
  };

  return (
    <div className="timebox-container" ref={containerRef}>
      {meetingEdit && (
        <MeetingEditModal
          edit={meetingEdit}
          onChange={(changes) => setMeetingEdit(prev => prev && ({ ...prev, ...changes }))}
          onConfirm={confirmMeetingChange}
          onClose={() => !meetingEdit.saving && setMeetingEdit(null)}
        />
      )}
      {editingTask && (
        <TaskEditModal
          task={editingTask}
          hats={hats}
          onSave={async (id, data) => {
            await onUpdate(id, data);
            setEditingTask(null);
          }}
          onClose={() => setEditingTask(null)}
        />
      )}
      <div className="timebox-subview-toggle">
        <button className={`timebox-sub-btn ${subView === 'day' ? 'active' : ''}`} onClick={() => setSubView('day')}>Day</button>
        <button className={`timebox-sub-btn ${subView === 'week' ? 'active' : ''}`} onClick={() => setSubView('week')}>Week</button>
        <button
          className="timebox-sub-btn timebox-undo-btn"
          onClick={handleUndo}
          disabled={undoStack.length === 0}
          title={undoStack.length
            ? `Undo ${undoStack[undoStack.length - 1].label}`
            : 'Nothing to undo'}
        >↶ Undo</button>
        {subView === 'day' && (
          <button
            className="timebox-sub-btn timebox-clear-btn"
            onClick={handleClearDay}
            title="Send every scheduled task on this day back to the pool"
          >Clear day</button>
        )}
        {onSyncToCalendar && (
          <button
            className={`timebox-sub-btn timebox-sync-btn${calendarConnected ? ' connected' : ''}`}
            onClick={onSyncToCalendar}
            title={calendarConnected ? 'Sync scheduled tasks to calendar' : 'Connect a calendar'}
          >
            {calendarConnected ? '📅 Sync' : '📅 Connect'}
          </button>
        )}
      </div>

      {subView === 'day' && (() => {
        return (
        <div className="timebox-day-layout">
          {/* Task pool sidebar — all tasks with no scheduled_time */}
          <aside className="timebox-task-sidebar">
            <div className="timebox-day-nav">
              <button className="timebox-nav-btn" onClick={() => setDayOffset(o => o - 1)}>‹</button>
              <button className="timebox-nav-date-label" onClick={() => setDayOffset(0)} title="Go to today">
                {dayOffset === 0 ? 'Today' : dayOffset === 1 ? 'Tomorrow' : dayOffset === -1 ? 'Yesterday' : formatDateLabel(selectedDay)}
              </button>
              <button className="timebox-nav-btn" onClick={() => setDayOffset(o => o + 1)}>›</button>
            </div>
            <div className="timebox-task-sidebar-hd">Task Pool</div>
            <SidebarQuickAdd onAddTask={onAddTask} />
            <div className="timebox-task-sidebar-body">
              {(() => {
                const taskSource = (dayOffset > 0 && futureTasks) ? futureTasks : tasks;
                const pool = taskSource.filter(t => !isOnDaysGrid(t, selectedDay) && !dismissed.has(t.id));
                const hasDismissed = taskSource.some(t => !isOnDaysGrid(t, selectedDay) && dismissed.has(t.id));
                if (pool.length === 0 && !hasDismissed) return <div className="timebox-pool-empty">All tasks scheduled ✓</div>;
                if (pool.length === 0) return <div className="timebox-pool-empty">No tasks for today ✓</div>;
                return (
                  <DndContext
                    sensors={poolSensors}
                    collisionDetection={closestCenter}
                    onDragEnd={handlePoolDragEnd}
                  >
                    <SortableContext items={pool.map(t => t.id)} strategy={verticalListSortingStrategy}>
                      {pool.map(task => (
                        <SortablePoolChip
                          key={task.id}
                          task={task}
                          hats={hats}
                          mitIds={mitIds}
                          onDismiss={handleDismiss}
                          onEdit={setEditingTask}
                          onToggleMit={handleToggleMit}
                          onScheduleNow={handleQuickSchedule}
                          onMarkDone={onMarkDone}
                          onTouchDragStart={handleChipTouchDragStart}
                        />
                      ))}
                    </SortableContext>
                  </DndContext>
                );
              })()}
            </div>
          </aside>
          <TimeboxDayColumn
            {...sharedProps}
            date={selectedDay}
            dayWindow={getWindowForDate(selectedDay)}
            onWindowChange={handleWindowChange}
            isWeekView={false}
            dismissedIds={dismissed}
            externalDragPreview={chipDrag && chipDrag.overMins != null
              ? { mins: chipDrag.overMins, duration: chipDrag.task.duration || 30 }
              : null}
          />
        </div>
        );
      })()}

      {/* Floating ghost that follows the finger during a pool-chip touch drag */}
      {chipDrag && (
        <div
          ref={chipGhostRef}
          className="timebox-chip-ghost"
          style={{ left: chipGhostPosRef.current.x, top: chipGhostPosRef.current.y }}
        >
          <span className="timebox-chip-ghost-desc">{chipDrag.task.description}</span>
          <span className="timebox-chip-ghost-time">
            {chipDrag.overMins != null
              ? `Drop at ${formatGridTime(chipDrag.overMins)}`
              : 'Move over the calendar'}
          </span>
        </div>
      )}

      {subView === 'week' && (
        <>
          <div className="timebox-week-nav">
            <button className="timebox-nav-btn" onClick={goBack} disabled={!canGoBack} title={`Go back (max ${maxHistoryDays} days)`}>‹</button>
            <span className="timebox-week-range">{weekRangeLabel}</span>
            {weekStartOffset !== 0 && (
              <button className="timebox-nav-today-btn" onClick={goToToday}>Today</button>
            )}
            <button className="timebox-nav-btn" onClick={goForward} disabled={!canGoForward}>›</button>
          </div>
          <div className="timebox-week-wrapper">
            {weekDates.map(date => (
              <TimeboxDayColumn
                key={date}
                {...sharedProps}
                date={date}
                dayWindow={getWindowForDate(date)}
                onWindowChange={handleWindowChange}
                isWeekView
              />
            ))}
          </div>
        </>
      )}
    </div>
  );
}

export default TimeboxView;
