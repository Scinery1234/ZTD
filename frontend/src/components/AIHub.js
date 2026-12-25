import React, { useState, useRef, useEffect, useCallback, useMemo } from 'react';
import { api } from '../api';
import { useKeyboardViewport } from '../hooks/useKeyboardViewport';
import { useVoice } from '../hooks/useVoice';
import { ROUTINES, routineForNow, routineWindowStart, startRoutine } from '../routines';
import { localDay } from '../utils/dates';
import './AIHub.css';

/*
 * AIHub — happen's AI companion.
 *
 * Replaces the old bottom-right slide-over with a full-screen hub. A landing
 * screen offers the Task Assistant (natural-language add/edit/delete) plus five
 * coaching spaces. Every conversation runs beside a live rail of the user's real
 * tasks, so people can act on their to-do list while being coached, building
 * resilience, and getting executive-function support.
 */

const VOICE_RATE_MAX = 2;   // fastest read-aloud speed offered
const CONSENT_KEY = 'mh_ai_consent_v1';
const CONSENT_MAX_AGE_DAYS = 90;

const CRISIS_KEYWORDS = [
  'suicide', 'suicidal', 'kill myself', 'end my life', 'want to die',
  "don't want to live", 'dont want to live', 'self-harm', 'self harm',
  'hurt myself', 'cut myself', 'overdose', 'harm myself',
  'not worth living', 'better off dead',
];
const detectCrisis = (t) => CRISIS_KEYWORDS.some((k) => (t || '').toLowerCase().includes(k));

const CRISIS_RESOURCES = [
  { name: 'Lifeline', num: '13 11 14', desc: '24/7 crisis support' },
  { name: 'Beyond Blue', num: '1300 22 4636', desc: 'Mental health support' },
  { name: 'Emergency', num: '000', desc: 'Immediate danger' },
  { name: '13YARN', num: '13 92 76', desc: 'Aboriginal & Torres Strait Islander' },
];

// Tool catalogue. `assistant` is the task CRUD chat; the rest are coaches served
// by /api/coach. `steps` drives the little progress bar for structured coaches.
const TOOLS = [
  {
    id: 'assistant',
    kind: 'assistant',
    icon: '✨',
    accent: '#f97316',
    name: 'Task Assistant',
    tagline: 'Add, edit & organise',
    desc: 'Talk to your task list in plain English — “add buy milk tomorrow”, “make everything in Work urgent”, “delete my shopping tasks”.',
  },
  {
    id: 'cbt',
    kind: 'coach',
    icon: '🌿',
    accent: '#4a7c59',
    name: 'CBT Coach',
    tagline: 'Structured 10-step session',
    desc: 'Work through what’s troubling you with a guided CBT process — and turn insights into real tasks.',
    steps: ['What’s Bothering You', 'Emotions & Behaviors', 'Beliefs', 'Challenge Beliefs', 'New Actions', 'Today’s Actions', 'Weekly Goals', 'Review Goals', 'Gratitude', 'Self-Love'],
    marker: 'Step',
  },
  {
    id: 'action',
    kind: 'coach',
    icon: '⚡',
    accent: '#d97706',
    name: 'Action Coach',
    tagline: 'When you can’t start',
    desc: 'For when you know what to do but can’t begin. Uncover the resistance and rebuild momentum.',
  },
  {
    id: 'exec',
    kind: 'coach',
    icon: '🧭',
    accent: '#0e7490',
    name: 'Executive Function Coach',
    tagline: 'For neurodivergent minds',
    desc: 'Think out loud, externalise the swirl, and let tasks land gently on your list so your mind can let them go.',
  },
  {
    id: 'charge',
    kind: 'coach',
    icon: '🌊',
    accent: '#2563eb',
    name: 'Reducing the Charge',
    tagline: 'Release what you carry',
    desc: 'Process emotional resistance and settle the nervous system, one gentle question at a time.',
  },
  {
    id: 'recovery',
    kind: 'coach',
    icon: '🔋',
    accent: '#5a8f7b',
    name: 'Recovery Coach',
    tagline: 'When you’re running on empty',
    desc: 'A gentle, state-paced space for burnout and depletion. We settle your system first, then take one small step — regulate before reason.',
    steps: ['Regulate', 'Label', 'Defuse', 'One Lever'],
    marker: 'Stage',
  },
  {
    id: 'clarity',
    kind: 'coach',
    icon: '🧿',
    accent: '#7c3aed',
    name: 'Clarity Compass',
    tagline: '13-phase decision guide',
    desc: 'A guided process for decisions that actually feel like yours — ending in a first action on your list.',
    steps: ['Ground', 'Values', 'Aspiration', 'Barriers', 'Strategy', 'Tooling', 'Decision', 'Plan', 'Resistance', 'Break Down', 'Visualise', 'Schedule', 'First Action'],
    marker: 'Phase',
  },
];

// The guide fronts the hub: a general coach that chats, helps set and chase
// goals (task- and memory-aware), and hands off to the modules above when
// one clearly fits. It lives outside TOOLS so it never lists itself.
const GUIDE_TOOL = {
  id: 'guide',
  kind: 'coach',
  icon: '🧡',
  accent: '#f97316',
  name: 'happen Coach',
  tagline: 'Chat, set goals, find your way',
};

const COACH_OPENERS = {
  guide: 'Hey, good to see you. I’m here to help you set goals, get things done, or just talk through whatever’s on your mind. What’s going on today?',
  cbt: 'Hi, I’m here with you. We can take this one step at a time. What’s been on your mind lately?',
  action: 'Hey, I’m here. What’s on your mind — what are you wanting to do but finding yourself resisting?',
  exec: 'Hi, I’m here with you. Take a breath — there’s no rush. How are you feeling right now, in this moment?',
  charge: 'Welcome. Whenever you’re ready: on a scale of 1 to 10, how would you rate the emotional charge you’re carrying right now?',
  recovery: 'I’m glad you’re here, and I’ll keep this light. Two quick things to start: on a scale of 0 to 10, how much is left in the tank right now — and is this more of a today thing, or a months thing?',
  clarity: 'Hi, I’m glad you’re here. Let’s find some clarity together — shall we begin?',
};

const ASSISTANT_WELCOME =
  'Hi! I can add, delete, and bulk-edit your tasks. Try “add buy milk and call the dentist tomorrow”, “make everything in Work urgent”, or “delete my shopping tasks”.';

// ── helpers ──────────────────────────────────────────────────────────────────
// ── Message times ──
// The server saves UTC without a zone marker ("2026-12-06T02:14:05"), so
// read bare times as UTC; new messages carry a full ISO time.
function parseTs(ts) {
  if (!ts) return null;
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(ts) ? ts : `${ts}Z`;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}
const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
function dayLabel(d, now = new Date()) {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const that = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((today - that) / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days > 1 && days < 7) return d.toLocaleDateString([], { weekday: 'long' });
  return d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short',
    ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}) });
}
const timeLabel = (d) => d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const fullLabel = (d) => d.toLocaleString([], { weekday: 'long', day: 'numeric', month: 'long',
  year: 'numeric', hour: 'numeric', minute: '2-digit' });
const nowIso = () => new Date().toISOString();

function renderBold(text) {
  return (text || '').split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith('**') && part.endsWith('**')
      ? <strong key={i}>{part.slice(2, -2)}</strong>
      : <React.Fragment key={i}>{part}</React.Fragment>
  );
}

function toHistory(messages) {
  return messages
    .filter((m) => (m.role === 'user' || m.role === 'assistant') && m.content)
    .map((m) => ({ role: m.role, content: m.content, ...(m.ts ? { ts: m.ts } : {}) }));
}

function isConsentValid() {
  try {
    const raw = localStorage.getItem(CONSENT_KEY);
    if (!raw) return false;
    const { ts } = JSON.parse(raw);
    return (Date.now() - ts) / 86400000 < CONSENT_MAX_AGE_DAYS;
  } catch {
    return false;
  }
}

// ── Crisis overlay ───────────────────────────────────────────────────────────
function CrisisOverlay({ onClose }) {
  return (
    <div className="aih-crisis" role="dialog" aria-label="Crisis support">
      <div className="aih-crisis__card">
        <div className="aih-crisis__emoji">💙</div>
        <h2>You’re not alone</h2>
        <p>It sounds like things may be really difficult right now. Please reach out to someone who can help.</p>
        {CRISIS_RESOURCES.map((r) => (
          <a key={r.name} className="aih-crisis__row" href={`tel:${r.num.replace(/\s/g, '')}`}>
            <span>
              <span className="aih-crisis__name">{r.name}</span>
              <span className="aih-crisis__desc">{r.desc}</span>
            </span>
            <span className="aih-crisis__num">{r.num}</span>
          </a>
        ))}
        <button className="aih-crisis__close" onClick={onClose}>I’m safe — continue</button>
      </div>
    </div>
  );
}

// ── Consent gate ─────────────────────────────────────────────────────────────
const CONSENT_ITEMS = [
  { k: 'notTherapy', t: 'This is coaching, not therapy', b: 'These tools offer AI-assisted reflection and coaching. They are not a substitute for professional mental health care.' },
  { k: 'ai', t: 'Responses are AI-generated', b: 'All coaching is powered by Claude (Anthropic). Use your own judgment.' },
  { k: 'private', t: 'This is your space', b: 'Your conversations and short memory notes are saved to your account so every chat picks up where you left off — even after closing the tab or switching devices. You’re in control: “Start fresh” clears a conversation, and the 🧠 Memory panel lets you delete anything remembered. Tasks you choose to keep are added to your task list.' },
  { k: 'age', t: 'I’m 18 years or older', b: 'These tools are designed for adults.' },
];

function ConsentGate({ onAccept, onCrisis }) {
  const [checks, setChecks] = useState({ notTherapy: false, ai: false, private: false, age: false });
  const all = Object.values(checks).every(Boolean);
  return (
    <div className="aih-consent">
      <div className="aih-consent__body">
        <div className="aih-eyebrow">happen · AI Hub</div>
        <h1>A few things to know first</h1>
        <p className="aih-consent__lead">Tick each one to continue.</p>
        {CONSENT_ITEMS.map(({ k, t, b }) => (
          <button
            key={k}
            type="button"
            className="aih-consent__item"
            onClick={() => setChecks((c) => ({ ...c, [k]: !c[k] }))}
          >
            <span className={`aih-check${checks[k] ? ' aih-check--on' : ''}`}>{checks[k] && '✓'}</span>
            <span>
              <span className="aih-consent__t">{t}</span>
              <span className="aih-consent__b">{b}</span>
            </span>
          </button>
        ))}
        <div className="aih-consent__crisis">
          If you’re going through a hard time,{' '}
          <button type="button" onClick={onCrisis}>support is available</button>.
        </div>
      </div>
      <div className="aih-consent__foot">
        <button className="aih-btn-primary" onClick={onAccept} disabled={!all}>Enter →</button>
      </div>
    </div>
  );
}

// ── Memory panel — view & delete what the hub remembers ─────────────────────
function memorySource(coachId) {
  if (!coachId || coachId === 'assistant') return { icon: '✨', name: 'Task Assistant' };
  const tool = [GUIDE_TOOL, ...TOOLS].find((t) => t.id === coachId);
  return tool ? { icon: tool.icon, name: tool.name } : { icon: '🧠', name: coachId };
}

function MemoryPanel({ onClose, onBackToTasks }) {
  const [notes, setNotes] = useState(null); // null = loading
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState(null);   // a note's id, 'all', or null
  const closeRef = useRef(null);

  const say = (err) => (err.data?.token_expired ? 'Please sign in again.' : err.message);
  const load = useCallback(async () => {
    try {
      setNotes(await api.coachMemoryList());
    } catch (err) {
      setError(say(err));
      setNotes((prev) => prev || []);
    }
  }, []);
  useEffect(() => { load(); closeRef.current?.focus(); }, [load]);

  // Escape closes this panel, not the whole hub behind it.
  useEffect(() => {
    const onEsc = (e) => {
      if (e.key !== 'Escape') return;
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onEsc, true);
    return () => window.removeEventListener('keydown', onEsc, true);
  }, [onClose]);

  // Take it off the list at once; if the server didn't, put things back as
  // they really are and say so.
  const forget = async (keep, request) => {
    setConfirming(null);
    setError('');
    setNotes((prev) => (prev || []).filter(keep));
    try {
      await request();
    } catch (err) {
      setError(`That wasn’t forgotten: ${say(err)}`);
      load();
    }
  };
  const forgetOne = (id) => forget((n) => n.id !== id, () => api.coachMemoryDelete(id));
  const forgetAll = () => forget(() => false, () => api.coachMemoryClear());

  return (
    <div className="aih-memory" role="dialog" aria-label="Memory"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="aih-memory__card">
        <button className="aih-memory__back" onClick={onBackToTasks}>← Back to tasks</button>
        <div className="aih-memory__head">
          <span className="aih-memory__title">🧠 Memory</span>
          <button className="aih-memory__close" ref={closeRef} onClick={onClose} aria-label="Close memory">✕</button>
        </div>
        <p className="aih-memory__lead">
          Things the hub has saved to remember you between conversations. Every
          coach and the task assistant share this memory. Forget anything you
          don’t want kept, or just tell a coach to “forget that”.
        </p>
        {error && <div className="aih-memory__error" role="alert">{error}</div>}
        <div className="aih-memory__list">
          {notes === null && <div className="aih-memory__empty">Loading…</div>}
          {notes !== null && !error && notes.length === 0 && (
            <div className="aih-memory__empty">
              Nothing saved yet. As you talk, important things — goals, themes,
              anything you ask it to remember — will appear here.
            </div>
          )}
          {(notes || []).map((n) => {
            const src = memorySource(n.coach_id);
            return (
              <div key={n.id} className="aih-memory__item">
                <div className="aih-memory__meta">
                  <span>{src.icon} {src.name}</span>
                  {n.created_at && (
                    <span>
                      {localDay(n.created_at)}
                      {n.updated_at && ` · updated ${n.updated_at.slice(0, 10)}`}
                    </span>
                  )}
                </div>
                <div className="aih-memory__content">{n.content}</div>
                <div className="aih-memory__actions">
                  {confirming === n.id ? (
                    <>
                      <span>Forget this for good?</span>
                      <button className="aih-memory__danger" onClick={() => forgetOne(n.id)}>Yes, forget it</button>
                      <button onClick={() => setConfirming(null)}>Keep</button>
                    </>
                  ) : (
                    <button onClick={() => setConfirming(n.id)} aria-label={`Forget: ${n.content}`}>🗑 Forget</button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
        {(notes || []).length > 1 && (
          <div className="aih-memory__foot">
            {confirming === 'all' ? (
              <>
                <span>Forget everything?</span>
                <button className="aih-memory__danger" onClick={forgetAll}>Yes, forget all</button>
                <button onClick={() => setConfirming(null)}>Cancel</button>
              </>
            ) : (
              <button className="aih-memory__danger" onClick={() => setConfirming('all')}>
                Forget everything
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// ── Live task rail ───────────────────────────────────────────────────────────
const PRIORITY_LABEL = { urgent: 'Urgent', today: 'Today', tomorrow: 'Tomorrow', later: 'Later' };

function TaskRail({ tasks, highlightIds }) {
  const list = Array.isArray(tasks) ? tasks : [];
  return (
    <aside className="aih-rail" aria-label="Your tasks">
      <div className="aih-rail__head">
        <span>Your tasks</span>
        <span className="aih-rail__count">{list.length}</span>
      </div>
      <div className="aih-rail__list">
        {list.length === 0 && <div className="aih-rail__empty">No tasks yet. Anything you decide to keep will appear here.</div>}
        {list.map((t) => (
          <div key={t.id} className={`aih-rail__item${highlightIds.has(t.id) ? ' aih-rail__item--new' : ''}`}>
            <div className="aih-rail__desc">{t.description}</div>
            <div className="aih-rail__meta">
              {t.priority && <span className={`aih-pill aih-pill--${t.priority}`}>{PRIORITY_LABEL[t.priority] || t.priority}</span>}
              {t.due && <span className="aih-rail__due">📅 {t.due}</span>}
            </div>
          </div>
        ))}
      </div>
    </aside>
  );
}

// ── Module strip: compact pickers at the bottom of the guide chat ────────────
function ModuleStrip({ onSelect }) {
  return (
    <div className="aih-modules">
      <span className="aih-modules__label">Spaces</span>
      <div className="aih-modules__row">
        <a className="aih-module-chip aih-module-chip--plan" href="/plan" title="A short guided activity to set goals for the year">
          <span className="aih-module-chip__icon">🎯</span>
          Plan your year
        </a>
        {TOOLS.map((t) => (
          <button
            key={t.id}
            className="aih-module-chip"
            style={{ '--accent': t.accent }}
            onClick={() => onSelect(t)}
            title={t.desc}
          >
            <span className="aih-module-chip__icon">{t.icon}</span>
            {t.name}
          </button>
        ))}
      </div>
    </div>
  );
}

// "Mon 28 Dec at 11:00 am", in the person's own time.
function resetLabel(iso) {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  const day = d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
  return `${day} at ${d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
}

// When the natural voice runs out mid-conversation the replies change voice, so
// say why and when it's back, right there. Shown until dismissed, once per reset.
const USED_UP_SEEN_KEY = 'mh_voice_used_up_seen';
function VoiceUsedUpNotice({ voice }) {
  const [seen, setSeen] = useState(() => {
    try { return localStorage.getItem(USED_UP_SEEN_KEY) || ''; } catch { return ''; }
  });
  const st = voice.naturalStatus;
  const refills = st?.studio?.refills_at;
  const usedUp = voice.enabled && voice.natural && st?.configured && st.entitled
    && st.allowance_used_up && !st.paused;
  if (!usedUp || !refills || seen === refills) return null;
  const dismiss = () => {
    setSeen(refills);
    try { localStorage.setItem(USED_UP_SEEN_KEY, refills); } catch { /* ignore */ }
  };
  return (
    <div className="aih-voice-out" role="status">
      <span>
        Your natural voice minutes are used up. They reset <strong>{resetLabel(refills)}</strong>.
        Your device’s voice reads replies until then.
      </span>
      <button type="button" onClick={dismiss} aria-label="Dismiss">✕</button>
    </div>
  );
}

// ── Natural voice: on/off, minutes left, free trial and add-ons ──────────────
// Text coaching never needs any of this: natural voice is an optional extra.
// Anyone can try it free once, then add a monthly voice tier or buy minutes.
function NaturalVoiceSection({ voice }) {
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const st = voice.naturalStatus;
  if (!st) return null;

  const run = (key, fn) => async () => {
    setBusy(key); setErr('');
    try { await fn(); } catch (e) { setErr(e.message || 'Something went wrong.'); }
    finally { setBusy(''); }
  };
  const mins = (m) => `${Math.floor(m || 0)} min`;
  const dateLabel = (iso) => {
    const d = iso ? new Date(iso) : null;
    return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' }) : '';
  };

  if (!st.configured) {
    if (!st.premium) return null;
    return (
      <div className="aih-voice__row aih-voice__natural aih-voice__natural--locked">
        <span>Natural voice</span>
        <span className="aih-voice__hint">
          Not set up on the server yet
          {Array.isArray(st.missing) && st.missing.length ? ` (missing ${st.missing.join(' and ')}).` : '.'}
        </span>
      </div>
    );
  }

  const trial = st.trial || {};
  const addons = (st.addons || []).filter((a) => a.available);
  const topup = st.topup && st.topup.available ? st.topup : null;

  // Ways to get (more) voice time, shown when there's none or it's run out.
  const offers = (heading) => (addons.length > 0 || topup) && (
    <div className="aih-voice__offers">
      {heading && <span className="aih-voice__hint">{heading}</span>}
      {!st.addon && addons.map((a) => (
        <button key={a.tier} type="button" className="aih-voice__plan" disabled={!!busy}
          onClick={run(a.tier, () => voice.buyAddon(a.tier))}>
          <span className="aih-voice__plan-name">{a.name}</span>
          <span className="aih-voice__plan-detail">{a.hours} h/month · {a.price_label}</span>
        </button>
      ))}
      {topup && (
        <button type="button" className="aih-voice__buy" disabled={!!busy}
          onClick={run('topup', () => voice.buyMinutes())}>
          Or buy {topup.minutes} minutes once{topup.price_label ? ` — ${topup.price_label}` : ''}
        </button>
      )}
    </div>
  );

  // Not entitled yet: the free trial sits right where you'd switch it on.
  if (!st.entitled) {
    return (
      <div className="aih-voice__row aih-voice__natural">
        <span className="aih-voice__title">Natural voice</span>
        <span className="aih-voice__hint">A warmer, more lifelike coach voice. Optional — text coaching works without it.</span>
        {trial.can_start ? (
          <>
            <button type="button" className="aih-voice__trial" disabled={!!busy || trial.needs_verified_email}
              onClick={run('trial', () => voice.startTrial())}>
              {busy === 'trial' ? 'Starting…' : `▶ Try it free — ${trial.days} days, up to ${trial.minutes} min`}
            </button>
            {trial.needs_verified_email && (
              <span className="aih-voice__hint">Verify your email first to start the free trial.</span>
            )}
          </>
        ) : offers('Your free trial has ended. Keep the natural voice with:')}
        {err && <span className="aih-voice__hint aih-voice__hint--warn" role="alert">{err}</span>}
      </div>
    );
  }

  const studio = st.studio || {};
  const parts = [];
  if (studio.trial && studio.trial.active) {
    parts.push(`Free trial: ${mins(studio.trial.left_minutes)} left${studio.trial.ends_at ? `, ends ${dateLabel(studio.trial.ends_at)}` : ''}`);
  }
  if (st.premium) parts.push(`${mins(studio.weekly_left_minutes)} left this week${studio.resets_at ? `, resets ${dateLabel(studio.resets_at)}` : ''}`);
  if (st.addon) parts.push(`${st.addon.name}: ${mins(st.addon.left_minutes)} left this month${st.addon.resets_at ? `, resets ${dateLabel(st.addon.resets_at)}` : ''}`);
  if (studio.topup_minutes >= 1) parts.push(`${mins(studio.topup_minutes)} extra`);

  let hint;
  if (st.paused) {
    hint = `Natural voice is paused${st.last_error_hint ? ` — ${st.last_error_hint}` : ''} Using your voice below for now.`;
  } else if (st.available) {
    hint = parts.join(' · ');
  } else {
    const when = resetLabel(studio.refills_at);
    hint = when
      ? `Your natural voice minutes are used up. They reset ${when}. Your voice below reads replies until then.`
      : 'Your natural voice minutes are used up and don’t renew by themselves. Your voice below reads replies for now.';
  }
  const showOffers = !st.paused && (!st.available || (studio.trial && studio.trial.active));

  return (
    <div className="aih-voice__row aih-voice__natural">
      <label className="aih-voice__toggle">
        <span>Natural voice</span>
        <button
          className={`aih-switch${voice.natural ? ' aih-switch--on' : ''}`}
          onClick={() => voice.setNatural(!voice.natural)}
          role="switch"
          aria-checked={voice.natural}
          aria-label="Use the natural voice"
        ><span className="aih-switch__knob" /></button>
      </label>
      <span className="aih-voice__hint">{hint}</span>
      {voice.topupNotice && <span className="aih-voice__hint" role="status">{voice.topupNotice}</span>}
      {voice.natural && voice.naturalVoices.length > 1 && (
        <select
          className="aih-voice__select aih-voice__select--natural"
          value={voice.naturalVoice}
          onChange={(e) => voice.setNaturalVoice(e.target.value)}
          aria-label="Natural voice"
        >
          {voice.naturalVoices.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
        </select>
      )}
      {voice.natural && voice.naturalError && (
        <span className="aih-voice__hint aih-voice__hint--warn" role="status">
          Used your device voice instead: {voice.naturalError}
        </span>
      )}
      {showOffers && offers(studio.trial && studio.trial.active ? 'Like it? Keep it after the trial:' : 'Get more voice time:')}
      {!showOffers && !st.premium && !st.addon && topup && offers(null)}
      {st.addon && (
        <button type="button" className="aih-voice__link" disabled={!!busy}
          onClick={run('billing', () => voice.manageBilling())}>
          Change or cancel {st.addon.name}
        </button>
      )}
      {err && <span className="aih-voice__hint aih-voice__hint--warn" role="alert">{err}</span>}
    </div>
  );
}

// ── Voice menu: toggle spoken replies + pick a voice ─────────────────────────
function VoiceMenu({ voice }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDoc = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  if (!voice.supported) return null;

  // Minutes used elsewhere, or a reset since this loaded: show today's figures.
  const toggleMenu = () => {
    if (!open) voice.refreshNaturalStatus();
    setOpen((v) => !v);
  };

  return (
    <div className="aih-voice" ref={ref}>
      <button
        className={`aih-voice__btn${voice.enabled ? ' aih-voice__btn--on' : ''}`}
        onClick={toggleMenu}
        title={voice.enabled ? 'Voice on — replies read aloud' : 'Voice off'}
        aria-label="Voice options"
      >
        {voice.speaking ? '🔊' : (voice.enabled ? '🔈' : '🔇')}
      </button>
      {open && (
        <div className="aih-voice__menu" role="menu">
          <label className="aih-voice__row aih-voice__toggle">
            <span>Read replies aloud</span>
            <button
              className={`aih-switch${voice.enabled ? ' aih-switch--on' : ''}`}
              onClick={voice.toggleEnabled}
              role="switch"
              aria-checked={voice.enabled}
              aria-label="Toggle spoken replies"
            ><span className="aih-switch__knob" /></button>
          </label>

          <NaturalVoiceSection voice={voice} />

          {/* Device voices are always here: they're what reads replies when the
              natural voice is off, used up for the month, or unavailable. */}
          <div className="aih-voice__row aih-voice__field">
            <span className="aih-voice__label">{voice.naturalOn ? 'Backup voice' : 'Voice'}</span>
            <select
              className="aih-voice__select"
              value={voice.voiceURI}
              onChange={(e) => voice.setVoiceURI(e.target.value)}
            >
              <option value="">Default</option>
              {voice.voices.map((v) => (
                <option key={v.voiceURI} value={v.voiceURI}>
                  {v.name}{v.lang ? ` (${v.lang})` : ''}
                </option>
              ))}
            </select>
          </div>

          <div className="aih-voice__row aih-voice__field">
            <span className="aih-voice__label">Speed</span>
            {/* Up to 2×: past that most system voices stop getting faster or
                turn to mush. The number shows what you've picked, since a
                slider alone doesn't say whether 1.6 is "a bit" or "a lot". */}
            <input
              className="aih-voice__range"
              type="range"
              min="0.7"
              max={VOICE_RATE_MAX}
              step="0.05"
              value={voice.rate}
              onChange={(e) => voice.setRate(parseFloat(e.target.value))}
              aria-valuetext={`${voice.rate.toFixed(2)} times normal speed`}
            />
            <span className="aih-voice__rate">{+voice.rate.toFixed(2)}×</span>
          </div>

          <div className="aih-voice__actions">
            {/* Stop lives in the message bar, beside the mic, so it's
                always within reach while a reply is being read out. */}
            <button
              className="aih-voice__act"
              onClick={() => voice.speak('Hi, this is how I sound. I can read your coaching and tasks aloud.')}
              disabled={voice.speaking}
            >▶ Preview</button>
          </div>
        </div>
      )}
    </div>
  );
}

// ── Conversation (shared by guide + assistant + coaches) ─────────────────────
function Conversation({ tool, hatId, tasks, onTasksChanged, onBack, onCrisis, onSelectModule, onOpenModule, onOpenMemory, onCollapse,
  incognito = false, onToggleIncognito, draft = null, onDraftUsed }) {
  const voice = useVoice();
  const isCoach = tool.kind === 'coach';
  const seed = isCoach
    ? [{ role: 'assistant', content: COACH_OPENERS[tool.id] }]
    : [{ role: 'assistant', content: ASSISTANT_WELCOME }];

  const [messages, setMessages] = useState(null); // null = loading saved chat
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const sendingRef = useRef(false);   // in-flight latch: one send == one request
  const [step, setStep] = useState(1);
  const [railOpen, setRailOpen] = useState(false); // mobile toggle
  const [justAdded, setJustAdded] = useState(new Set());
  const listRef = useRef(null);
  const inputRef = useRef(null);
  // A daily routine started here ("Plan my day", …). Sent with each turn so
  // the coach keeps to that routine's brief; it lapses after an hour.
  const routineRef = useRef(null);
  const [pendingSend, setPendingSend] = useState(null);

  const detectStepIn = useCallback((text) => {
    if (!tool.marker) return null;
    const m = (text || '').match(new RegExp(`\\*\\*${tool.marker}\\s+(\\d+)`, 'i'));
    return m ? parseInt(m[1], 10) : null;
  }, [tool.marker]);

  // Chats are saved server-side per tool — resume where we left off, so
  // closing the tab (or switching devices) never loses the conversation.
  // Incognito starts blank and never loads or saves: turning it off brings the
  // saved conversation back and discards the private one.
  useEffect(() => {
    if (incognito) {
      setMessages(seed);
      setStep(1);
      return undefined;
    }
    let alive = true;
    api.chatThreadGet(tool.id)
      .then((res) => {
        if (!alive) return;
        const saved = Array.isArray(res.messages) ? res.messages : [];
        if (saved.length === 0) {
          setMessages(seed);
          return;
        }
        setMessages(saved);
        // Restore the structured-coach progress bar from the transcript.
        let s = 1;
        saved.forEach((m) => {
          if (m.role === 'assistant') {
            const d = detectStepIn(m.content);
            if (d) s = Math.max(s, d);
          }
        });
        setStep(s);
      })
      .catch(() => { if (alive) setMessages(seed); });
    return () => { alive = false; };
  }, [tool.id, incognito]); // eslint-disable-line react-hooks/exhaustive-deps

  const startFresh = useCallback(async () => {
    // In incognito "New" only clears the private chat — it must never reach
    // through and delete the user's saved conversation.
    if (!incognito) {
      try { await api.chatThreadClear(tool.id); } catch { /* clearing is best-effort */ }
    }
    setMessages(seed);
    setStep(1);
    routineRef.current = null;
    inputRef.current?.focus();
  }, [tool.id, incognito]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, busy]);
  useEffect(() => { inputRef.current?.focus(); }, []);

  // A message handed over from elsewhere in the app (e.g. "Turn into a plan"
  // on a Loose Thread). It's put in the box, not sent, so you can edit it.
  useEffect(() => {
    if (!draft || !draft.text) return;
    if (onDraftUsed) onDraftUsed();
    if (draft.routine) routineRef.current = { kind: draft.routine, at: Date.now() };
    if (draft.send) {
      setPendingSend(draft.text);
      return;
    }
    setInput(draft.text);
    setTimeout(() => {
      const el = inputRef.current;
      if (el) { el.focus(); el.setSelectionRange?.(el.value.length, el.value.length); }
    }, 0);
  }, [draft, onDraftUsed]);

  // Stay pinned to the latest messages when the pane resizes (mobile keyboard
  // opening/closing) — but only if the user was already reading the bottom.
  const nearBottomRef = useRef(true);
  const onThreadScroll = () => {
    const el = listRef.current;
    if (el) nearBottomRef.current = (el.scrollHeight - el.clientHeight - el.scrollTop) < 160;
  };
  useEffect(() => {
    const el = listRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => {
      if (nearBottomRef.current) el.scrollTop = el.scrollHeight;
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Track newly added task ids so the rail can pulse them briefly.
  const prevIds = useRef(new Set((tasks || []).map((t) => t.id)));
  useEffect(() => {
    const cur = new Set((tasks || []).map((t) => t.id));
    const fresh = [...cur].filter((id) => !prevIds.current.has(id));
    if (fresh.length) {
      setJustAdded(new Set(fresh));
      const timer = setTimeout(() => setJustAdded(new Set()), 4000);
      prevIds.current = cur;
      return () => clearTimeout(timer);
    }
    prevIds.current = cur;
  }, [tasks]);

  const send = useCallback(async (override) => {
    const typed = typeof override !== 'string';
    const text = (typed ? input : override).trim();
    // `busy` only flips after a re-render, so a ref latch is what actually
    // guarantees one send == one request (double Enter, Enter + tap, …).
    if (!text || busy || sendingRef.current || !messages) return;
    sendingRef.current = true;
    if (isCoach && detectCrisis(text)) onCrisis();
    voice.stop(); // barge-in: silence any in-progress speech when the user sends
    if (voice.listening) voice.stopListening();

    const history = toHistory(messages);
    setMessages((prev) => [...prev, { role: 'user', content: text, ts: nowIso() }]);
    if (typed) setInput('');
    setBusy(true);
    const r = routineRef.current;
    const routine = r && Date.now() - r.at < 60 * 60 * 1000 ? r.kind : undefined;
    try {
      if (isCoach) {
        const res = await api.coach(tool.id, text, hatId, history, { incognito, voice: voice.enabled, routine });
        if (res.crisis) onCrisis();
        setMessages((prev) => [...prev, {
          role: 'assistant',
          ts: nowIso(),
          content: res.reply,
          tasksAdded: res.tasks_added || [],
          taskActions: res.task_actions || [],
          moduleSuggestions: res.module_suggestions || [],
          goalActions: res.goal_actions || [],
          undo_token: res.undo_available ? res.undo_token : null,
        }]);
        voice.speakIfEnabled(res.reply);
        const s = detectStepIn(res.reply);
        if (s) setStep((cur) => Math.max(cur, s));
        if ((res.tasks_added || []).length > 0 || (res.task_actions || []).length > 0 ||
            (res.goal_actions || []).length > 0) {
          onTasksChanged?.();
        }
      } else {
        const res = await api.chat(text, hatId, history, { incognito, voice: voice.enabled });
        setMessages((prev) => [...prev, {
          role: 'assistant',
          ts: nowIso(),
          content: res.reply,
          actions: res.actions || [],
          goalActions: res.goal_actions || [],
          undo_token: res.undo_available ? res.undo_token : null,
        }]);
        voice.speakIfEnabled(res.reply);
        if ((res.actions || []).length > 0 || (res.goal_actions || []).length > 0) onTasksChanged?.();
      }
    } catch (err) {
      const msg = err.data?.unavailable
        ? 'The AI isn’t configured on this server yet.'
        : `Sorry, something went wrong: ${err.message}`;
      setMessages((prev) => [...prev, { role: 'assistant', content: msg, error: true, ts: nowIso() }]);
    } finally {
      setBusy(false);
      sendingRef.current = false;
    }
  }, [input, busy, messages, isCoach, tool.id, hatId, onTasksChanged, onCrisis, detectStepIn, voice, incognito]);

  // Routine messages are sent as soon as the saved chat has loaded.
  useEffect(() => {
    if (pendingSend && messages !== null && !busy) {
      const text = pendingSend;
      setPendingSend(null);
      send(text);
    }
  }, [pendingSend, messages, busy, send]);

  const undo = useCallback(async (index, token) => {
    setMessages((prev) => prev.map((m, i) => (i === index ? { ...m, undoing: true } : m)));
    try {
      const res = await api.chatUndo(token);
      setMessages((prev) => prev.map((m, i) =>
        i === index ? { ...m, undoing: false, undone: true, undo_token: null } : m));
      setMessages((prev) => [...prev, { role: 'assistant', content: res.message || 'Undone.', ts: nowIso() }]);
      onTasksChanged?.();
    } catch (err) {
      setMessages((prev) => prev.map((m, i) => (i === index ? { ...m, undoing: false } : m)));
      setMessages((prev) => [...prev, { role: 'assistant', content: `Couldn’t undo: ${err.message}`, error: true, ts: nowIso() }]);
    }
  }, [onTasksChanged]);

  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  };

  const totalSteps = tool.steps?.length || 0;

  return (
    <div className={`aih-convo${incognito ? ' aih-convo--incognito' : ''}`} style={{ '--accent': tool.accent }}>
      <header className="aih-convo__head">
        {onBack && <button className="aih-back" onClick={onBack} aria-label="Back to coach">←</button>}
        <span className="aih-convo__icon">{tool.icon}</span>
        <div className="aih-convo__titles">
          <div className="aih-convo__name">{tool.name}</div>
          <div className="aih-convo__sub">
            {totalSteps ? `${tool.marker} ${Math.min(step, totalSteps)} of ${totalSteps} — ${tool.steps[Math.min(step, totalSteps) - 1]}` : tool.tagline}
          </div>
        </div>
        <div className="aih-convo__actions">
          <button className="aih-rail-toggle" onClick={() => setRailOpen((v) => !v)}>
            {railOpen ? 'Hide tasks' : 'Tasks'}
            {tasks?.length ? <span className="aih-rail-toggle__count">{tasks.length}</span> : null}
          </button>
          <button
            className="aih-fresh"
            onClick={startFresh}
            disabled={busy || !messages}
            title={incognito
              ? 'Clear this private chat'
              : 'Start a fresh conversation (your saved chat is cleared; memory notes are kept)'}
          >↺<span className="aih-fresh__label"> New</span></button>
          {onToggleIncognito && (
            <button
              className={`aih-incognito-btn${incognito ? ' aih-incognito-btn--on' : ''}`}
              onClick={onToggleIncognito}
              aria-pressed={incognito}
              title={incognito
                ? 'Incognito is on — nothing here is saved. Click to turn it off (this private chat will be cleared).'
                : 'Incognito — talk privately: nothing is saved to your history or memory'}
            >🕶<span className="aih-fresh__label"> {incognito ? 'Private' : 'Incognito'}</span></button>
          )}
          {onOpenMemory && (
            <button className="aih-memory-btn" onClick={onOpenMemory} title="What the AI remembers about you">🧠</button>
          )}
          <VoiceMenu voice={voice} />
          <button className="aih-sos" onClick={onCrisis} title="Crisis support">🆘</button>
          {onCollapse && (
            <button className="aih-collapse" onClick={onCollapse} title="Collapse panel" aria-label="Collapse AI panel">»</button>
          )}
        </div>
      </header>

      {incognito && (
        <div className="aih-incognito-banner" role="status">
          <strong>🕶 Incognito.</strong> This conversation isn’t saved and nothing from it goes into
          memory. The coach still knows what it remembered before. Tasks you add are kept.
        </div>
      )}

      {totalSteps > 0 && (
        <div className="aih-progress">
          {tool.steps.map((_, i) => (
            <span key={i} className={`aih-progress__dot${i < step ? ' aih-progress__dot--on' : ''}`} />
          ))}
        </div>
      )}

      <div className="aih-convo__body">
        <div className="aih-thread" ref={listRef} onScroll={onThreadScroll}>
          {messages === null && (
            <div className="aih-msg aih-msg--assistant">
              <div className="aih-bubble aih-bubble--typing"><span></span><span></span><span></span></div>
            </div>
          )}
          {(messages || []).map((m, i, all) => {
            const when = parseTs(m.ts);
            // A divider whenever the day changes, so an old conversation
            // never reads as if it happened today.
            let prevWhen = null;
            for (let j = i - 1; j >= 0 && !prevWhen; j--) prevWhen = parseTs(all[j].ts);
            const newDay = when && (!prevWhen || dayKey(prevWhen) !== dayKey(when));
            return (
            <React.Fragment key={i}>
            {newDay && (
              <div className="aih-day" role="separator"><span>{dayLabel(when)}</span></div>
            )}
            <div className={`aih-msg aih-msg--${m.role}${m.error ? ' aih-msg--error' : ''}`}>
              <div className="aih-bubble">
                {m.role === 'assistant' ? renderBold(m.content) : m.content}
              </div>
              {when && (
                <time className="aih-time" dateTime={when.toISOString()} title={fullLabel(when)}>
                  {timeLabel(when)}
                </time>
              )}
              {Array.isArray(m.tasksAdded) && m.tasksAdded.length > 0 && (
                <div className="aih-added">
                  <span className="aih-added__label">
                    ✓ Added to your task list
                  </span>
                  {m.tasksAdded.map((t, j) => (
                    <span key={j} className="aih-added__chip">
                      {t.description}
                      {t.scheduled_time && (
                        <span className="aih-added__when">
                          {' '}— ⏰ {t.scheduled_time}{t.scheduled_date ? `, ${t.scheduled_date}` : ''}
                        </span>
                      )}
                    </span>
                  ))}
                </div>
              )}
              {Array.isArray(m.taskActions) && m.taskActions.some((a) => a.action !== 'added') && (
                <div className="aih-added">
                  <span className="aih-added__label">
                    ✓ {m.taskActions.filter((a) => a.action !== 'added')
                        .map((a) => `${a.action} ${a.count} task${a.count === 1 ? '' : 's'}`)
                        .join(' · ')}
                  </span>
                </div>
              )}
              {Array.isArray(m.goalActions) && m.goalActions.length > 0 && (
                <div className="aih-added">
                  {m.goalActions.map((a, j) => (
                    <span key={j} className="aih-added__label">
                      {a.action === 'goal_set' && `🎯 Goal set: ${a.title}`}
                      {a.action === 'goal_checkin' && `✔ Checked in on “${a.title}”`}
                      {a.action === 'goal_achieved' && `🏆 Goal achieved: ${a.title}`}
                      {a.action === 'goal_updated' && `✎ Goal updated: ${a.title}`}
                    </span>
                  ))}
                </div>
              )}
              {Array.isArray(m.moduleSuggestions) && m.moduleSuggestions.length > 0 && (onSelectModule || onOpenModule) && (
                <div className="aih-suggest">
                  {m.moduleSuggestions.map((s, j) => {
                    const t = TOOLS.find((x) => x.id === s.module);
                    if (!t) return null;
                    return (
                      <button
                        key={j}
                        className="aih-suggest__card"
                        style={{ '--accent': t.accent }}
                        onClick={() => (onSelectModule || onOpenModule)(t)}
                      >
                        <span className="aih-suggest__icon">{t.icon}</span>
                        <span className="aih-suggest__body">
                          <span className="aih-suggest__name">{t.name}</span>
                          {s.reason && <span className="aih-suggest__reason">{s.reason}</span>}
                        </span>
                        <span className="aih-suggest__arrow">→</span>
                      </button>
                    );
                  })}
                </div>
              )}
              {m.undo_token != null && !m.undone && (
                <button className="aih-undo" onClick={() => undo(i, m.undo_token)} disabled={m.undoing}>
                  {m.undoing ? 'Undoing…' : '↩ Undo'}
                </button>
              )}
              {m.undone && <span className="aih-undone">Undone</span>}
            </div>
            </React.Fragment>
            );
          })}
          {busy && (
            <div className="aih-msg aih-msg--assistant">
              <div className="aih-bubble aih-bubble--typing"><span></span><span></span><span></span></div>
            </div>
          )}
        </div>

        <div className={`aih-rail-wrap${railOpen ? ' aih-rail-wrap--open' : ''}`}>
          <TaskRail tasks={tasks} highlightIds={justAdded} />
        </div>
      </div>

      <VoiceUsedUpNotice voice={voice} />

      <div className="aih-composer">
        {voice.speaking && (
          <button
            className="aih-stop-voice"
            onClick={voice.stop}
            title="Stop reading aloud"
            aria-label="Stop reading aloud"
          >⏹<span className="aih-stop-voice__label">Stop</span></button>
        )}
        {voice.sttSupported && (
          <button
            className={`aih-mic${voice.listening ? ' aih-mic--on' : ''}`}
            onClick={() => voice.listening
              ? voice.stopListening()
              : voice.startListening((t) => setInput((cur) => (cur ? `${cur} ${t}` : t)))}
            disabled={busy || messages === null}
            title={voice.listening ? 'Stop dictation' : 'Speak your message'}
            aria-label={voice.listening ? 'Stop dictation' : 'Dictate a message'}
          >
            {voice.listening ? '⏺' : '🎤'}
          </button>
        )}
        <textarea
          ref={inputRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={voice.listening
            ? (voice.interim ? `${voice.interim}…` : 'Listening… pause for a few seconds or tap ⏺ when you’re done')
            : (isCoach ? 'Type your response…' : 'Ask me to add, edit, or delete tasks…')}
          rows={1}
          disabled={busy || messages === null}
        />
        <button onClick={() => send()} disabled={busy || !input.trim() || messages === null} aria-label="Send">➤</button>
      </div>

      {onSelectModule && <RoutineBar messages={messages} disabled={busy || messages === null} />}
      {onSelectModule && <ModuleStrip onSelect={onSelectModule} />}
    </div>
  );
}

// The daily routine that fits the time of day, under the main coach: only
// one shows, and it switches over by itself as the day goes on. Once the
// person has written in this chat during the current window (morning 4am-3pm,
// evening 3pm-4am), it steps aside so it doesn't take up room; "New" or the
// next window brings it back.
function RoutineBar({ messages, disabled }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 60 * 1000);
    return () => clearInterval(t);
  }, []);
  const kind = routineForNow(now);
  const since = routineWindowStart(now).getTime();
  const chatted = (messages || []).some((m) => {
    if (m.role !== 'user') return false;
    const t = parseTs(m.ts);
    return t && t.getTime() >= since;
  });
  if (chatted) return null;
  const r = ROUTINES[kind];
  return (
    <div className="aih-routines" role="group" aria-label="Daily routine">
      <button className="aih-routine aih-routine--now" onClick={() => startRoutine(kind)}
        disabled={disabled} title={r.hint}>
        <span aria-hidden="true">{r.icon}</span> {r.label}
      </button>
    </div>
  );
}

// ── Root ─────────────────────────────────────────────────────────────────────
// Three shapes: the floating FAB + modal overlay (mobile / narrow windows),
// `docked` — a permanent side-panel column on wide desktop layouts, and
// `standalone` — the same hub filling its container, used by the dedicated
// /coach page (no FAB, no close button, no Escape-to-close).

const DOCK_MIN_WIDTH = 1200; // px — below this, docked mode falls back to the FAB

function useDesktopDock(enabled) {
  const query = `(min-width: ${DOCK_MIN_WIDTH}px)`;
  const [wide, setWide] = useState(() =>
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia(query).matches
  );
  useEffect(() => {
    if (!enabled || typeof window.matchMedia !== 'function') return undefined;
    const mq = window.matchMedia(query);
    const onChange = (e) => setWide(e.matches);
    setWide(mq.matches);
    if (mq.addEventListener) mq.addEventListener('change', onChange);
    else mq.addListener(onChange);
    return () => {
      if (mq.removeEventListener) mq.removeEventListener('change', onChange);
      else mq.removeListener(onChange);
    };
  }, [enabled, query]);
  return enabled && wide;
}

// Direct links: madehappen.com/coach/<slug>. The first slug is the one shown
// in the address bar; the others (and the plain id) also work.
export const COACH_SLUGS = {
  guide: ['happen-coach', 'guide', 'coach'],
  assistant: ['task-assistant', 'assistant', 'tasks'],
  clarity: ['clarity-compass', 'clarity', 'compass'],
  action: ['action-coach', 'action', 'stuck'],
  exec: ['executive-function', 'exec', 'executive-function-coach'],
  cbt: ['cbt-coach', 'cbt'],
  charge: ['reducing-the-charge', 'charge'],
  recovery: ['recovery-coach', 'recovery'],
};

/** Coach id for a slug from the address ('clarity-compass' -> 'clarity'), or null. */
export function coachIdFromSlug(slug) {
  const s = String(slug || '').trim().toLowerCase();
  if (!s) return null;
  const hit = Object.entries(COACH_SLUGS).find(([id, slugs]) => id === s || slugs.includes(s));
  return hit ? hit[0] : null;
}

export default function AIHub({ hatId, tasks, onTasksChanged, standalone = false, docked = false, initialCoach = null }) {
  const [open, setOpen] = useState(false);
  const isDock = useDesktopDock(docked && !standalone);
  const [dockCollapsed, setDockCollapsed] = useState(() => {
    try { return localStorage.getItem('mh_dock_collapsed') === '1'; } catch { return false; }
  });
  const toggleDockCollapsed = useCallback((v) => {
    setDockCollapsed(v);
    try { localStorage.setItem('mh_dock_collapsed', v ? '1' : '0'); } catch { /* ignore */ }
  }, []);
  const [consented, setConsented] = useState(() => isConsentValid());
  const [active, setActive] = useState(() => {        // active tool object, or null = hub
    const id = coachIdFromSlug(initialCoach);
    return id && id !== 'guide' ? (TOOLS.find((t) => t.id === id) || null) : null;
  });

  // On /coach, keep the address in step with the open coach so it can be
  // bookmarked or shared (madehappen.com/coach/clarity-compass).
  useEffect(() => {
    if (!standalone || typeof window === 'undefined') return;
    if (!window.location.pathname.startsWith('/coach')) return;
    const slug = active ? (COACH_SLUGS[active.id] || [active.id])[0] : '';
    const want = slug ? `/coach/${slug}` : '/coach';
    if (window.location.pathname.replace(/\/+$/, '') !== want) {
      window.history.replaceState({}, '', want + window.location.search + window.location.hash);
    }
  }, [active, standalone]);
  const [crisis, setCrisis] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  // Held here, not per conversation, so switching coach can't quietly drop
  // you out of incognito. Not persisted: a reload starts a normal session.
  const [incognito, setIncognito] = useState(false);
  const toggleIncognito = useCallback(() => setIncognito((v) => !v), []);
  const [draft, setDraft] = useState(null); // { text, send, routine } or null
  const clearDraft = useCallback(() => setDraft(null), []);

  // Size the hub to the visible viewport so the iOS keyboard doesn't hide
  // the composer or the latest messages.
  useKeyboardViewport(standalone || open);

  const showCrisis = useCallback(() => setCrisis(true), []);

  // If the window grows into dock territory while the overlay is open, the
  // panel takes over — drop the overlay state so scroll isn't left locked.
  useEffect(() => {
    if (isDock) setOpen(false);
  }, [isDock]);

  // Other parts of the app (e.g. the Goals strip's "Talk it through") can
  // summon the hub: expand the dock, or open the overlay on small screens.
  useEffect(() => {
    const onSummon = (e) => {
      if (isDock || (docked && !standalone)) toggleDockCollapsed(false);
      if (!isDock && !standalone) setOpen(true);
      // Optional: { detail: { draft } } opens the main coach with a message
      // ready to send.
      // { coach, send, routine } opens that coach instead and sends at once
      // (the daily routines: Plan my day, Evening reflection, I'm stuck).
      const d = e && e.detail;
      if (d && d.coach && !(typeof d.draft === 'string' && d.draft.trim())) {
        // Just open that coach (e.g. a link from "Plan your year").
        const target = d.coach !== 'guide' ? TOOLS.find((t) => t.id === d.coach) : null;
        setActive(target || null);
      }
      if (d && typeof d.draft === 'string' && d.draft.trim()) {
        const target = d.coach && d.coach !== 'guide' ? TOOLS.find((t) => t.id === d.coach) : null;
        setActive(target || null);
        setDraft({
          text: d.draft.trim().slice(0, 3500),
          send: d.send === true,
          routine: typeof d.routine === 'string' ? d.routine : null,
        });
      }
    };
    window.addEventListener('mh-open-ai-hub', onSummon);
    return () => window.removeEventListener('mh-open-ai-hub', onSummon);
  }, [isDock, docked, standalone, toggleDockCollapsed]);

  // Lock background scroll while the hub is open (overlay mode only).
  useEffect(() => {
    if (standalone || isDock || !open) return undefined;
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = prev; };
  }, [open, standalone, isDock]);

  useEffect(() => {
    if (standalone || isDock) return undefined;
    const onEsc = (e) => { if (e.key === 'Escape' && open) close(); };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [open, standalone, isDock]); // eslint-disable-line react-hooks/exhaustive-deps

  const close = useCallback(() => { setOpen(false); setActive(null); setMemoryOpen(false); }, []);
  const closeMemory = useCallback(() => setMemoryOpen(false), []);
  // The task list is under the hub on a phone, beside it on a wide screen (where
  // it may be folded away), and a separate page from /coach.
  const backToTasks = useCallback(() => {
    setMemoryOpen(false);
    if (standalone) window.location.href = '/app';
    else if (!isDock) close();
    window.dispatchEvent(new CustomEvent('mh-show-tasks'));
  }, [standalone, isDock, close]);

  const acceptConsent = useCallback(() => {
    try { localStorage.setItem(CONSENT_KEY, JSON.stringify({ ts: Date.now() })); } catch { /* ignore */ }
    setConsented(true);
  }, []);

  const railTasks = useMemo(() => {
    if (!Array.isArray(tasks)) return [];
    if (hatId == null) return tasks;
    return tasks.filter((t) => t.hat_id === hatId);
  }, [tasks, hatId]);

  if (!standalone && !isDock && !open) {
    return (
      <button className="aih-fab" onClick={() => setOpen(true)} aria-label="Open AI hub" title="AI Hub — assistant & coaching">
        ✨
      </button>
    );
  }

  const content = (
    <>
      {crisis && <CrisisOverlay onClose={() => setCrisis(false)} />}
      {memoryOpen && <MemoryPanel onClose={closeMemory} onBackToTasks={backToTasks} />}
      {!consented ? (
        <ConsentGate onAccept={acceptConsent} onCrisis={showCrisis} />
      ) : active ? (
        <Conversation
          key={active.id}
          tool={active}
          hatId={hatId}
          tasks={railTasks}
          onTasksChanged={onTasksChanged}
          onBack={() => setActive(null)}
          onCrisis={showCrisis}
          onOpenModule={setActive}
          onCollapse={isDock ? () => toggleDockCollapsed(true) : undefined}
          incognito={incognito}
          onToggleIncognito={toggleIncognito}
          draft={draft}
          onDraftUsed={clearDraft}
        />
      ) : (
        <Conversation
          key="guide"
          tool={GUIDE_TOOL}
          hatId={hatId}
          tasks={railTasks}
          onTasksChanged={onTasksChanged}
          onBack={null}
          onCrisis={showCrisis}
          onSelectModule={setActive}
          onOpenMemory={() => setMemoryOpen(true)}
          draft={draft}
          onDraftUsed={clearDraft}
          onCollapse={isDock ? () => toggleDockCollapsed(true) : undefined}
          incognito={incognito}
          onToggleIncognito={toggleIncognito}
        />
      )}
    </>
  );

  if (standalone) {
    return (
      <div className="aih-modal aih-modal--standalone" role="main" aria-label="AI Coach">
        {content}
      </div>
    );
  }

  if (isDock) {
    if (dockCollapsed) {
      return (
        <aside
          className="aih-dock-rail"
          aria-label="AI Hub (collapsed)"
          onClick={() => toggleDockCollapsed(false)}
        >
          <button className="aih-dock-rail__btn" title="Expand AI coach" aria-label="Expand AI coach">«</button>
          <span className="aih-dock-rail__icon">✨</span>
          <span className="aih-dock-rail__label">AI Coach</span>
        </aside>
      );
    }
    return (
      <aside className="aih-modal aih-modal--dock" aria-label="AI Hub">
        {content}
      </aside>
    );
  }

  return (
    <div className="aih-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
      <div className="aih-modal" role="dialog" aria-label="AI Hub">
        <button className="aih-close" onClick={close} aria-label="Close">✕</button>
        {content}
      </div>
    </div>
  );
}
