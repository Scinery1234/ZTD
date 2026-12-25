import React, { useEffect, useState } from 'react';
import { api } from '../api';
import { useAuth } from '../context/AuthContext';
import { isNative } from '../native';
import DeleteAccount from '../components/DeleteAccount';
import './AccountPage.css';

/*
 * Account: see and change your details in one place — name, email, password,
 * plan and billing, your data, and deleting the account. Each section saves
 * on its own, so changing one thing never needs re-entering the rest.
 */

function Section({ title, children }) {
  return (
    <section className="acct-section">
      <h2 className="acct-h2">{title}</h2>
      {children}
    </section>
  );
}

function Status({ state }) {
  if (!state) return null;
  return (
    <p className={`acct-status acct-status--${state.ok ? 'ok' : 'err'}`} role={state.ok ? 'status' : 'alert'}>
      {state.text}
    </p>
  );
}

export function ManageBillingButton({ className = 'acct-btn' }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const open = async () => {
    setBusy(true);
    setError('');
    try {
      const { url } = await api.billingPortal();
      window.location.href = url;
    } catch (err) {
      setError(err.message || "Couldn't open billing just now.");
      setBusy(false);
    }
  };
  return (
    <>
      <button type="button" className={className} onClick={open} disabled={busy}>
        {busy ? 'Opening…' : 'Manage billing'}
      </button>
      {error && <p className="acct-status acct-status--err" role="alert">{error}</p>}
    </>
  );
}

function NameForm({ user, setUser }) {
  const [name, setName] = useState(user.name || '');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);
  const changed = name.trim() && name.trim() !== user.name;
  const submit = async (e) => {
    e.preventDefault();
    if (!changed || busy) return;
    setBusy(true); setStatus(null);
    try {
      const u = await api.updateMe({ name: name.trim() });
      setUser(u);
      setStatus({ ok: true, text: 'Name saved.' });
    } catch (err) {
      setStatus({ ok: false, text: err.message });
    } finally { setBusy(false); }
  };
  return (
    <form className="acct-form" onSubmit={submit}>
      <label className="acct-label" htmlFor="acct-name">Name</label>
      <div className="acct-row">
        <input id="acct-name" className="acct-input" value={name} maxLength={100}
          autoComplete="name" onChange={(e) => setName(e.target.value)} />
        <button className="acct-btn" disabled={!changed || busy}>{busy ? 'Saving…' : 'Save'}</button>
      </div>
      <Status state={status} />
    </form>
  );
}

function EmailForm({ user, setUser }) {
  const [editing, setEditing] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);
  const [resending, setResending] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true); setStatus(null);
    try {
      const res = await api.changeEmail(email.trim(), password);
      setUser(res.user);
      setEditing(false); setEmail(''); setPassword('');
      setStatus({ ok: true, text: res.verification_sent
        ? `Email changed. We've sent a verification link to ${res.user.email}.`
        : 'Email changed. We couldn’t send the verification email just now — use “Resend” below later.' });
    } catch (err) {
      setStatus({ ok: false, text: err.message });
    } finally { setBusy(false); }
  };

  const resend = async () => {
    setResending(true); setStatus(null);
    try {
      await api.resendVerification();
      setStatus({ ok: true, text: 'Verification email sent — check your inbox (and spam).' });
    } catch (err) {
      setStatus({ ok: false, text: err.message });
    } finally { setResending(false); }
  };

  return (
    <div className="acct-form">
      <span className="acct-label">Email</span>
      <div className="acct-row acct-row--wrap">
        <span className="acct-value">{user.email}</span>
        <span className={`acct-pill ${user.email_verified ? 'acct-pill--ok' : 'acct-pill--warn'}`}>
          {user.email_verified ? 'Verified' : 'Not verified'}
        </span>
        {!user.email_verified && (
          <button type="button" className="acct-link" onClick={resend} disabled={resending}>
            {resending ? 'Sending…' : 'Resend verification'}
          </button>
        )}
        {!editing && (
          <button type="button" className="acct-link" onClick={() => { setEditing(true); setStatus(null); }}>
            Change
          </button>
        )}
      </div>
      {editing && (
        <form className="acct-sub" onSubmit={submit}>
          <label className="acct-label" htmlFor="acct-new-email">New email</label>
          <input id="acct-new-email" className="acct-input" type="email" required autoComplete="email"
            value={email} onChange={(e) => setEmail(e.target.value)} />
          <label className="acct-label" htmlFor="acct-email-pw">Your password</label>
          <input id="acct-email-pw" className="acct-input" type="password" required autoComplete="current-password"
            value={password} onChange={(e) => setPassword(e.target.value)} />
          <div className="acct-row">
            <button className="acct-btn" disabled={busy || !email.trim() || !password}>
              {busy ? 'Saving…' : 'Change email'}
            </button>
            <button type="button" className="acct-btn acct-btn--quiet"
              onClick={() => { setEditing(false); setEmail(''); setPassword(''); }}>Cancel</button>
          </div>
        </form>
      )}
      <Status state={status} />
    </div>
  );
}

// "Continue with Google" accounts have no password of their own, and changing
// email or deleting the account asks for one.
export function SetPasswordLink({ email }) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);
  const send = async () => {
    setBusy(true); setStatus(null);
    try {
      await api.forgotPassword(email);
      setStatus({ ok: true, text: `We’ve sent a link to ${email}. It works for an hour.` });
    } catch (err) {
      setStatus({ ok: false, text: err.message });
    } finally { setBusy(false); }
  };
  return (
    <div className="acct-form">
      <p className="acct-hint acct-hint--block">
        Signed up with Google, or forgotten it?{' '}
        <button type="button" className="acct-link" onClick={send} disabled={busy}>
          {busy ? 'Sending…' : 'Email me a link to set a password'}
        </button>
      </p>
      <Status state={status} />
    </div>
  );
}

function PasswordForm() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);
  const mismatch = confirm && next !== confirm;
  const ready = current && next.length >= 8 && next === confirm;
  const submit = async (e) => {
    e.preventDefault();
    if (!ready || busy) return;
    setBusy(true); setStatus(null);
    try {
      await api.changePassword(current, next);
      setCurrent(''); setNext(''); setConfirm('');
      setStatus({ ok: true, text: 'Password changed.' });
    } catch (err) {
      setStatus({ ok: false, text: err.message });
    } finally { setBusy(false); }
  };
  return (
    <form className="acct-form" onSubmit={submit}>
      <label className="acct-label" htmlFor="acct-pw-current">Current password</label>
      <input id="acct-pw-current" className="acct-input" type="password" autoComplete="current-password"
        value={current} onChange={(e) => setCurrent(e.target.value)} />
      <label className="acct-label" htmlFor="acct-pw-new">New password <span className="acct-hint">(at least 8 characters)</span></label>
      <input id="acct-pw-new" className="acct-input" type="password" autoComplete="new-password"
        value={next} onChange={(e) => setNext(e.target.value)} />
      <label className="acct-label" htmlFor="acct-pw-confirm">Confirm new password</label>
      <input id="acct-pw-confirm" className="acct-input" type="password" autoComplete="new-password"
        value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-invalid={!!mismatch} />
      {mismatch && <p className="acct-status acct-status--err">The new passwords don’t match.</p>}
      <div className="acct-row">
        <button className="acct-btn" disabled={!ready || busy}>{busy ? 'Saving…' : 'Change password'}</button>
      </div>
      <Status state={status} />
    </form>
  );
}

// Optional morning / evening reminder emails, at times the user picks.
function RemindersForm() {
  const [r, setR] = useState(null);
  const [saved, setSaved] = useState(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);

  useEffect(() => {
    let alive = true;
    api.getRoutine()
      .then((d) => { if (alive) { setR(d); setSaved(d); } })
      .catch(() => { if (alive) setStatus({ ok: false, text: 'Couldn’t load your reminder settings.' }); });
    return () => { alive = false; };
  }, []);

  if (!r) return <Status state={status} />;
  const changed = ['morning_on', 'morning_time', 'evening_on', 'evening_time'].some((k) => r[k] !== saved[k]);
  const set = (k, v) => { setR((cur) => ({ ...cur, [k]: v })); setStatus(null); };

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setStatus(null);
    try {
      const d = await api.saveRoutine({
        morning_on: r.morning_on, morning_time: r.morning_time,
        evening_on: r.evening_on, evening_time: r.evening_time,
      });
      setR(d); setSaved(d);
      setStatus({ ok: true, text: (d.morning_on || d.evening_on) ? 'Reminders saved.' : 'Reminders are off.' });
    } catch (err) {
      setStatus({ ok: false, text: err.message || 'Couldn’t save.' });
    } finally {
      setBusy(false);
    }
  };

  const row = (kind, label, help) => (
    <div className="acct-remind">
      <label className="acct-check">
        <input type="checkbox" checked={!!r[`${kind}_on`]} onChange={(e) => set(`${kind}_on`, e.target.checked)} />
        <span><strong>{label}</strong><span className="acct-hint acct-hint--block">{help}</span></span>
      </label>
      <input
        type="time"
        className="acct-input acct-input--time"
        value={r[`${kind}_time`]}
        onChange={(e) => set(`${kind}_time`, e.target.value)}
        disabled={!r[`${kind}_on`]}
        aria-label={`${label} time`}
        required
      />
    </div>
  );

  return (
    <form className="acct-form" onSubmit={submit}>
      {row('morning', '☀️ Morning: plan my day', 'A nudge to make a realistic plan for today.')}
      {row('evening', '🌙 Evening: wind down', 'A nudge for a short CBT reflection before bed.')}
      {!r.email_verified && (r.morning_on || r.evening_on) && (
        <p className="acct-status acct-status--err">Verify your email first. Reminders only go to a verified address.</p>
      )}
      <div className="acct-row">
        <button className="acct-btn" disabled={!changed || busy}>{busy ? 'Saving…' : 'Save reminders'}</button>
      </div>
      <p className="acct-hint acct-hint--block">
        Sent by email in your own time zone. Every email has a link to turn them off.
      </p>
      <Status state={status} />
    </form>
  );
}

const TIER_NAMES = { free: 'Free', pro: 'Pro', premium: 'Premium' };

export default function AccountPage({ onBack, onShowPricing }) {
  const { user, setUser, subscription, logout } = useAuth();
  if (!user) return null;
  const tier = subscription?.tier || user.tier || 'free';
  const paid = tier !== 'free';
  // A free Premium pass from the admin panel ends on this date.
  const passIso = subscription?.premium_until || user.premium_until;
  const passUntil = passIso
    ? new Date(passIso).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })
    : null;
  const billable = paid && !!subscription?.has_subscription;
  const joined = user.created_at ? new Date(user.created_at.endsWith('Z') ? user.created_at : `${user.created_at}Z`) : null;

  return (
    <div className="acct-page">
      <div className="acct-inner">
        <button className="acct-back" onClick={onBack}>← Back to tasks</button>
        <h1 className="acct-h1">Account</h1>
        {joined && !Number.isNaN(joined.getTime()) && (
          <p className="acct-sub-title">Member since {joined.toLocaleDateString([], { month: 'long', year: 'numeric' })}</p>
        )}

        <Section title="Your details">
          <NameForm user={user} setUser={setUser} />
          <EmailForm user={user} setUser={setUser} />
        </Section>

        <Section title="Password">
          <PasswordForm />
          <SetPasswordLink email={user.email} />
        </Section>

        <Section title="Daily reminders">
          <RemindersForm />
        </Section>

        {!isNative() && (
          <Section title="Plan">
            <div className="acct-row acct-row--wrap">
              <span className="acct-value">
                You're on <strong>{TIER_NAMES[tier] || tier}</strong>
                {passUntil ? <> until <strong>{passUntil}</strong>, free for testing</> : null}.
              </span>
              {onShowPricing && <button type="button" className="acct-btn acct-btn--quiet" onClick={onShowPricing}>See plans</button>}
              {billable && <ManageBillingButton />}
            </div>
            {billable && (
              <p className="acct-hint acct-hint--block">Manage billing opens Stripe, where you can update your card, see invoices or cancel.</p>
            )}
          </Section>
        )}

        <Section title="Your data">
          <ul className="acct-list">
            <li>To see or delete what the coaches remember, open <strong>🧠 Memory</strong> in the coach.</li>
            {(tier === 'pro' || tier === 'premium') && <li>Export your tasks from <strong>Export</strong> at the top of the app.</li>}
            <li>Read how we handle your data in the <a href="/privacy.html" target="_blank" rel="noopener noreferrer">Privacy Policy</a>.</li>
          </ul>
        </Section>

        <Section title="Sign out or delete">
          <div className="acct-row acct-row--wrap">
            <button type="button" className="acct-btn acct-btn--quiet" onClick={logout}>Sign out</button>
            <DeleteAccount onDeleted={logout} />
          </div>
          {billable && (
            <p className="acct-hint acct-hint--block">Deleting your account also cancels your paid plan straight away.</p>
          )}
        </Section>
      </div>
    </div>
  );
}
