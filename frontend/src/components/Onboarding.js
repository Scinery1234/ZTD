import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import './Onboarding.css';

/*
 * First-run onboarding, in two parts — the pattern most loved products use
 * (a few welcome cards, then an optional "show me around" spotlight on the
 * real interface):
 *
 *   1. Welcome cards: one idea each, a few words, skippable at any point.
 *   2. Spotlight tour: highlights the actual hat bar, task box, coach etc.
 *      Steps whose element isn't on screen (e.g. the dock on a phone) are
 *      skipped rather than pointing at nothing.
 *
 * Shown once, automatically, to accounts made in the last two weeks (so
 * people who've used the app for months aren't ambushed by it after an
 * update). Anyone can replay it: the footer's "Tour" link, the Help page
 * ("/?tour=1"), or window.dispatchEvent(new Event('mh:start-tour')).
 */

const AUTO_SHOW_DAYS = 14;
const storageKey = (userId) => `mh_onboarding_v1:${userId || 'guest'}`;

const SLIDES = [
  {
    art: ['💡', '➜', '✅'],
    title: 'Big ideas? Let’s make them happen',
    body: 'Your brain is full of sparks. Catch them here, turn the best into a first step, and give that step a time today.',
  },
  {
    art: ['💼', '🏠', '🎨'],
    title: 'Wear one hat at a time',
    body: 'Hats are the roles in your life — work, home, study. Pick one to see only its tasks. Hover a task’s hat to move it.',
  },
  {
    art: ['✍️', '🗓️', '⏰'],
    title: 'Give tasks a time',
    body: 'Add a task in a few words. In Timebox, drag tasks into your day so “later” becomes a real slot — and sync it to your calendar.',
  },
  {
    art: ['⚡', '🧭', '🌿'],
    title: 'A coach for every moment',
    body: 'Action for getting started, Executive Function when your head’s full, CBT for a heavy thought, Reducing the Charge for big feelings, Clarity Compass for decisions. Or just chat.',
  },
  {
    art: ['🍅', '🎯', '🏆'],
    title: 'Small things happen too',
    body: 'Focus timer, goals with small milestones, and a look at what you’ve done — not just what’s left. No streaks to break.',
  },
];

const TOUR = [
  { sel: '.hat-bar', title: 'Your hats', body: 'Tap a hat to focus on just those tasks. “All” brings everything back.' },
  { sel: '.task-form', title: 'Add a task', body: 'Type it and press Enter. Details like due date and priority are optional.' },
  { sel: '.task-item .hat-switch', title: 'Move it to another hat', body: 'Hover (or tap) a task’s hat to switch it — no need to open the task.' },
  { sel: '.view-controls', title: 'Different views', body: 'Timebox plans your day hour by hour. Category groups tasks by topic.' },
  { sel: '.aih-modal--dock, .aih-dock-rail, .aih-fab', title: 'Your coaches', body: 'Talk something through, get unstuck, or just say “add buy milk tomorrow”. 🕶 keeps a chat private.' },
  { sel: '.header-actions', title: 'Tools', body: 'Focus timer, calendar sync, analytics, light/dark and export live up here.' },
  { sel: '.app-footer', title: 'Help is always here', body: 'Help explains every feature. You can replay this tour from the footer any time.' },
];

function prefersReducedMotion() {
  try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { return false; }
}

function visibleTarget(sel) {
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) return el;
  }
  return null;
}

function readDone(userId) {
  try { return localStorage.getItem(storageKey(userId)) === 'done'; } catch (e) { return false; }
}

function markDone(userId) {
  try { localStorage.setItem(storageKey(userId), 'done'); } catch (e) { /* private mode */ }
}

function isNewAccount(createdAt) {
  if (!createdAt) return false;
  const t = Date.parse(createdAt.endsWith('Z') || createdAt.includes('+') ? createdAt : `${createdAt}Z`);
  return Number.isFinite(t) && Date.now() - t < AUTO_SHOW_DAYS * 86400000;
}

export default function Onboarding({ user }) {
  const userId = user && user.id;
  const [mode, setMode] = useState(null);     // null | 'welcome' | 'tour'
  const [slide, setSlide] = useState(0);
  const [stepIdx, setStepIdx] = useState(0);
  const [rect, setRect] = useState(null);
  const dialogRef = useRef(null);
  const lastFocus = useRef(null);

  const open = useCallback(() => {
    lastFocus.current = document.activeElement;
    setSlide(0);
    setMode('welcome');
  }, []);

  // Auto-show once for new accounts; ?tour=1 always shows it.
  useEffect(() => {
    if (!userId) return;
    let forced = false;
    try {
      const params = new URLSearchParams(window.location.search);
      if (params.get('tour') === '1') {
        forced = true;
        params.delete('tour');
        const q = params.toString();
        window.history.replaceState(null, '', window.location.pathname + (q ? `?${q}` : '') + window.location.hash);
      }
    } catch (e) { /* ignore */ }
    if (forced || (!readDone(userId) && isNewAccount(user.created_at))) {
      const t = setTimeout(open, forced ? 300 : 900);   // let the app paint first
      return () => clearTimeout(t);
    }
    return undefined;
  }, [userId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    window.addEventListener('mh:start-tour', open);
    return () => window.removeEventListener('mh:start-tour', open);
  }, [open]);

  const finish = useCallback(() => {
    markDone(userId);
    setMode(null);
    setRect(null);
    const back = lastFocus.current;
    if (back && typeof back.focus === 'function') setTimeout(() => back.focus(), 0);
  }, [userId]);

  // ── Tour: find the next step whose target is actually on screen ──
  const tourSteps = useRef([]);
  const startTour = useCallback(() => {
    tourSteps.current = TOUR.filter((s) => visibleTarget(s.sel));
    if (!tourSteps.current.length) { finish(); return; }
    setStepIdx(0);
    setMode('tour');
  }, [finish]);

  const measure = useCallback(() => {
    const step = tourSteps.current[stepIdx];
    const el = step && visibleTarget(step.sel);
    if (!el) { setRect(null); return; }
    const r = el.getBoundingClientRect();
    setRect({ top: r.top, left: r.left, width: r.width, height: r.height });
  }, [stepIdx]);

  useLayoutEffect(() => {
    if (mode !== 'tour') return undefined;
    const step = tourSteps.current[stepIdx];
    const el = step && visibleTarget(step.sel);
    if (el) el.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
    measure();
    const t = setTimeout(measure, 380);   // after smooth scrolling settles
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      clearTimeout(t);
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [mode, stepIdx, measure]);

  const next = useCallback(() => {
    if (mode === 'welcome') {
      if (slide < SLIDES.length - 1) setSlide(slide + 1);
    } else if (mode === 'tour') {
      if (stepIdx < tourSteps.current.length - 1) setStepIdx(stepIdx + 1);
      else finish();
    }
  }, [mode, slide, stepIdx, finish]);

  const back = useCallback(() => {
    if (mode === 'welcome' && slide > 0) setSlide(slide - 1);
    else if (mode === 'tour' && stepIdx > 0) setStepIdx(stepIdx - 1);
  }, [mode, slide, stepIdx]);

  // Keyboard: ← → to move, Esc to leave. Focus moves into the dialog.
  useEffect(() => {
    if (!mode) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); finish(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); next(); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); back(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, next, back, finish]);

  useEffect(() => {
    if (mode && dialogRef.current) {
      const primary = dialogRef.current.querySelector('.ob-btn--primary');
      (primary || dialogRef.current).focus();
    }
  }, [mode, slide, stepIdx]);

  if (!mode) return null;

  if (mode === 'welcome') {
    const s = SLIDES[slide];
    const last = slide === SLIDES.length - 1;
    return (
      <div className="ob-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) finish(); }}>
        <div
          className="ob-card"
          role="dialog"
          aria-modal="true"
          aria-labelledby="ob-title"
          aria-describedby="ob-body"
          tabIndex={-1}
          ref={dialogRef}
        >
          <button className="ob-skip" onClick={finish}>Skip</button>
          <div className="ob-art" key={slide} aria-hidden="true">
            {s.art.map((a, i) => <span key={i} className="ob-art__item" style={{ '--i': i }}>{a}</span>)}
          </div>
          <h2 id="ob-title" className="ob-title">{s.title}</h2>
          <p id="ob-body" className="ob-body">{s.body}</p>
          <div className="ob-dots" role="tablist" aria-label="Welcome steps">
            {SLIDES.map((_, i) => (
              <button
                key={i}
                role="tab"
                aria-selected={i === slide}
                aria-label={`Step ${i + 1} of ${SLIDES.length}`}
                className={`ob-dot${i === slide ? ' ob-dot--on' : ''}`}
                onClick={() => setSlide(i)}
              />
            ))}
          </div>
          <div className="ob-actions">
            {slide > 0
              ? <button className="ob-btn" onClick={back}>Back</button>
              : <span />}
            {last ? (
              <div className="ob-actions__end">
                <button className="ob-btn" onClick={finish}>I’ll explore</button>
                <button className="ob-btn ob-btn--primary" onClick={startTour}>Show me around</button>
              </div>
            ) : (
              <button className="ob-btn ob-btn--primary" onClick={next}>Next</button>
            )}
          </div>
        </div>
      </div>
    );
  }

  // Spotlight tour
  const step = tourSteps.current[stepIdx];
  const total = tourSteps.current.length;
  const pad = 8;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const tipW = Math.min(320, vw - 32);
  let tipStyle = { width: tipW, left: (vw - tipW) / 2, top: vh / 2 - 80 };
  if (rect) {
    const below = rect.top + rect.height + pad + 12;
    const roomBelow = vh - below;
    const top = roomBelow > 190 ? below : Math.max(16, rect.top - pad - 12 - 170);
    const left = Math.min(Math.max(16, rect.left + rect.width / 2 - tipW / 2), vw - tipW - 16);
    // Never let the tip leave the screen, even if the target is still
    // scrolling into view or sits right at the bottom of the page.
    tipStyle = { width: tipW, left, top: Math.min(Math.max(16, top), vh - 200) };
  }

  return (
    <div className="ob-tour" aria-live="polite">
      <div className="ob-tour__catch" onMouseDown={finish} />
      {rect && (
        <div
          className="ob-spot"
          style={{
            top: rect.top - pad,
            left: rect.left - pad,
            width: rect.width + pad * 2,
            height: rect.height + pad * 2,
          }}
          aria-hidden="true"
        />
      )}
      <div
        className="ob-tip"
        style={tipStyle}
        role="dialog"
        aria-modal="true"
        aria-labelledby="ob-tip-title"
        tabIndex={-1}
        ref={dialogRef}
      >
        <div className="ob-tip__count">{stepIdx + 1} of {total}</div>
        <h3 id="ob-tip-title" className="ob-tip__title">{step.title}</h3>
        <p className="ob-tip__body">{step.body}</p>
        <div className="ob-actions">
          <button className="ob-btn ob-btn--quiet" onClick={finish}>End tour</button>
          <div className="ob-actions__end">
            {stepIdx > 0 && <button className="ob-btn" onClick={back}>Back</button>}
            <button className="ob-btn ob-btn--primary" onClick={next}>
              {stepIdx === total - 1 ? 'Done' : 'Next'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
