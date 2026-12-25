import React, { useState, useEffect } from 'react';
import { parseTasks, shortDate } from '../utils/naturalTask';
import './TaskForm.css';

const TaskForm = ({ onAdd, categories, defaultCategory, hideCategory, hats, autoFocus = true, simple = false }) => {
  const [input, setInput] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState(defaultCategory || '');
  const [priority, setPriority] = useState('');
  const [recurring, setRecurring] = useState('');
  const [due, setDue] = useState('');
  const [hatId, setHatId] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [plain, setPlain] = useState(false);   // "keep as text": don't read dates

  // What was understood from plain words, shown before the task is added.
  const typed = input.trim() ? parseTasks(input) : [];
  const literal = input.trim() ? parseTasks(input, { plain: true }) : [];
  const found = typed.filter((t, i) => t.description !== literal[i]?.description);

  // Update category when defaultCategory changes
  useEffect(() => {
    if (defaultCategory) {
      setCategory(defaultCategory);
    }
  }, [defaultCategory]);

  const handleSubmit = (e) => {
    e.preventDefault();

    // If using natural language input (CLI style), append any advanced fields as suffixes
    if (input.trim()) {
      let taskInput = input.trim();
      if (showAdvanced) {
        if (category.trim()) taskInput += ` @${category.trim()}`;
        if (priority) taskInput += ` !${priority}`;
        if (recurring) taskInput += ` ~${recurring}`;
        if (due.trim()) taskInput += ` ^${due.trim()}`;
      }
      onAdd({ input: taskInput, hat_id: hatId || null, plain });
      setInput('');
      setPlain(false);
      setCategory('');
      setPriority('');
      setRecurring('');
      setDue('');
      setHatId('');
      setShowAdvanced(false);
      return;
    }

    // Otherwise use structured form
    if (!description.trim()) return;

    onAdd({
      description: description.trim(),
      category: category.trim(),
      priority: priority,
      recurring: recurring,
      due: due.trim() || null,
      hat_id: hatId || null,
    });

    // Reset form
    setDescription('');
    setCategory('');
    setPriority('');
    setRecurring('');
    setDue('');
    setHatId('');
    setShowAdvanced(false);
  };

  const handleKeyDown = (e) => {
    // Allow Enter to submit
    if (e.key === 'Enter') {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  return (
    <div className="task-form-container">
      <form onSubmit={handleSubmit} className="task-form">
        <div className="form-main">
          <input
            type="text"
            value={input}
            onChange={(e) => { setInput(e.target.value); if (!e.target.value) setPlain(false); }}
            onKeyDown={handleKeyDown}
            placeholder={simple ? 'Catch an idea…' : 'Add a task, like “call the dentist tomorrow”'}
            aria-label={simple ? 'New Loose Thread' : 'New task'}
            className="task-input"
            autoFocus={autoFocus}
          />
          <button type="submit" className="add-btn">
            <span className="add-icon">+</span>
            {simple ? 'Save idea' : 'Add Task'}
          </button>
        </div>

        {!simple && found.length > 0 && (
          <div className="input-found" role="status">
            {plain ? 'Keeping the date as text.' : found.map((t, i) => (
              <span className="input-found__chip" key={i}>
                {found.length > 1 && `${t.description}: `}
                {[t.due && `Due ${shortDate(t.due)}`, t.recurring && `repeats ${t.recurring}`].filter(Boolean).join(', ')}
              </span>
            ))}{' '}
            <button type="button" className="input-found__toggle" onClick={() => setPlain(!plain)}>
              {plain ? 'Use as a date' : 'Keep as text'}
            </button>
          </div>
        )}

        {!simple && <button
          type="button"
          onClick={() => {
            setShowAdvanced(!showAdvanced);
            if (!showAdvanced) {
              // When opening advanced, copy input to description
              setDescription(input);
            }
          }}
          className="toggle-advanced"
        >
          {showAdvanced ? '▼' : '▶'} More options
        </button>}

        {!simple && showAdvanced && (
          <div className="form-advanced">
            {!hideCategory && (
              <div className="form-group">
                <label>Category</label>
                <input
                  type="text"
                  value={category}
                  onChange={(e) => setCategory(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      // If description exists, submit the task with category
                      if (description.trim()) {
                        let inputStr = description;
                        if (category.trim()) inputStr += ` @${category}`;
                        if (priority) inputStr += ` !${priority}`;
                        if (recurring) inputStr += ` ~${recurring}`;
                        if (due.trim()) inputStr += ` ^${due}`;
                        onAdd({ input: inputStr.trim() });
                        setDescription('');
                        setCategory('');
                        setPriority('');
                        setRecurring('');
                        setDue('');
                        setShowAdvanced(false);
                      } else {
                        // Just lock in the category and close advanced options
                        setShowAdvanced(false);
                      }
                    }
                  }}
                  placeholder="e.g., @work"
                  className="form-input"
                  list="categories"
                  autoFocus={showAdvanced}
                />
                <datalist id="categories">
                  {categories.map(cat => (
                    <option key={cat} value={cat} />
                  ))}
                </datalist>
              </div>
            )}

            <div className="form-group">
              <label>Priority</label>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className="form-select"
              >
                <option value="">None</option>
                <option value="urgent">Urgent</option>
                <option value="today">Today</option>
                <option value="tomorrow">Tomorrow</option>
                <option value="later">Later</option>
              </select>
            </div>

            <div className="form-group">
              <label>Recurring</label>
              <select
                value={recurring}
                onChange={(e) => setRecurring(e.target.value)}
                className="form-select"
              >
                <option value="">None</option>
                <option value="daily">Daily</option>
                <option value="weekly">Weekly</option>
                <option value="monthly">Monthly</option>
              </select>
            </div>

            <div className="form-group">
              <label>Due Date</label>
              <input
                type="text"
                value={due}
                onChange={(e) => setDue(e.target.value)}
                placeholder="e.g., tomorrow, next Friday"
                className="form-input"
              />
            </div>

            {hats && hats.length > 0 && (
              <div className="form-group">
                <label>Hat</label>
                <select
                  value={hatId}
                  onChange={(e) => setHatId(e.target.value)}
                  className="form-select"
                >
                  <option value="">No Hat</option>
                  {hats.map(h => (
                    <option key={h.id} value={h.id}>{h.emoji} {h.name}</option>
                  ))}
                </select>
              </div>
            )}
            <p className="input-hint">
              Prefer typing? You can also use @category, !urgent, ~daily and ^date.
            </p>
          </div>
        )}
      </form>
    </div>
  );
};

export default TaskForm;
