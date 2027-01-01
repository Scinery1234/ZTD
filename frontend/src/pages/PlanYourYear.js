import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, firstSource } from '../api';
import GoogleButton from '../components/GoogleButton';
import { useAuth } from '../context/AuthContext';
import { CoachAuth } from './CoachApp';
import './PlanYourYear.css';

/*
 * Plan your year (/plan): a short guided goal-setting activity for new and
 * existing users. Areas (hats) -> aspiration and why -> one focus (goal or
 * intention) -> a habit they write -> a plan for hard days -> a first step.
 * Each step shows one tip about a happen feature that helps with it; tips
 * can be saved to a "Things to try" list on the final card.
 */

const DRAFT_KEY = 'mh_plan_draft_v1';
const LT_KEY = 'mh_loose_threads';
const MAX_FOCUSES = 6;
const DEFAULT_AREAS = ['Career', 'Health', 'Relationships', 'Family', 'Friends', 'Finances',
  'Home', 'Personal growth', 'Fun & recreation', 'Study'];

// Suggestions for the aspiration step, only for areas we know. Areas the
// person types themselves get none: generic lines read as filler.
const STARTERS = {
  career: ['I feel on top of my work, not behind', 'I finished a project I’m proud of', 'I’m moving towards a job I want'],
  health: ['I have more energy', 'I feel strong in my body', 'I sleep well most nights'],
  relationships: ['My partner and I make real time for each other', 'I feel close to the people I love'],
  family: ['I see my family regularly', 'I’m the parent, child or sibling I want to be'],
  friends: ['I see my friends regularly', 'I keep in touch without feeling guilty'],
  finances: ['I know where my money goes', 'I have a small safety net', 'I pay bills on time'],
  home: ['My home feels calm to come back to', 'I can find things when I need them'],
  'personal growth': ['I’m learning something I care about', 'I read more'],
  'fun & recreation': ['I make time for things I enjoy', 'I finished a creative project'],
  study: ['I keep up without cramming', 'I passed what I set out to'],
};
// The first line someone sees carries on from the ad they tapped (utm_content: goals-1, habits-2…).
const HEADLINES = {
  goals: (y) => `Turn one ${y} goal into a plan`,
  habits: (y) => `Plan one small habit for ${y}`,
  intentions: (y) => `Choose a direction for ${y}`,
};
function adTheme() {
  try {
    const t = (new URLSearchParams(window.location.search).get('utm_content') || '').toLowerCase().split('-')[0];
    return Object.prototype.hasOwnProperty.call(HEADLINES, t) ? t : '';
  } catch { return ''; }
}
const starterFor = (area) => STARTERS[(area || '').trim().toLowerCase()] || [];

// "Meet happen": one feature per step, written for someone who has never
// heard of happen. The first one says what happen is.
const TIPS = {
  hats: { n: 1, title: 'A planner that sorts your life into Hats. Literally.', href: '/app', img: '/plan-tips/hats.png',
    text: 'happen is a productivity app that works with how your mind works best. The areas you just picked would each become a hat. Put one on and you see just that part of your life, its tasks and goals, so you can give it your full attention. The rest waits quietly until you need it.' },
  clarity: { n: 2, title: 'AI coaches, built in', href: '/app?coach=clarity', img: '/plan-tips/coach-clarity.png',
    text: 'happen comes with AI coaches for different jobs. Not sure what you want? The Clarity Compass coach asks one question at a time until it’s clear.' },
  lt: { n: 3, title: 'Loose Threads: a place to park distractions', href: '/app', img: '/plan-tips/loose-threads.png',
    text: 'Other ideas will pop up while you work on your focus. In happen, jot them in Loose Threads, a notepad beside your list, and get back to what you were doing. Sort them later.' },
  daily: { n: 4, title: 'Habits that show up when they’re due', href: '/app', img: '/plan-tips/daily.png',
    text: 'In happen, a habit is a repeating task. It appears on your list on the days it’s due, so you don’t have to remember it. Add ~daily or ~weekly to any task to make it repeat.' },
  action: { n: 5, title: '⚡ Stuck: a button for can’t-start days', href: '/app?coach=action', img: '/plan-tips/stuck.png',
    text: 'Every task in happen has a ⚡ Stuck button. Tap it and a coach shrinks the task until it’s easy to start.' },
  exec: { n: 5, title: 'A coach for when things keep slipping', href: '/app?coach=exec', img: '/plan-tips/coach-exec.png',
    text: 'happen’s Executive Function Coach helps you set up reminders and cues that work with your brain, not against it.' },
  cbt: { n: 5, title: 'A coach for the harsh inner voice', href: '/app?coach=cbt', img: '/plan-tips/coach-cbt.png',
    text: 'When “I always fail at this” shows up, happen’s CBT Coach helps you look at the thought more kindly.' },
  recovery: { n: 5, title: 'A coach for empty-tank days', href: '/app?coach=recovery', img: '/plan-tips/coach-recovery.png',
    text: 'happen’s Recovery Coach helps you rest without guilt and pick back up gently.' },
  charge: { n: 5, title: 'A coach for dread', href: '/app?coach=charge', img: '/plan-tips/coach-charge.png',
    text: 'happen’s Reducing the Charge coach helps the dread settle before you try to act.' },
  plan: { n: 6, title: 'Plan my day: one button each morning', href: '/app', img: '/plan-tips/plan-my-day.png',
    text: 'Each morning in happen, tap Plan my day. Your coach looks at your list and helps you fit today’s steps into a realistic day.' },
  coach: { title: 'Your coach keeps an eye on your goal', href: '/app?coach=guide', img: '/plan-tips/coach-guide.png',
    text: 'Your coach in happen can see your goals. Ask “how am I going?” or ask it to break a goal into steps.' },
};
const TIP_COUNT = 6;
const TIP_NAMES = {
  hats: 'Hats', clarity: 'Clarity Compass', lt: 'Loose Threads', daily: 'Repeating tasks', action: '⚡ Stuck',
  exec: 'Executive Function Coach', cbt: 'CBT Coach', recovery: 'Recovery Coach', charge: 'Reducing the Charge',
  plan: 'Plan my day', coach: 'Your coach',
};
const OBSTACLE_TIP = {
  start: 'action', dread: 'charge', energy: 'recovery', hardonme: 'cbt',
  allornothing: 'cbt', forget: 'exec', dropoff: 'exec',
};

const STEPS = ['areas', 'aspiration', 'focus', 'habit', 'hard', 'first'];
const STEP_TITLES = {
  areas: 'Your areas of life', aspiration: 'Your aspiration', focus: 'Your focus',
  habit: 'Your habit', hard: 'Hard days', first: 'Your first step',
};

const emptyFocus = (firstStepDate) => ({
  area: '', aspiration: '', why: '', focus: '', kind: 'goal', milestones: [],
  habit: '', frequency: 'daily', small: '', obstacle: '', if_then: '', ifThenEdited: false,
  first_step: { text: '', date: firstStepDate || '', time: '' },
});

function loadDraft() {
  try { return JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null'); } catch { return null; }
}
function saveDraft(d) {
  try { localStorage.setItem(DRAFT_KEY, JSON.stringify(d)); } catch { /* ignore */ }
}
function clearDraft() {
  try { localStorage.removeItem(DRAFT_KEY); } catch { /* ignore */ }
}

// Park ideas they didn't pick in one Loose Threads note (one note, to
// keep the list short).
function parkInLooseThreads(lines) {
  if (!lines.length) return false;
  try {
    const notes = JSON.parse(localStorage.getItem(LT_KEY) || '[]');
    const now = Date.now();
    notes.unshift({
      id: now.toString(36) + Math.random().toString(36).slice(2),
      content: `Ideas parked from my year plan\n\n${lines.map((l) => `• ${l}`).join('\n')}`,
      createdAt: now, updatedAt: now, fontSize: 14,
    });
    localStorage.setItem(LT_KEY, JSON.stringify(notes));
    return true;
  } catch { return false; }
}

// For the admin panel: which steps people reach, and (from Start on) the
// name they gave and how far they got. Never what they wrote.
// Each event is counted once per go, so the funnel reads like people.
const tracked = new Set();
const run = { id: null, name: '' };
const newRun = () => {
  run.id = Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
  tracked.forEach((e) => { if (e !== 'view') tracked.delete(e); });
  return run.id;
};
const noStats = () => { try { return !!localStorage.getItem('mh_no_stats'); } catch { return false; } };
const track = (event) => {
  if (tracked.has(event) || noStats()) return;
  tracked.add(event);
  try { api.planEvent(event, run.id ? { run: run.id, name: run.name } : null); } catch { /* never block the activity */ }
};

// Going to Google to sign in leaves the page, so keep what's needed to finish
// (set the plan up, and start the free month if that's what they chose).
const RESUME_KEY = 'mh_plan_resume';
function stashResume(obj) {
  try { localStorage.setItem(RESUME_KEY, JSON.stringify({ ...obj, at: Date.now() })); } catch { /* ignore */ }
}
function takeResume() {
  try {
    const v = JSON.parse(localStorage.getItem(RESUME_KEY) || 'null');
    localStorage.removeItem(RESUME_KEY);
    return v && Date.now() - v.at < 30 * 60 * 1000 ? v : null;
  } catch { return null; }
}

function Tip({ id, saved, onToggle, children }) {
  const tip = TIPS[id];
  if (!tip) return null;
  const on = saved.includes(id);
  return (
    <aside className="pyy-tip">
      <p className="pyy-tip__kicker">Meet happen{tip.n ? ` · ${tip.n} of ${TIP_COUNT}` : ''}</p>
      <h2 className="pyy-tip__title">{tip.title}</h2>
      <p className="pyy-tip__text">{tip.text}</p>
      <img className="pyy-tip__img" src={tip.img} alt={`Screenshot of ${TIP_NAMES[id]} in happen`} loading="lazy" />
      {children}
      <button type="button" className={`pyy-tip__save${on ? ' pyy-tip__save--on' : ''}`}
        onClick={() => onToggle(id)} aria-pressed={on}>
        {on ? '✓ Saved to try' : '+ Try later'}
      </button>
    </aside>
  );
}

function Chip({ on, onClick, children, disabled }) {
  return (
    <button type="button" className={`pyy-chip${on ? ' pyy-chip--on' : ''}`}
      onClick={onClick} aria-pressed={!!on} disabled={disabled}>{children}</button>
  );
}

function dateLabel(iso) {
  if (!iso) return '';
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso
    : d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
}

function PlanCard({ plan, year }) {
  return (
    <div className="pyy-card">
      <h2 className="pyy-card__title">My {year} plan</h2>
      {plan.focuses.map((f, i) => (
        <section key={i} className="pyy-card__focus">
          <div className="pyy-card__area">{f.area}</div>
          {f.aspiration && <p className="pyy-card__aspiration">“{f.aspiration}”</p>}
          {f.why && <p className="pyy-card__why">Why: {f.why}</p>}
          <dl className="pyy-card__list">
            <dt>{f.kind === 'intention' ? 'Direction' : 'Goal'}</dt><dd>{f.focus}</dd>
            {f.milestones && f.milestones.length > 0 && (
              <><dt>Milestones</dt><dd>{f.milestones.join(' → ')}</dd></>
            )}
            {f.habit && (<><dt>Habit ({f.frequency})</dt><dd>{f.habit}{f.small ? ` · bad day: ${f.small}` : ''}</dd></>)}
            {f.if_then && (<><dt>Hard days</dt><dd>{f.if_then}</dd></>)}
            {f.first_step && f.first_step.text && (
              <><dt>First step</dt><dd>{f.first_step.text}{f.first_step.date ? ` · ${dateLabel(f.first_step.date)}` : ''}{f.first_step.time ? ` ${f.first_step.time}` : ''}</dd></>
            )}
          </dl>
        </section>
      ))}
    </div>
  );
}

export function PlanYourYear({ user }) {
  const [meta, setMeta] = useState(null);
  const [loadError, setLoadError] = useState('');
  const draft = useMemo(loadDraft, []);
  const [step, setStep] = useState('intro');   // the intro offers to resume a draft
  const [areas, setAreas] = useState(draft?.areas || null);
  const [focuses, setFocuses] = useState(draft?.focuses || []);
  const [f, setF] = useState(draft?.f || null);
  const [tried, setTried] = useState(draft?.tried || []);
  const [morning, setMorning] = useState(draft?.morning || false);
  const [parked, setParked] = useState(draft?.parked || []);
  const [ideas, setIdeas] = useState(draft?.ideas || null);   // focus ideas for current aspiration
  const [parkOthers, setParkOthers] = useState(true);
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const [habitHelp, setHabitHelp] = useState(null);
  const [habitChecked, setHabitChecked] = useState(false);
  const [customArea, setCustomArea] = useState('');
  const [result, setResult] = useState(null);
  const [name, setName] = useState(draft?.name || '');
  run.name = name.trim();
  if (!run.id && draft?.run) run.id = draft.run;
  const [email, setEmail] = useState('');
  const [oneTap, setOneTap] = useState(!!draft?.oneTap);   // started by tapping one area on the first screen
  const [wantSetup, setWantSetup] = useState(false);   // signed out, chose "set it up in happen"
  const [trialOpen, setTrialOpen] = useState(false);
  const trialShown = useRef(false);

  useEffect(() => {
    api.getPlan().then((m) => {
      setMeta(m);
      setAreas((cur) => cur || (m.hats || []).map((h) => h.name).filter((n) => n !== 'Main Hat'));
      setF((cur) => cur || emptyFocus(m.first_step_date));
      setName((cur) => cur || m.first_name || '');
    }).catch((e) => setLoadError(e.message || 'Couldn’t load. Please refresh.'));
  }, []);

  // At the end, offer a free month of Premium once (a pop-up over the plan).
  useEffect(() => {
    if (step !== 'done' || !result || trialShown.current || !meta?.trial_offer?.available) return undefined;
    trialShown.current = true;
    const t = setTimeout(() => { setTrialOpen(true); track('trial_offer'); }, 700);
    return () => clearTimeout(t);
  }, [step, result, meta]);

  // Keep progress so leaving and coming back resumes where they were.
  useEffect(() => {
    if (step === 'done' || step === 'intro') return;
    saveDraft({ step, areas, focuses, f, tried, morning, parked, ideas, name, oneTap, run: run.id });
  }, [step, areas, focuses, f, tried, morning, parked, ideas, name, oneTap]);

  // Signed out and chose "Set it up in happen": once they've signed up or
  // in, build the plan in their account.
  useEffect(() => {
    if (!user || !wantSetup || !result || result.created) return;
    setWantSetup(false);
    track('account_created');
    const go2 = result.claimToken
      ? api.claimPlan(result.claimToken)
      : api.savePlan({ areas: result.plan.areas, focuses: result.plan.focuses, morning_reminder: morning });
    go2.then((res) => { track('claimed'); setResult((r) => ({ ...r, ...res, created: res.created || {} })); })
      .catch((e) => setErr(e.message || 'Couldn’t set it up just now. Please try again.'));
  }, [user, wantSetup, result, morning]);

  const toggleTip = useCallback((id) => setTried((t) => {
    if (t.includes(id)) return t.filter((x) => x !== id);
    track('tip_saved');
    return [...t, id];
  }), []);
  const setField = (k, v) => setF((cur) => ({ ...cur, [k]: v }));
  const year = meta?.year || new Date().getFullYear() + 1;
  const hatByName = (name) => (meta?.hats || []).find((h) => h.name.toLowerCase() === (name || '').toLowerCase());

  const allAreaChoices = useMemo(() => {
    const names = [...(meta?.hats || []).map((h) => h.name).filter((n) => n !== 'Main Hat')];
    DEFAULT_AREAS.forEach((a) => { if (!names.some((n) => n.toLowerCase() === a.toLowerCase())) names.push(a); });
    (areas || []).forEach((a) => { if (!names.some((n) => n.toLowerCase() === a.toLowerCase())) names.push(a); });
    return names;
  }, [meta, areas]);

  const go = (s) => {
    setErr(''); setStep(s); window.scrollTo(0, 0);
    if (STEPS.includes(s)) track(`step:${s}`);
  };

  const fetchIdeas = useCallback(async () => {
    if (!meta?.ai) { setIdeas([]); return; }
    setBusy('ideas'); setErr('');
    try {
      const res = await api.planFocusIdeas({ area: f.area, aspiration: f.aspiration, why: f.why });
      setIdeas(res.ideas || []);
      if ((res.ideas || []).length) track('ai_focus_ideas');
      if (res.error) setErr(res.error);
    } catch (e) {
      setIdeas([]); setErr('Couldn’t get ideas just now. Write your own, or try again.');
    } finally { setBusy(''); }
  }, [meta, f]);

  const pickIdea = (i) => setF((cur) => ({ ...cur, focus: i.focus, kind: i.kind, milestones: i.milestones || [] }));

  const askHabitIdeas = async (withHabit) => {
    setBusy('habit'); setErr('');
    try {
      const res = await api.planHabitHelp({ focus: f.focus, aspiration: f.aspiration, habit: withHabit ? f.habit : '' });
      setHabitHelp(res);
      if (!withHabit) track('ai_habit_ideas');
      else if (res && res.too_big) track('habit_too_big');
      return res;
    } catch {
      setErr('Couldn’t get ideas just now.');
      return null;
    } finally { setBusy(''); }
  };

  const nextFromHabit = async () => {
    if (meta?.ai && f.habit.trim() && !habitChecked) {
      setHabitChecked(true);
      const res = await askHabitIdeas(true);
      if (res && res.too_big) return;          // show the gentle note first
    }
    setHabitHelp(null);
    go('hard');
  };

  const chooseObstacle = (key) => setF((cur) => ({
    ...cur, obstacle: key,
    if_then: cur.ifThenEdited ? cur.if_then : (meta?.obstacles?.[key]?.if_then || ''),
  }));

  const leaveFocus = () => {
    // Park the focus ideas they didn't choose.
    if (parkOthers && ideas && ideas.length > 1) {
      const others = ideas.filter((i) => i.focus !== f.focus).map((i) => `${f.area}: ${i.focus}`);
      setParked((p) => [...p, ...others]);
    }
    go('habit');
  };

  const startAnother = (area) => {
    track('another_focus');
    setFocuses((all) => [...all, f]);
    const next = emptyFocus(meta?.first_step_date);
    if (typeof area === 'string') {
      next.area = area;
      setAreas((cur) => (cur.some((a) => a.toLowerCase() === area.toLowerCase()) ? cur : [...cur, area]));
    }
    setF(next);
    setIdeas(null); setHabitHelp(null); setHabitChecked(false);
    go('aspiration');
  };

  const finish = async () => {
    const all = [...focuses, f];
    if (!user) {
      // No account needed: show the plan, and offer to email it.
      setFocuses(all);
      if (parked.length) parkInLooseThreads(parked);
      setResult({ plan: { areas, focuses: all }, year, parked: parked.length });
      track('finish');
      go('email');
      return;
    }
    setBusy('save'); setErr('');
    try {
      const res = await api.savePlan({ areas, focuses: all, morning_reminder: morning });
      if (parked.length) parkInLooseThreads(parked);
      setResult({ ...res, parked: parked.length });
      setFocuses(all);
      clearDraft();
      track('finish');
      go('done');
    } catch (e) {
      setErr(e.message || 'Couldn’t save your plan. Please try again.');
    } finally { setBusy(''); }
  };

  const sendEmail = async (to) => {
    setBusy('email'); setErr('');
    try {
      const res = await api.emailPlan({ name, email: to, areas: result.plan.areas,
        focuses: result.plan.focuses, morning_reminder: morning });
      track('emailed');
      setResult((r) => ({ ...r, emailedTo: to, claimToken: res.claim_token || r.claimToken }));
      clearDraft();
      go('done');
    } catch (e) {
      setErr(e.message || 'Couldn’t send it just now. Please try again.');
    } finally { setBusy(''); }
  };

  // New here: the first tap is an answer, so nothing stands between the ad and starting.
  const [fresh, setFresh] = useState(false);   // chose Start over
  const firstTime = !user && !meta?.saved && (fresh || !(draft && draft.step && draft.step !== 'intro'));
  const startWith = (area) => {
    const a = area.trim();
    if (!a) return;
    newRun();
    track('start'); track('step:areas');
    setOneTap(true); setAreas([a]); setIdeas(null);
    setF({ ...emptyFocus(meta?.first_step_date), area: a });
    go('aspiration');
  };

  const restart = () => {
    setOneTap(false);
    if (!user && !meta?.saved) {   // back to the first screen, where a tap starts again
      clearDraft(); setFocuses([]); setParked([]); setHabitHelp(null); setHabitChecked(false); setResult(null);
      setFresh(true); setErr(''); setStep('intro'); window.scrollTo(0, 0);
      return;
    }
    newRun();
    track('start');
    clearDraft();
    setFocuses([]); setF(emptyFocus(meta?.first_step_date)); setIdeas(null); setParked([]);
    setHabitHelp(null); setHabitChecked(false); setResult(null);
    setAreas((meta?.hats || []).map((h) => h.name).filter((n) => n !== 'Main Hat'));
    go('areas');
  };

  if (loadError) return <div className="pyy-wrap"><p className="pyy-error">{loadError}</p></div>;
  if (!meta || !f || !areas) return <div className="pyy-wrap"><p className="pyy-muted">Loading…</p></div>;

  const firstName = name.trim().split(' ')[0] || '';
  const stepIndex = STEPS.indexOf(step);
  const focusNo = focuses.length + 1;
  const usedAreas = focuses.map((x) => x.area.toLowerCase());
  const hat = hatByName(f.area);
  const hatGoals = hat ? hat.goals : [];
  const hatFull = hat && hatGoals.length >= (meta.max_goals_per_hat || 3);

  const header = stepIndex >= 0 && (
    <div className="pyy-progress">
      <div className="pyy-progress__label">
        {STEP_TITLES[step]}{focusNo > 1 && stepIndex > 0 ? ` · focus ${focusNo}` : ''}
        <span>{stepIndex + 1} of {STEPS.length}</span>
      </div>
      <div className="pyy-progress__bar"><span style={{ width: `${((stepIndex + 1) / STEPS.length) * 100}%` }} /></div>
    </div>
  );

  const nav = (back, next, nextLabel = 'Next', disabled = false) => (
    <div className="pyy-nav">
      {back ? <button type="button" className="pyy-btn pyy-btn--quiet" onClick={back}>← Back</button> : <span />}
      <button type="button" className="pyy-btn" onClick={next} disabled={disabled || !!busy}>
        {busy ? 'One moment…' : nextLabel}
      </button>
    </div>
  );

  let body = null;
  if (step === 'intro' && firstTime) {
    const theme = adTheme();
    body = (
      <div className="pyy-start">
        <h1>{theme ? HEADLINES[theme](year) : `Plan your ${year}`}</h1>
        <p className="pyy-lead">You’ll leave with one {theme === 'intentions' ? 'direction' : 'goal'}, a habit with a version for bad days, and a first step with a date on it.</p>
        <p className="pyy-start__ask" id="pyy-ask">Which part of life do you want to start with?</p>
        <div className="pyy-chips" role="group" aria-labelledby="pyy-ask">
          {DEFAULT_AREAS.map((a) => <Chip key={a} onClick={() => startWith(a)}>{a}</Chip>)}
        </div>
        <form className="pyy-add" onSubmit={(e) => { e.preventDefault(); startWith(customArea); setCustomArea(''); }}>
          <input className="pyy-input" value={customArea} maxLength={40} aria-label="Something else"
            onChange={(e) => setCustomArea(e.target.value)} placeholder="Something else" />
          <button type="submit" className="pyy-btn pyy-btn--quiet" disabled={!customArea.trim()}>Start</button>
        </form>
        <p className="pyy-muted pyy-small">Free, about 15 minutes, no account needed.</p>
      </div>
    );
  } else if (step === 'intro') {
    body = (
      <div className="pyy-intro">
        <div className="pyy-hero" aria-hidden="true">🎯</div>
        <h1>Plan your {year}</h1>
        <p className="pyy-lead">A short goal-setting activity, about 15 minutes. You’ll pick what matters, choose one focus,
          make it small enough to keep, and plan for the hard days. No account needed.</p>
        {!oneTap && (
          <>
            <label className="pyy-label pyy-label--center" htmlFor="pyy-name">What should I call you?</label>
            <input id="pyy-name" className="pyy-input pyy-input--name" maxLength={40} value={name} autoComplete="given-name"
              onChange={(e) => setName(e.target.value)} placeholder="Your name" />
          </>
        )}
        {meta.saved && (
          <>
            <p className="pyy-muted">You made a plan on {new Date(meta.saved_at).toLocaleDateString()}.</p>
            <PlanCard plan={meta.saved} year={meta.saved.year || year} />
          </>
        )}
        <div className="pyy-nav pyy-nav--center">
          {draft && draft.step && draft.step !== 'intro'
            ? (<><button type="button" className="pyy-btn pyy-btn--quiet" onClick={restart} disabled={!oneTap && !name.trim()}>Start over</button>
                <button type="button" className="pyy-btn" disabled={!oneTap && !name.trim()} onClick={() => { if (!run.id) newRun(); track('resume'); go(draft.step); }}>Carry on where I left off</button></>)
            : <button type="button" className="pyy-btn" disabled={!name.trim()} onClick={() => { newRun(); track('start'); go('areas'); }}>{meta.saved ? 'Make a new plan' : 'Start'}</button>}
        </div>
      </div>
    );
  } else if (step === 'areas') {
    body = (
      <>
        <h1>{firstName ? `${firstName}, which` : 'Which'} parts of life do you want to look after in {year}?</h1>
        <p className="pyy-muted">Pick 2 to 4.{user ? ' They become your hats in happen.' : ''}</p>
        <div className="pyy-chips">
          {allAreaChoices.map((a) => {
            const on = areas.some((x) => x.toLowerCase() === a.toLowerCase());
            return <Chip key={a} on={on} onClick={() => setAreas((cur) => (on ? cur.filter((x) => x.toLowerCase() !== a.toLowerCase()) : [...cur, a]))}>{a}</Chip>;
          })}
        </div>
        <form className="pyy-add" onSubmit={(e) => { e.preventDefault(); const v = customArea.trim(); if (v && !areas.includes(v)) setAreas([...areas, v]); setCustomArea(''); }}>
          <input className="pyy-input" value={customArea} maxLength={40} onChange={(e) => setCustomArea(e.target.value)} placeholder="Add your own" />
          <button type="submit" className="pyy-btn pyy-btn--quiet" disabled={!customArea.trim()}>Add</button>
        </form>
        {nav(() => go('intro'), () => { if (!f.area) setField('area', areas[0]); go('aspiration'); }, 'Next', areas.length === 0)}
        <Tip id="hats" saved={tried} onToggle={toggleTip} />
      </>
    );
  } else if (step === 'aspiration') {
    body = (
      <>
        {oneTap && focusNo === 1
          ? <h1>{f.area} in {year}</h1>
          : <h1>{focusNo === 1 ? 'Which area matters most right now?' : 'Which area next?'}</h1>}
        {!(oneTap && focusNo === 1) && <div className="pyy-chips">
          {areas.map((a) => (
            <Chip key={a} on={f.area === a} disabled={usedAreas.includes(a.toLowerCase())}
              onClick={() => { setField('area', a); setIdeas(null); }}>{a}</Chip>
          ))}
        </div>}
        {f.area && (
          <>
            <label className="pyy-label" htmlFor="pyy-asp">A year from now, what would you love to be true?</label>
            <div className="pyy-chips pyy-chips--small">
              {starterFor(f.area).map((s) => <Chip key={s} on={f.aspiration === s} onClick={() => { setField('aspiration', s); setIdeas(null); }}>{s}</Chip>)}
            </div>
            <textarea id="pyy-asp" className="pyy-input" rows={2} maxLength={300} value={f.aspiration}
              onChange={(e) => { setField('aspiration', e.target.value); setIdeas(null); }}
              placeholder="In your own words" />
            <label className="pyy-label" htmlFor="pyy-why">Why does that matter to you?</label>
            <input id="pyy-why" className="pyy-input" maxLength={300} value={f.why}
              onChange={(e) => setField('why', e.target.value)} placeholder="One line is plenty" />
          </>
        )}
        {nav(() => go(focuses.length ? 'first' : (oneTap ? 'intro' : 'areas')),
          () => { go('focus'); if (ideas === null) fetchIdeas(); }, 'Next', !f.area || !f.aspiration.trim())}
        <Tip id="clarity" saved={tried} onToggle={toggleTip} />
      </>
    );
  } else if (step === 'focus') {
    body = (
      <>
        <h1>What will you focus on?</h1>
        <p className="pyy-muted">Something you’ll <em>do</em> that moves you towards “{f.aspiration}”.</p>
        {busy === 'ideas' && <p className="pyy-muted">Drafting a few ideas…</p>}
        {ideas && ideas.length > 0 && (
          <div className="pyy-options" role="radiogroup" aria-label="Focus ideas">
            {ideas.map((i) => (
              <button type="button" key={i.focus} role="radio" aria-checked={f.focus === i.focus}
                className={`pyy-option${f.focus === i.focus ? ' pyy-option--on' : ''}`} onClick={() => pickIdea(i)}>
                <strong>{i.focus}</strong>
                <span>{i.kind === 'intention' ? 'A direction' : `A finish line${i.milestones.length ? ` · ${i.milestones.length} milestone${i.milestones.length === 1 ? '' : 's'}` : ''}`}</span>
              </button>
            ))}
          </div>
        )}
        <label className="pyy-label" htmlFor="pyy-focus">{ideas && ideas.length ? 'Edit it, or write your own' : 'Your focus'}</label>
        <input id="pyy-focus" className="pyy-input" maxLength={200} value={f.focus}
          onChange={(e) => setField('focus', e.target.value)} placeholder="e.g. Walk three times a week" />
        <div className="pyy-chips pyy-chips--small">
          <Chip on={f.kind === 'goal'} onClick={() => setField('kind', 'goal')}>Finish line (a goal)</Chip>
          <Chip on={f.kind === 'intention'} onClick={() => setField('kind', 'intention')}>Direction (an intention)</Chip>
        </div>
        {f.kind === 'goal' && (
          <div className="pyy-milestones">
            <span className="pyy-label">Milestones across the year (optional)</span>
            {f.milestones.map((m, i) => (
              <div key={i} className="pyy-row">
                <input className="pyy-input" value={m} maxLength={200}
                  onChange={(e) => setField('milestones', f.milestones.map((x, j) => (j === i ? e.target.value : x)))} />
                <button type="button" className="pyy-x" aria-label="Remove milestone"
                  onClick={() => setField('milestones', f.milestones.filter((_, j) => j !== i))}>✕</button>
              </div>
            ))}
            {f.milestones.length < 5 && (
              <button type="button" className="pyy-link" onClick={() => setField('milestones', [...f.milestones, ''])}>+ Add a milestone</button>
            )}
          </div>
        )}
        {hatFull && (
          <p className="pyy-note">“{hat.name}” already has {hatGoals.length} active goals. This one will be added as tasks; archive a goal later to make room.</p>
        )}
        {ideas && ideas.length > 1 && (
          <label className="pyy-check">
            <input type="checkbox" checked={parkOthers} onChange={(e) => setParkOthers(e.target.checked)} />
            Park the ideas I didn’t pick in Loose Threads
          </label>
        )}
        {meta.ai && !busy && ideas !== null && (
          <button type="button" className="pyy-link" onClick={fetchIdeas}>↻ Different ideas</button>
        )}
        {err && <p className="pyy-error">{err}</p>}
        {nav(() => go('aspiration'), leaveFocus, 'Next', !f.focus.trim())}
        <Tip id="lt" saved={tried} onToggle={toggleTip} />
      </>
    );
  } else if (step === 'habit') {
    body = (
      <>
        <h1>What’s one small thing you’ll do regularly?</h1>
        <p className="pyy-muted">For “{f.focus}”. Tie it to something you already do, like “after breakfast, a 10-minute walk”.</p>
        <input className="pyy-input" maxLength={200} value={f.habit}
          onChange={(e) => { setField('habit', e.target.value); setHabitChecked(false); }} placeholder="Your habit" />
        <div className="pyy-chips pyy-chips--small">
          <Chip on={f.frequency === 'daily'} onClick={() => setField('frequency', 'daily')}>Daily</Chip>
          <Chip on={f.frequency === 'weekly'} onClick={() => setField('frequency', 'weekly')}>Weekly</Chip>
        </div>
        <label className="pyy-label" htmlFor="pyy-small">And on a bad day, the two-minute version?</label>
        <input id="pyy-small" className="pyy-input" maxLength={200} value={f.small}
          onChange={(e) => setField('small', e.target.value)} placeholder="e.g. walk to the letterbox" />
        {meta.ai && (
          <button type="button" className="pyy-link" onClick={() => askHabitIdeas(false)} disabled={!!busy}>
            {busy === 'habit' ? 'Thinking…' : 'Help me think of one'}
          </button>
        )}
        {habitHelp && (habitHelp.note || (habitHelp.ideas || []).length > 0) && (
          <div className="pyy-coach">
            {habitHelp.note && <p>{habitHelp.note}</p>}
            {(habitHelp.ideas || []).map((i) => (
              <button type="button" key={i.habit} className="pyy-option"
                onClick={() => { setF((cur) => ({ ...cur, habit: i.habit, small: i.small || cur.small })); setHabitHelp(null); setHabitChecked(true); }}>
                <strong>{i.habit}</strong>{i.small && <span>Bad day: {i.small}</span>}
              </button>
            ))}
            {habitHelp.too_big && <button type="button" className="pyy-link" onClick={() => { setHabitHelp(null); go('hard'); }}>Keep mine</button>}
          </div>
        )}
        {err && <p className="pyy-error">{err}</p>}
        {nav(() => go('focus'), nextFromHabit, 'Next', !f.habit.trim())}
        <Tip id="daily" saved={tried} onToggle={toggleTip} />
      </>
    );
  } else if (step === 'hard') {
    const tipId = OBSTACLE_TIP[f.obstacle];
    body = (
      <>
        <h1>What usually gets in the way?</h1>
        <div className="pyy-chips">
          {Object.entries(meta.obstacles || {}).map(([k, o]) => (
            <Chip key={k} on={f.obstacle === k} onClick={() => chooseObstacle(k)}>{o.label}</Chip>
          ))}
        </div>
        <label className="pyy-label" htmlFor="pyy-ifthen">Your plan for that day</label>
        <textarea id="pyy-ifthen" className="pyy-input" rows={2} maxLength={300} value={f.if_then}
          onChange={(e) => setF((cur) => ({ ...cur, if_then: e.target.value, ifThenEdited: true }))}
          placeholder="If …, then I’ll …" />
        <p className="pyy-muted pyy-small">Missing a day isn’t failing. Just start again with the small version.</p>
        {nav(() => go('habit'), () => go('first'), 'Next', !f.if_then.trim())}
        {tipId && <Tip id={tipId} saved={tried} onToggle={toggleTip} />}
      </>
    );
  } else if (step === 'first') {
    // Up to MAX_FOCUSES goals: after each one, offer another area.
    const used = [...focuses.map((x) => x.area), f.area].map((a) => (a || '').toLowerCase());
    const offerArea = focuses.length + 1 < MAX_FOCUSES;
    const picked = areas.filter((a) => !used.includes(a.toLowerCase()));
    const otherAreas = (picked.length ? picked
      : DEFAULT_AREAS.filter((a) => !used.includes(a.toLowerCase())).slice(0, 6));
    body = (
      <>
        <h1>What’s your very first step?</h1>
        <p className="pyy-muted">Something small for the first week, on a real day.</p>
        <input className="pyy-input" maxLength={200} value={f.first_step.text}
          onChange={(e) => setField('first_step', { ...f.first_step, text: e.target.value })}
          placeholder="e.g. find my walking shoes" />
        <div className="pyy-row">
          <input type="date" className="pyy-input" value={f.first_step.date} aria-label="Day"
            onChange={(e) => setField('first_step', { ...f.first_step, date: e.target.value })} />
          <input type="time" className="pyy-input" value={f.first_step.time} aria-label="Time (optional)"
            onChange={(e) => setField('first_step', { ...f.first_step, time: e.target.value })} />
        </div>
        <label className="pyy-check pyy-check--inline">
          <input type="checkbox" checked={morning} onChange={(e) => setMorning(e.target.checked)} />
          Remind me each morning
        </label>
        {err && <p className="pyy-error">{err}</p>}
        {offerArea && (
          <section className="pyy-another">
            <h2>Another area?</h2>
            <p className="pyy-muted">Set a goal for another part of your life, up to {MAX_FOCUSES} in all.</p>
            <div className="pyy-chips pyy-chips--small">
              {otherAreas.map((a) => (
                <Chip key={a} onClick={() => startAnother(a)} disabled={!f.first_step.text.trim() || !!busy}>+ {a}</Chip>
              ))}
            </div>
            {!f.first_step.text.trim() && <p className="pyy-muted pyy-another__hint">Add your first step above first.</p>}
          </section>
        )}
        <div className="pyy-nav">
          <button type="button" className="pyy-btn pyy-btn--quiet" onClick={() => go('hard')}>← Back</button>
          <span className="pyy-nav__right">
            <button type="button" className="pyy-btn" onClick={finish} disabled={!f.first_step.text.trim() || !!busy}>
              {busy === 'save' ? 'Setting it up…' : (user ? 'Finish and set it up' : 'Finish')}
            </button>
          </span>
        </div>
        <Tip id="plan" saved={tried} onToggle={toggleTip} />
      </>
    );
  } else if (step === 'email' && result) {
    body = (
      <>
        <h1>{firstName ? `Nice work, ${firstName}.` : 'Nice work.'} Where should we send your plan?</h1>
        <p className="pyy-muted">We’ll email you your plan so it’s there when you need it. We won’t send anything else unless you create an account.</p>
        <form onSubmit={(e) => { e.preventDefault(); if (email.trim()) sendEmail(email.trim()); }}>
          {oneTap && (
            <input className="pyy-input pyy-input--first" maxLength={40} value={name} autoComplete="given-name" aria-label="Your name (optional)"
              onChange={(e) => setName(e.target.value)} placeholder="Your name (optional)" />
          )}
          <input className="pyy-input" type="email" autoComplete="email" value={email} required aria-label="Your email"
            onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" />
          {err && <p className="pyy-error">{err}</p>}
          <div className="pyy-nav">
            <button type="button" className="pyy-link" onClick={() => { clearDraft(); go('done'); }}>Skip, just show me my plan</button>
            <button type="submit" className="pyy-btn" disabled={!email.trim() || !!busy}>
              {busy === 'email' ? 'Sending…' : 'Email me my plan'}
            </button>
          </div>
        </form>
        <PlanCard plan={result.plan} year={year} />
      </>
    );
  } else if (step === 'done' && result) {
    const c = result.created;
    const setUp = !!c;
    body = (
      <>
        <h1>{firstName ? `${firstName}, here’s your ${year} plan` : `Your ${year} plan`}</h1>
        {result.emailedTo && <p className="pyy-note pyy-note--ok">Sent to {result.emailedTo}. Check your inbox (and spam, just in case).</p>}
        <PlanCard plan={result.plan} year={result.year || year} />
        {setUp && (
          <p className="pyy-muted">
            Set up in happen: {c.goals?.length || 0} goal{c.goals?.length === 1 ? '' : 's'}, {c.tasks?.length || 0} task{c.tasks?.length === 1 ? '' : 's'}
            {c.hats?.length ? `, ${c.hats.length} new hat${c.hats.length === 1 ? '' : 's'}` : ''}
            {result.parked ? `, and your other ideas parked in Loose Threads` : ''}.
            Your coach will check in on your goals each week.
          </p>
        )}
        {(result.notes || []).map((n) => <p key={n} className="pyy-note">{n}</p>)}
        {err && <p className="pyy-error">{err}</p>}
        {!setUp && (
          <section className="pyy-setup">
            <h2>Want help keeping it going?</h2>
            <p className="pyy-muted">happen can set this up for you: your goal, your habit, your first step on the calendar,
              and a gentle weekly check-in. Free to start. No pressure: your plan is yours either way.</p>
            {!wantSetup
              ? <button type="button" className="pyy-btn" onClick={() => setWantSetup(true)}>Set it up in happen</button>
              : (user
                ? <p className="pyy-muted">Setting it up…</p>
                : <CoachAuth embedded logo="🎯" title="Set up your plan" tagline="Create a free account, or sign in if you have one."
                    onBeforeGoogle={() => stashResume({ intent: 'setup', plan: result.plan, claimToken: result.claimToken, morning })}
                    startMode="register" initialName={name} initialEmail={result.emailedTo || email} />)}
          </section>
        )}
        {setUp && <Tip id="coach" saved={tried} onToggle={toggleTip} />}
        {tried.length > 0 && (
          <section className="pyy-try">
            <h2>Things to try</h2>
            <ul>
              {tried.map((id) => TIPS[id] && (
                <li key={id}><a href={TIPS[id].href}>{TIP_NAMES[id]}</a> <span>{TIPS[id].text}</span></li>
              ))}
            </ul>
          </section>
        )}
        <div className="pyy-nav pyy-nav--center">
          <button type="button" className="pyy-btn pyy-btn--quiet" onClick={() => { track('print'); window.print(); }}>Print or save</button>
          {user && !result.emailedTo && (
            <button type="button" className="pyy-btn pyy-btn--quiet" disabled={!!busy}
              onClick={() => sendEmail(user.email)}>{busy === 'email' ? 'Sending…' : 'Email me a copy'}</button>
          )}
          {setUp && <a className="pyy-btn" href="/app" onClick={() => track('open_app')}>Open happen</a>}
        </div>
      </>
    );
  }

  return (
    <div className="pyy-wrap">
      {header}
      <main className="pyy-main">{body}</main>
      {trialOpen && result && (
        <TrialOffer offer={meta.trial_offer} user={user} name={name}
          email={result.emailedTo || email} plan={result.plan} claimToken={result.claimToken}
          morning={morning} onClose={() => setTrialOpen(false)} />
      )}
    </div>
  );
}

// The free Premium month: a pop-up at the end of the activity. Card through
// Stripe; nothing is charged for 30 days; renews unless cancelled.
function TrialOffer({ offer, user, name, email: givenEmail, plan, claimToken, morning, onClose }) {
  const [email, setEmail] = useState(givenEmail || '');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [signIn, setSignIn] = useState(false);
  const ends = new Date(Date.now() + (offer.days || 30) * 864e5)
    .toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  const keepToken = (t) => {
    if (!t) return;
    try { localStorage.setItem('mh_token', t); sessionStorage.removeItem('mh_token'); } catch { /* ignore */ }
  };
  const [password, setPassword] = useState('');
  const [signedIn, setSignedIn] = useState(!!user);
  const start = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try {
      if (signIn && !signedIn) {
        // Already has an account: sign in here, put the plan in it, then go on.
        const r = await api.login(email.trim(), password);
        keepToken(r.token || r.access_token);
        setSignedIn(true); setSignIn(false);
        try {
          if (claimToken) await api.claimPlan(claimToken);
          else await api.savePlan({ areas: plan.areas, focuses: plan.focuses, morning_reminder: morning });
        } catch { /* already set up: fine */ }
        track('account_created');
      }
      const res = await api.planTrial({ email: email.trim(), name, areas: plan.areas, focuses: plan.focuses,
        claim_token: claimToken || '', morning_reminder: morning });
      keepToken(res.token);
      track('trial_checkout');
      window.location.href = res.url;
    } catch (ex) {
      keepToken(ex.data?.token);
      setSignIn(!!ex.data?.sign_in);
      setErr(ex.message || 'Something went wrong. Please try again.');
      setBusy(false);
    }
  };
  return (
    <div className="pyy-modal" role="dialog" aria-modal="true" aria-labelledby="pyy-trial-title"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <form className="pyy-modal__card" onSubmit={start}>
        <button type="button" className="pyy-modal__close" aria-label="Close" onClick={onClose}>×</button>
        <p className="pyy-tip__kicker">A gift for finishing</p>
        <h2 id="pyy-trial-title">Try happen Premium free for {offer.days || 30} days</h2>
        <p className="pyy-muted">We’ll set your plan up in happen, with everything Premium has:</p>
        <ul className="pyy-modal__list">
          <li>Your plan in happen: hats, goals, habits and first steps</li>
          {(offer.features || []).slice(0, 4).map((x) => <li key={x}>{x}</li>)}
        </ul>
        {!signedIn && (
          <>
            <GoogleButton next="/plan" label="Continue with Google"
              onBeforeLeave={() => { track('trial_checkout'); stashResume({ intent: 'trial', plan, claimToken, morning, name }); }} />
            <label className="pyy-label" htmlFor="pyy-trial-email">Your email</label>
            <input id="pyy-trial-email" className="pyy-input" type="email" autoComplete="email" required
              value={email} onChange={(e) => { setEmail(e.target.value); setSignIn(false); }} placeholder="you@example.com" />
          </>
        )}
        {signIn && !signedIn && (
          <>
            <p className="pyy-muted pyy-modal__note">You already have a happen account. Sign in to start your free month:</p>
            <label className="pyy-label" htmlFor="pyy-trial-pw">Password</label>
            <input id="pyy-trial-pw" className="pyy-input" type="password" autoComplete="current-password" required
              value={password} onChange={(e) => setPassword(e.target.value)} />
            <a className="pyy-modal__forgot" href="/app#login">Forgot password?</a>
          </>
        )}
        {err && !(signIn && !password && /already have/.test(err)) && <p className="pyy-error">{err}</p>}
        <button type="submit" className="pyy-btn pyy-modal__go"
          disabled={busy || (!signedIn && !email.trim()) || (signIn && !signedIn && !password)}>
          {busy ? 'One moment…' : (signIn && !signedIn ? 'Sign in and start my free month' : 'Start my free month')}
        </button>
        <p className="pyy-modal__fine">
          Free until {ends}, then {offer.price || '$19 a month'}. Add a card now; you won’t be charged until then.
          We’ll email you 3 days before. Cancel any time in Account → Manage billing.
        </p>
        <button type="button" className="pyy-link pyy-modal__no" onClick={onClose}>No thanks</button>
      </form>
    </div>
  );
}

// Back from Google sign-in: set the plan up in their account, then (if they
// chose the free month) go straight on to checkout.
function ResumeAfterGoogle({ resume }) {
  const [state, setState] = useState({ msg: 'Setting up your plan…', err: '', res: null });
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    (async () => {
      let res = null;
      try {
        if (resume.claimToken) res = await api.claimPlan(resume.claimToken);
        else if (resume.plan) res = await api.savePlan({ areas: resume.plan.areas, focuses: resume.plan.focuses, morning_reminder: !!resume.morning });
        track('account_created');
      } catch (e) {
        if (e.status !== 409) { setState({ msg: '', err: e.message || 'Couldn’t set up your plan.', res: null }); return; }
      }
      if (resume.intent === 'trial') {
        setState({ msg: 'Opening checkout for your free month…', err: '', res });
        try {
          const t = await api.planTrial({ areas: resume.plan?.areas || [], focuses: resume.plan?.focuses || [],
            claim_token: resume.claimToken || '', morning_reminder: !!resume.morning, name: resume.name || '' });
          window.location.href = t.url;
          return;
        } catch (e) {
          setState({ msg: '', err: e.message || 'Couldn’t open checkout.', res });
          return;
        }
      }
      setState({ msg: '', err: '', res });
    })();
  }, [resume]);
  const c = state.res?.created || {};
  return (
    <div className="pyy-wrap"><main className="pyy-main pyy-intro">
      {state.msg && <p className="pyy-lead">{state.msg}</p>}
      {state.err && <p className="pyy-error">{state.err}</p>}
      {!state.msg && (
        <>
          {state.res && <h1>Your plan is set up</h1>}
          {state.res?.created && <p className="pyy-muted">Added to happen: {c.goals?.length || 0} goal{c.goals?.length === 1 ? '' : 's'} and {c.tasks?.length || 0} task{c.tasks?.length === 1 ? '' : 's'}.</p>}
          <div className="pyy-nav pyy-nav--center"><a className="pyy-btn" href="/app">Open happen</a></div>
        </>
      )}
    </main></div>
  );
}

// Back from Stripe after starting (or not starting) the free month.
function TrialReturn({ ok, user }) {
  useEffect(() => { track(ok ? 'trial_started' : 'trial_cancelled'); }, [ok]);
  const ends = new Date(Date.now() + 30 * 864e5).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
  return (
    <div className="pyy-wrap"><main className="pyy-main pyy-intro">
      <div className="pyy-hero" aria-hidden="true">{ok ? '🎉' : '🎯'}</div>
      {ok ? (
        <>
          <h1>Premium is yours until {ends}</h1>
          <p className="pyy-lead">Your plan is set up in happen. We’ve emailed you the details
            {user ? '' : ', with a link to set your password'}.</p>
        </>
      ) : (
        <>
          <h1>No problem</h1>
          <p className="pyy-lead">Your plan is still saved in happen, on the free plan. You can try Premium any time from your account.</p>
        </>
      )}
      <div className="pyy-nav pyy-nav--center"><a className="pyy-btn" href="/app">Open happen</a></div>
    </main></div>
  );
}

// Opened from the email's "Set it up in happen" link: sign up or in, then
// the emailed plan is built in the account.
function ClaimPlan({ token, user }) {
  const [state, setState] = useState({ busy: false, res: null, err: '' });
  useEffect(() => {
    if (!user || state.busy || state.res || state.err) return;
    setState({ busy: true, res: null, err: '' });
    api.claimPlan(token)
      .then((res) => { track('claimed'); setState({ busy: false, res, err: '' }); })
      .catch((e) => setState({ busy: false, res: null, err: e.message || 'Couldn’t set up that plan.' }));
  }, [user, token, state]);
  if (!user) {
    return (
      <div className="pyy-wrap"><main className="pyy-main">
        <CoachAuth embedded logo="🎯" title="Set up your plan in happen"
          tagline="Create a free account, or sign in if you have one, and we’ll set up the plan you made." startMode="register"
          onBeforeGoogle={() => stashResume({ intent: 'setup', claimToken: token })} />
      </main></div>
    );
  }
  const c = state.res?.created || {};
  return (
    <div className="pyy-wrap"><main className="pyy-main">
      {state.busy && <p className="pyy-muted">Setting up your plan…</p>}
      {state.err && (<><p className="pyy-error">{state.err}</p><a className="pyy-btn" href="/plan">Make a plan</a></>)}
      {state.res && (
        <>
          <h1>Your plan is set up</h1>
          <PlanCard plan={state.res.plan} year={state.res.year} />
          <p className="pyy-muted">Added to happen: {c.goals?.length || 0} goal{c.goals?.length === 1 ? '' : 's'} and {c.tasks?.length || 0} task{c.tasks?.length === 1 ? '' : 's'}. Your coach will check in on your goals each week.</p>
          {(state.res.notes || []).map((n) => <p key={n} className="pyy-note">{n}</p>)}
          <div className="pyy-nav pyy-nav--center"><a className="pyy-btn" href="/app">Open happen</a></div>
        </>
      )}
    </main></div>
  );
}

export default function PlanPage() {
  const { user, loading, logout } = useAuth();
  const claim = useMemo(() => {
    try { return new URLSearchParams(window.location.search).get('claim') || ''; } catch { return ''; }
  }, []);
  const [resume] = useState(() => {
    try { return JSON.parse(localStorage.getItem(RESUME_KEY) || 'null'); } catch { return null; }
  });
  const resumeNow = useMemo(() => (user && resume ? takeResume() : null), [user, resume]);
  const trialBack = useMemo(() => {
    try { return new URLSearchParams(window.location.search).get('trial') || ''; } catch { return ''; }
  }, []);
  // One "opened /plan" per page load.
  const seen = useRef(false);
  useEffect(() => {
    if (!loading && !seen.current) {
      seen.current = true; track('view');
      if (noStats()) return;
      // Website counts: where /plan visitors come from (a shared link, search...).
      try {
        let src = sessionStorage.getItem('mh_src');
        if (!src) { src = firstSource(); sessionStorage.setItem('mh_src', src); }
        try {
          const first = JSON.parse(localStorage.getItem('mh_src') || 'null');
          if (!first || Date.now() - first.t > 30 * 864e5) localStorage.setItem('mh_src', JSON.stringify({ s: src, t: Date.now() }));
        } catch { /* ignore */ }
        const w = window.innerWidth || 1024;
        if (!sessionStorage.getItem('mh_seen_plan')) {
          sessionStorage.setItem('mh_seen_plan', '1');
          api.siteEvent({ page: 'plan', event: 'visit', src, device: w < 700 ? 'phone' : (w < 1100 ? 'tablet' : 'desktop') });
        }
      } catch { /* never block the page */ }
    }
  }, [loading]);
  if (loading) return <div className="pyy-page"><p className="pyy-muted">Loading…</p></div>;
  return (
    <div className="pyy-page">
      <header className="pyy-topbar">
        <a className="pyy-topbar__brand" href={user ? '/app' : '/'}>happen</a>
        <span className="pyy-topbar__actions">
          {user
            ? (<><a href="/app">Open app</a><button type="button" onClick={logout}>Sign out</button></>)
            : <a href="/app">Sign in</a>}
        </span>
      </header>
      {resumeNow ? <ResumeAfterGoogle resume={resumeNow} />
        : trialBack ? <TrialReturn ok={trialBack === 'success'} user={user} />
        : claim ? <ClaimPlan token={claim} user={user} /> : <PlanYourYear user={user} />}
      <footer className="pyy-footer">
        <a href="/privacy.html#plan">Privacy</a>
        <span aria-hidden="true">·</span>
        <a href="/terms.html">Terms</a>
        <span aria-hidden="true">·</span>
        <a href="/help.html">Help</a>
      </footer>
    </div>
  );
}
