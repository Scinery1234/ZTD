import React, { useState, useRef, useEffect } from 'react';
import { DndContext, closestCenter, PointerSensor, useSensor, useSensors } from '@dnd-kit/core';
import { useSortable, SortableContext, verticalListSortingStrategy, arrayMove } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { newSubtaskId } from '../utils/arrays';
import './SubtaskEditor.css';

// Sensor that won't start dragging when the user clicks an input or button
export class SmartPointerSensor extends PointerSensor {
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

function Row({ st, prefix, onText, onRemove, onAddNew, shouldFocus, onFocused }) {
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
      style={{ transform: CSS.Transform.toString(transform), transition, opacity: isDragging ? 0.4 : 1 }}
      className={`${prefix}-subtask-row`}
    >
      <span className={`${prefix}-subtask-drag`} {...attributes} {...listeners}>⠿</span>
      <input
        ref={inputRef}
        className={`${prefix}-subtask-input`}
        value={st.text}
        placeholder="Subtask…"
        aria-label="Subtask"
        onChange={(e) => onText(st.id, e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); onAddNew(); }
          if (e.key === 'Backspace' && st.text === '') onRemove(st.id);
        }}
      />
      <button
        className={`${prefix}-subtask-remove`}
        onClick={() => onRemove(st.id)}
        type="button"
        aria-label={`Delete subtask ${st.text}`}
      >✕</button>
    </div>
  );
}

/**
 * The subtask list in a task's edit form: rename, reorder, add, delete, and
 * bring back archived (ticked) ones. Used by the task list and the timebox,
 * whose styles differ only by class prefix ("edit" or "tef").
 *
 * onChange receives a function from the old list to the new one.
 */
export default function SubtaskEditor({ subtasks, onChange, prefix = 'edit' }) {
  const [focusId, setFocusId] = useState(null);
  const [showArchived, setShowArchived] = useState(false);
  const sensors = useSensors(useSensor(SmartPointerSensor, { activationConstraint: { distance: 6 } }));

  const open = subtasks.filter((s) => !s.done);
  const archived = subtasks.filter((s) => s.done);

  const add = () => {
    const id = newSubtaskId();
    setFocusId(id);
    onChange((list) => [...list, { id, text: '', done: false }]);
  };
  const setText = (id, text) => onChange((list) => list.map((s) => (s.id === id ? { ...s, text } : s)));
  const remove = (id) => onChange((list) => list.filter((s) => s.id !== id));
  const restore = (id) => onChange((list) => list.map((s) => (s.id === id ? { ...s, done: false } : s)));
  const reorder = ({ active, over }) => {
    if (!over || active.id === over.id) return;
    onChange((list) => arrayMove(
      list,
      list.findIndex((s) => s.id === active.id),
      list.findIndex((s) => s.id === over.id),
    ));
  };

  return (
    <div className={`${prefix}-subtasks`}>
      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={reorder}>
        <SortableContext items={open.map((s) => s.id)} strategy={verticalListSortingStrategy}>
          {open.map((st) => (
            <Row
              key={st.id}
              st={st}
              prefix={prefix}
              onText={setText}
              onRemove={remove}
              onAddNew={add}
              shouldFocus={focusId === st.id}
              onFocused={() => setFocusId(null)}
            />
          ))}
        </SortableContext>
      </DndContext>
      <button className={`${prefix}-subtask-add`} onClick={add} type="button">+ Add subtask</button>
      {archived.length > 0 && (
        <>
          <button
            type="button"
            className="subtask-archive-toggle"
            aria-expanded={showArchived}
            onClick={() => setShowArchived((v) => !v)}
          >
            <span aria-hidden="true">{showArchived ? '▾' : '▸'}</span> Archived subtasks ({archived.length})
          </button>
          {showArchived && archived.map((st) => (
            <div key={st.id} className="subtask-archived-row">
              <label className="subtask-item done">
                <input
                  type="checkbox"
                  checked
                  onChange={() => restore(st.id)}
                  title="Untick to bring it back"
                />
                <span className="subtask-text">{st.text}</span>
              </label>
              <button
                className={`${prefix}-subtask-remove`}
                onClick={() => remove(st.id)}
                type="button"
                aria-label={`Delete subtask ${st.text}`}
              >✕</button>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
