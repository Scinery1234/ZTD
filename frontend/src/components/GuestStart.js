import React, { useState } from 'react';
import { api } from '../api';
import { CRISIS_RESOURCES, detectCrisis } from '../utils/crisis';
import './GuestStart.css';

const KEY = 'mh_guest_coach';

function saved() {
  try { return JSON.parse(sessionStorage.getItem(KEY)); } catch { return null; }
}

/**
 * What a guest sees first: say what's on your mind, get one real reply from
 * the coach and a first step to add. One reply each, then a free account.
 */
export default function GuestStart({ onAddTask, onSignUp }) {
  const [text, setText] = useState('');
  const [result, setResult] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const keep = (r) => {
    setResult(r);
    try { sessionStorage.setItem(KEY, JSON.stringify(r)); } catch { /* ignore */ }
  };

  const ask = async (e) => {
    e.preventDefault();
    const message = text.trim();
    if (!message || busy) return;
    setBusy(true);
    setError('');
    try {
      const r = await api.guestCoach(message);
      keep({ message, reply: r.reply, step: r.first_step, crisis: r.crisis ? r.crisis_resources : null, added: false });
    } catch (err) {
      // The support numbers never wait on the coach, a limit or a connection.
      if (detectCrisis(message)) {
        keep({ message, reply: 'I’m glad you said that. Please talk to someone now.', step: '', crisis: CRISIS_RESOURCES, added: false });
        return;
      }
      setError(err.status === 429
        ? 'The coach has had a lot of visitors. Add your first step below, or create a free account to talk to it.'
        : 'The coach couldn’t answer just now. Try again, or add your first step below.');
    } finally {
      setBusy(false);
    }
  };

  if (result) {
    return (
      <section className="guest-start" aria-live="polite">
        <p className="guest-start__said">“{result.message}”</p>
        <p className="guest-start__reply">{result.reply}</p>
        {result.crisis && (
          <ul className="guest-start__crisis">
            {result.crisis.map((c) => (
              <li key={c.number}><a href={`tel:${c.number.replace(/\s/g, '')}`}><strong>{c.name}</strong> {c.number}</a> {c.desc}</li>
            ))}
          </ul>
        )}
        {result.step && !result.crisis && (
          <div className="guest-start__step">
            <span><strong>First step:</strong> {result.step}</span>
            <button type="button" className="add-btn" disabled={result.added}
              onClick={() => { onAddTask({ description: result.step }); keep({ ...result, added: true }); }}>
              {result.added ? 'Added ✓' : 'Add to my list'}
            </button>
          </div>
        )}
        {!result.crisis && (
          <button type="button" className="guest-start__more" onClick={onSignUp}>
            Create a free account to save your list and talk to the coach
          </button>
        )}
      </section>
    );
  }

  return (
    <form className="guest-start" onSubmit={ask}>
      <label htmlFor="guest-mind"><h2>What’s on your mind?</h2></label>
      <textarea id="guest-mind" rows={3} maxLength={600} value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="An idea, a worry, or something you keep putting off" />
      {error && <p className="guest-start__error" role="alert">{error}</p>}
      <button type="submit" className="add-btn" disabled={busy || !text.trim()}>
        {busy ? 'Thinking…' : 'Find my first step'}
      </button>
      <p className="guest-start__note">
        An AI coach (Claude, made by Anthropic) reads this to write one reply. happen doesn’t save it.
      </p>
    </form>
  );
}
