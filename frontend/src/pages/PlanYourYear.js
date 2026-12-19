import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../api';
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
const MAX_FOCUSES = 3;
const DEFAULT_AREAS = ['Work', 'Study', 'Health', 'Home', 'People', 'Money', 'Creativity', 'Rest'];

const STARTERS = {
  work: ['I feel on top of my work, not behind', 'I finished a project I’m proud of'],
  study: ['I keep up without cramming', 'I passed what I set out to'],
  health: ['I have more energy', 'I feel strong in my body', 'I sleep well most nights'],
  home: ['My home feels calm to come back to', 'I can find things when I need them'],
  people: ['I see the people I love regularly', 'I feel close to my family'],
  money: ['I know where my money goes', 'I have a small safety net'],
  creativity: ['I make things regularly', 'I finished a creative project'],
  rest: ['I have real downtime every week', 'I rest without feeling guilty'],
};
const starterFor = (area) => STARTERS[(area || '').trim().toLowerCase().split(' ')[0]]
  || ['I feel calmer about this part of my life', 'This part of my life feels on track'];

const TIPS = {
  hats: { title: 'Hats', href: '/app', text: 'Switch hats at the top of the app to see just one area of life at a time.' },
  clarity: { title: 'Clarity Compass', href: '/app?coach=clarity', text: 'Not sure what you want? Clarity Compass walks you through it step by step.' },
  lt: { title: 'Loose Threads', href: '/app', text: 'When distractions or new ideas pop up while you work on your goal, jot them in Loose Threads. They’re out of your head, ready to organise or turn into tasks later.' },
  daily: { title: 'Repeating tasks', href: '/app', text: 'Add any repeating task by typing ~daily or ~weekly, like “walk ~daily”.' },
  action: { title: '⚡ Stuck + Action Coach', href: '/app?coach=action', text: 'On a can’t-start day, tap ⚡ Stuck on any task and the Action Coach helps you begin.' },
  exec: { title: 'Executive Function Coach', href: '/app?coach=exec', text: 'When things keep slipping, the Executive Function Coach helps you untangle what’s getting in the way.' },
  cbt: { title: 'CBT Coach', href: '/app?coach=cbt', text: 'If “I always fail at this” shows up, the CBT Coach helps you look at it more kindly.' },
  recovery: { title: 'Recovery Coach', href: '/app?coach=recovery', text: 'On empty-tank days, the Recovery Coach helps you rest without guilt.' },
  charge: { title: 'Reducing the Charge', href: '/app?coach=charge', text: 'When you’re dreading it, Reducing the Charge helps settle the feeling before you act.' },
  plan: { title: 'Plan my day', href: '/app', text: 'Plan my day fits your step into a realistic day each morning.' },
  coach: { title: 'Your coach', href: '/app?coach=guide', text: 'Your coach can see your goals. Ask it to break one into milestones, or just “how am I going?”' },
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

// Park ideas they didn't pick in one Loose Threads note (one note, so the
// free plan's note limit isn't used up).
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

function Tip({ id, saved, onToggle, children }) {
  const tip = TIPS[id];
  if (!tip) return null;
  const on = saved.includes(id);
  return (
    <aside className="pyy-tip">
      <span className="pyy-tip__icon" aria-hidden="true">💡</span>
      <span className="pyy-tip__text">{tip.text}{children}</span>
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

export function PlanYourYear() {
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

  useEffect(() => {
    api.getPlan().then((m) => {
      setMeta(m);
      setAreas((cur) => cur || (m.hats || []).map((h) => h.name).filter((n) => n !== 'Main Hat'));
      setF((cur) => cur || emptyFocus(m.first_step_date));
    }).catch((e) => setLoadError(e.message || 'Couldn’t load. Please refresh.'));
  }, []);

  // Keep progress so leaving and coming back resumes where they were.
  useEffect(() => {
    if (step === 'done' || step === 'intro') return;
    saveDraft({ step, areas, focuses, f, tried, morning, parked, ideas });
  }, [step, areas, focuses, f, tried, morning, parked, ideas]);

  const toggleTip = useCallback((id) => setTried((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id])), []);
  const setField = (k, v) => setF((cur) => ({ ...cur, [k]: v }));
  const year = meta?.year || new Date().getFullYear() + 1;
  const hatByName = (name) => (meta?.hats || []).find((h) => h.name.toLowerCase() === (name || '').toLowerCase());

  const allAreaChoices = useMemo(() => {
    const names = [...(meta?.hats || []).map((h) => h.name).filter((n) => n !== 'Main Hat')];
    DEFAULT_AREAS.forEach((a) => { if (!names.some((n) => n.toLowerCase() === a.toLowerCase())) names.push(a); });
    (areas || []).forEach((a) => { if (!names.some((n) => n.toLowerCase() === a.toLowerCase())) names.push(a); });
    return names;
  }, [meta, areas]);

  const go = (s) => { setErr(''); setStep(s); window.scrollTo(0, 0); };

  const fetchIdeas = useCallback(async () => {
    if (!meta?.ai) { setIdeas([]); return; }
    setBusy('ideas'); setErr('');
    try {
      const res = await api.planFocusIdeas({ area: f.area, aspiration: f.aspiration, why: f.why });
      setIdeas(res.ideas || []);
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

  const startAnother = () => {
    setFocuses((all) => [...all, f]);
    setF(emptyFocus(meta?.first_step_date));
    setIdeas(null); setHabitHelp(null); setHabitChecked(false);
    go('aspiration');
  };

  const finish = async () => {
    const all = [...focuses, f];
    setBusy('save'); setErr('');
    try {
      const res = await api.savePlan({ areas, focuses: all, morning_reminder: morning });
      if (parked.length) parkInLooseThreads(parked);
      setResult({ ...res, parked: parked.length });
      setFocuses(all);
      clearDraft();
      go('done');
    } catch (e) {
      setErr(e.message || 'Couldn’t save your plan. Please try again.');
    } finally { setBusy(''); }
  };

  const restart = () => {
    clearDraft();
    setFocuses([]); setF(emptyFocus(meta?.first_step_date)); setIdeas(null); setParked([]);
    setHabitHelp(null); setHabitChecked(false); setResult(null);
    setAreas((meta?.hats || []).map((h) => h.name).filter((n) => n !== 'Main Hat'));
    go('areas');
  };

  if (loadError) return <div className="pyy-wrap"><p className="pyy-error">{loadError}</p></div>;
  if (!meta || !f || !areas) return <div className="pyy-wrap"><p className="pyy-muted">Loading…</p></div>;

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
  if (step === 'intro') {
    body = (
      <div className="pyy-intro">
        <div className="pyy-hero" aria-hidden="true">🎯</div>
        <h1>Plan your {year}</h1>
        <p className="pyy-lead">A short goal-setting activity, about 6 minutes. You’ll pick what matters, choose one focus,
          make it small enough to keep, and plan for the hard days. Everything gets set up in happen as you go.</p>
        {meta.saved && (
          <>
            <p className="pyy-muted">You made a plan on {new Date(meta.saved_at).toLocaleDateString()}.</p>
            <PlanCard plan={meta.saved} year={meta.saved.year || year} />
          </>
        )}
        <div className="pyy-nav pyy-nav--center">
          {draft && draft.step && draft.step !== 'intro'
            ? (<><button type="button" className="pyy-btn pyy-btn--quiet" onClick={restart}>Start over</button>
                <button type="button" className="pyy-btn" onClick={() => go(draft.step)}>Carry on where I left off</button></>)
            : <button type="button" className="pyy-btn" onClick={() => go('areas')}>{meta.saved ? 'Make a new plan' : 'Start'}</button>}
        </div>
      </div>
    );
  } else if (step === 'areas') {
    body = (
      <>
        <h1>Which parts of life do you want to look after in {year}?</h1>
        <p className="pyy-muted">Pick 2 to 4. They become your hats in happen.</p>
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
        <Tip id="hats" saved={tried} onToggle={toggleTip} />
        {nav(() => go('intro'), () => { if (!f.area) setField('area', areas[0]); go('aspiration'); }, 'Next', areas.length === 0)}
      </>
    );
  } else if (step === 'aspiration') {
    body = (
      <>
        <h1>{focusNo === 1 ? 'Which area matters most right now?' : 'Which area next?'}</h1>
        <div className="pyy-chips">
          {areas.map((a) => (
            <Chip key={a} on={f.area === a} disabled={usedAreas.includes(a.toLowerCase())}
              onClick={() => { setField('area', a); setIdeas(null); }}>{a}</Chip>
          ))}
        </div>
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
        <Tip id="clarity" saved={tried} onToggle={toggleTip} />
        {nav(() => go(focuses.length ? 'first' : 'areas'),
          () => { go('focus'); if (ideas === null) fetchIdeas(); }, 'Next', !f.area || !f.aspiration.trim())}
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
        <Tip id="lt" saved={tried} onToggle={toggleTip} />
        {nav(() => go('aspiration'), leaveFocus, 'Next', !f.focus.trim())}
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
        <Tip id="daily" saved={tried} onToggle={toggleTip} />
        {nav(() => go('focus'), nextFromHabit, 'Next', !f.habit.trim())}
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
        {tipId && <Tip id={tipId} saved={tried} onToggle={toggleTip} />}
        {nav(() => go('habit'), () => go('first'), 'Next', !f.if_then.trim())}
      </>
    );
  } else if (step === 'first') {
    const canAddMore = focuses.length + 1 < MAX_FOCUSES && areas.length > focuses.length + 1;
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
        <Tip id="plan" saved={tried} onToggle={toggleTip}>
          <label className="pyy-check pyy-check--inline">
            <input type="checkbox" checked={morning} onChange={(e) => setMorning(e.target.checked)} />
            Remind me each morning
          </label>
        </Tip>
        {err && <p className="pyy-error">{err}</p>}
        <div className="pyy-nav">
          <button type="button" className="pyy-btn pyy-btn--quiet" onClick={() => go('hard')}>← Back</button>
          <span className="pyy-nav__right">
            {canAddMore && (
              <button type="button" className="pyy-btn pyy-btn--quiet" onClick={startAnother}
                disabled={!f.first_step.text.trim() || !!busy}>+ Another focus</button>
            )}
            <button type="button" className="pyy-btn" onClick={finish} disabled={!f.first_step.text.trim() || !!busy}>
              {busy === 'save' ? 'Setting it up…' : 'Finish and set it up'}
            </button>
          </span>
        </div>
      </>
    );
  } else if (step === 'done' && result) {
    const c = result.created || {};
    body = (
      <>
        <h1>Your {year} plan</h1>
        <PlanCard plan={result.plan} year={result.year || year} />
        <p className="pyy-muted">
          Set up in happen: {c.goals?.length || 0} goal{c.goals?.length === 1 ? '' : 's'}, {c.tasks?.length || 0} task{c.tasks?.length === 1 ? '' : 's'}
          {c.hats?.length ? `, ${c.hats.length} new hat${c.hats.length === 1 ? '' : 's'}` : ''}
          {result.parked ? `, and your other ideas parked in Loose Threads` : ''}.
          Your coach will check in on your goals each week.
        </p>
        {(result.notes || []).map((n) => <p key={n} className="pyy-note">{n}</p>)}
        <Tip id="coach" saved={tried} onToggle={toggleTip} />
        {tried.length > 0 && (
          <section className="pyy-try">
            <h2>Things to try</h2>
            <ul>
              {tried.map((id) => TIPS[id] && (
                <li key={id}><a href={TIPS[id].href}>{TIPS[id].title}</a> <span>{TIPS[id].text}</span></li>
              ))}
            </ul>
          </section>
        )}
        <div className="pyy-nav pyy-nav--center">
          <button type="button" className="pyy-btn pyy-btn--quiet" onClick={() => window.print()}>Print or save</button>
          <a className="pyy-btn" href="/app">Open happen</a>
        </div>
      </>
    );
  }

  return (
    <div className="pyy-wrap">
      {header}
      <main className="pyy-main">{body}</main>
    </div>
  );
}

export default function PlanPage() {
  const { user, loading, logout } = useAuth();
  if (loading) return <div className="pyy-page"><p className="pyy-muted">Loading…</p></div>;
  if (!user) {
    return (
      <CoachAuth logo="🎯" title="Plan your year"
        tagline="A 6-minute goal-setting activity, made for ADHD brains. Create a free account to save your plan."
        startMode="register" />
    );
  }
  return (
    <div className="pyy-page">
      <header className="pyy-topbar">
        <a className="pyy-topbar__brand" href="/app">happen</a>
        <span className="pyy-topbar__actions">
          <a href="/app">Open app</a>
          <button type="button" onClick={logout}>Sign out</button>
        </span>
      </header>
      <PlanYourYear />
    </div>
  );
}
