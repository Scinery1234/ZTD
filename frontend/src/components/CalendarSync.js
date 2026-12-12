import React, { useState, useEffect } from 'react';
import { api } from '../api';
import './CalendarSync.css';

// Outlook is switched off in the app for now: no Microsoft app registration
// yet. The backend still supports it; set `offered: true` to bring it back.
const ALL_PROVIDERS = [
  { id: 'google',    label: 'Google Calendar',    icon: '🗓️', offered: true },
  { id: 'microsoft', label: 'Microsoft Outlook',  icon: '📧', offered: false },
];
const PROVIDERS = ALL_PROVIDERS.filter(p => p.offered);

/**
 * What syncs with one connected calendar. Each change saves at once; the
 * server is the source of truth, so a failed save puts the switch back.
 */
function SyncPrefs({ provider, label, prefs, hats, onChange }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const save = async (changes) => {
    const before = prefs;
    onChange({ ...prefs, ...changes });
    setSaving(true);
    setError(null);
    try {
      const conn = await api.calendarSetPrefs(provider, changes);
      onChange(conn.prefs);
    } catch (err) {
      onChange(before);
      setError(err.message || 'Could not save');
    } finally {
      setSaving(false);
    }
  };

  const allHats = prefs.hat_ids == null;
  const toggleHat = (id) => {
    const current = allHats ? hats.map(h => h.id) : prefs.hat_ids;
    const next = current.includes(id) ? current.filter(h => h !== id) : [...current, id];
    // Every hat ticked is the same as "all hats", which also covers hats made later.
    save({ hat_ids: next.length === hats.length ? null : next });
  };

  return (
    <div className="cal-prefs" aria-busy={saving}>
      <label className="cal-prefs-row">
        <input type="checkbox" checked={prefs.send_tasks}
               onChange={e => save({ send_tasks: e.target.checked })} />
        <span>
          <strong>Send my scheduled tasks</strong>
          <small>They appear in {label} as busy blocks.</small>
        </span>
      </label>

      {prefs.send_tasks && (
        <div className="cal-prefs-sub">
          <div className="cal-prefs-field">
            <span className="cal-prefs-field-label">Event names</span>
            <div className="cal-prefs-choices" role="radiogroup" aria-label="Event names">
              {[['task', 'Task name'], ['busy', 'Just “Busy”']].map(([value, text]) => (
                <button key={value} type="button" role="radio"
                        aria-checked={prefs.event_titles === value}
                        className={`cal-prefs-chip${prefs.event_titles === value ? ' on' : ''}`}
                        onClick={() => save({ event_titles: value })}>{text}</button>
              ))}
            </div>
          </div>
          <label className="cal-prefs-row">
            <input type="checkbox" checked={prefs.auto_sync}
                   onChange={e => save({ auto_sync: e.target.checked })} />
            <span>
              <strong>Sync automatically</strong>
              <small>A moment after a task changes, no Sync button needed.</small>
            </span>
          </label>
          {prefs.auto_sync && (
            <div className="cal-prefs-field cal-prefs-field--indent">
              <span className="cal-prefs-field-label">When I…</span>
              <div className="cal-prefs-choices">
                {[['add', 'put a task on the timebox'],
                  ['change', 'move it or change its length or name'],
                  ['remove', 'take it off the timebox or delete it']].map(([kind, text]) => {
                  const on = prefs.auto_sync_on.includes(kind);
                  return (
                    <button key={kind} type="button" aria-pressed={on}
                            className={`cal-prefs-chip${on ? ' on' : ''}`}
                            onClick={() => save({ auto_sync_on: on
                              ? prefs.auto_sync_on.filter(k => k !== kind)
                              : [...prefs.auto_sync_on, kind] })}>{text}</button>
                  );
                })}
              </div>
              <span className="cal-prefs-field-label">Finishing a task keeps its event, as a record of what you did.</span>
            </div>
          )}
          {hats.length > 1 && (
            <div className="cal-prefs-field">
              <span className="cal-prefs-field-label">From hats</span>
              <div className="cal-prefs-choices">
                <button type="button" aria-pressed={allHats}
                        className={`cal-prefs-chip${allHats ? ' on' : ''}`}
                        onClick={() => save({ hat_ids: null })}>All</button>
                {hats.map(h => {
                  const on = !allHats && prefs.hat_ids.includes(h.id);
                  return (
                    <button key={h.id} type="button" aria-pressed={on}
                            className={`cal-prefs-chip${on ? ' on' : ''}`}
                            onClick={() => toggleHat(h.id)}>{h.emoji} {h.name}</button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      <label className="cal-prefs-row">
        <input type="checkbox" checked={prefs.read_meetings}
               onChange={e => save({ read_meetings: e.target.checked })} />
        <span>
          <strong>Show my meetings</strong>
          <small>In the timebox, so tasks — and the AI — plan around them.</small>
        </span>
      </label>

      {prefs.read_meetings && (
        <div className="cal-prefs-sub">
          <label className="cal-prefs-row">
            <input type="checkbox" checked={prefs.ai_sees_titles}
                   onChange={e => save({ ai_sees_titles: e.target.checked })} />
            <span>
              <strong>Let coaches see my meeting names</strong>
              <small>
                Off: coaches avoid your meetings but only know the time is busy.
                On: they can say “that clashes with Dentist” — meeting names are
                then shared with Anthropic, which runs the coaches.
              </small>
            </span>
          </label>
        </div>
      )}

      <label className="cal-prefs-row">
        <input type="checkbox" checked={prefs.follow_changes}
               onChange={e => save({ follow_changes: e.target.checked })} />
        <span>
          <strong>Follow changes made in {label}</strong>
          <small>Move or delete a task's event there and the task follows.</small>
        </span>
      </label>

      {error && <p className="cal-sync-result cal-sync-result--error">{error}</p>}
    </div>
  );
}

export default function CalendarSync({ onClose, onSyncComplete, onPrefsChanged, hats = [] }) {
  const [connections, setConnections] = useState([]);
  const [loadingConns, setLoadingConns] = useState(true);
  const [connecting, setConnecting] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [syncResult, setSyncResult] = useState(null);
  const [disconnecting, setDisconnecting] = useState(null);
  // Beta access: { status: 'none' | 'requested' | 'granted', email, requested_at }
  const [beta, setBeta] = useState(null);
  const [requesting, setRequesting] = useState(false);
  const [betaError, setBetaError] = useState(null);

  useEffect(() => {
    Promise.all([
      api.calendarConnections().then(setConnections).catch(() => {}),
      // If the status can't be read, let Connect decide: the server still checks.
      api.calendarBeta().then(setBeta).catch(() => setBeta({ status: 'granted' })),
    ]).finally(() => setLoadingConns(false));
  }, []);

  const requestAccess = async () => {
    setRequesting(true);
    setBetaError(null);
    try {
      setBeta(await api.calendarBetaRequest());
    } catch (err) {
      setBetaError(err.message || 'Could not send your request. Please try again.');
    } finally {
      setRequesting(false);
    }
  };

  const isConnected = (id) => connections.some(c => c.provider === id);
  const prefsFor = (id) => connections.find(c => c.provider === id)?.prefs;
  const [openPrefs, setOpenPrefs] = useState(null);
  const setPrefs = (id, prefs) => {
    const next = connections.map(c => c.provider === id ? { ...c, prefs } : c);
    setConnections(next);
    if (onPrefsChanged) onPrefsChanged(next);
  };

  const connect = async (provider) => {
    setConnecting(provider);
    try {
      const { url } = await api.calendarAuth(provider);
      window.location.href = url;
    } catch (err) {
      if (err.data?.beta_required) {
        setBeta(b => ({ ...(b || {}), status: 'none' }));
      } else {
        alert(err.message || 'Connection failed. Please try again.');
      }
      setConnecting(null);
    }
  };

  const disconnect = async (provider) => {
    const name = provider === 'google' ? 'Google Calendar' : 'Microsoft Outlook';
    if (!window.confirm(`Disconnect ${name}?\n\nCalendar event links will be removed from your tasks, but existing events in ${name} will NOT be deleted.`)) return;
    setDisconnecting(provider);
    try {
      await api.calendarDisconnect(provider);
      setConnections(prev => prev.filter(c => c.provider !== provider));
    } catch (err) {
      alert(err.message || 'Failed to disconnect');
    } finally {
      setDisconnecting(null);
    }
  };

  const syncNow = async () => {
    setSyncing(true);
    setSyncResult(null);
    try {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      const result = await api.calendarPush(timezone);
      setSyncResult({ pushed: result.pushed, removed: result.removed || 0, errCount: result.errors?.length || 0 });
      if (onSyncComplete) onSyncComplete(result.tasks || []);
    } catch (err) {
      setSyncResult({ error: err.message || 'Sync failed' });
    } finally {
      setSyncing(false);
    }
  };

  const hasConnections = connections.length > 0;
  const waitingForBeta = !loadingConns && !hasConnections && beta && beta.status !== 'granted';

  return (
    <div className="cal-sync-backdrop" onClick={onClose}>
      <div className="cal-sync-panel" onClick={e => e.stopPropagation()}>
        <div className="cal-sync-header">
          <div className="cal-sync-title-row">
            <span className="cal-sync-icon">📅</span>
            <h3 className="cal-sync-title">Calendar Sync</h3>
            <span className="cal-sync-badge">Beta</span>
          </div>
          <button className="cal-sync-close" onClick={onClose} aria-label="Close">✕</button>
        </div>

        <p className="cal-sync-desc">
          Two-way sync. Your scheduled tasks go to your calendar as busy blocks, and your meetings show in the timebox so tasks get planned around them. Move or delete a task's event in your calendar and the task follows.
        </p>

        <div className="cal-sync-section-label">Connected calendars</div>

        {loadingConns ? (
          <div className="cal-sync-loading">Loading…</div>
        ) : waitingForBeta ? (
          <div className="cal-beta">
            {beta.status === 'requested' ? (
              <>
                <p className="cal-beta-title">You're on the list ✓</p>
                <p className="cal-beta-text">
                  We're letting people in a few at a time. We'll email{' '}
                  <strong>{beta.email}</strong> as soon as you're added.
                </p>
              </>
            ) : (
              <>
                <p className="cal-beta-title">Calendar sync is in beta</p>
                <p className="cal-beta-text">
                  We're letting people in a few at a time. Ask for access and we'll
                  email <strong>{beta.email}</strong> when you've been added.
                </p>
                <button className="cal-sync-push-btn" onClick={requestAccess} disabled={requesting}>
                  {requesting ? 'Sending…' : 'Request access'}
                </button>
                {betaError && <p className="cal-sync-result cal-sync-result--error">{betaError}</p>}
              </>
            )}
          </div>
        ) : (
          <div className="cal-sync-providers">
            {PROVIDERS.map(p => (
              <React.Fragment key={p.id}>
              <div className={`cal-sync-provider-row${isConnected(p.id) ? ' connected' : ''}`}>
                <span className="cal-sync-provider-icon">{p.icon}</span>
                <span className="cal-sync-provider-name">{p.label}</span>
                <div className="cal-sync-provider-status">
                  {isConnected(p.id) ? (
                    <>
                      <span className="cal-sync-status-dot" />
                      <span className="cal-sync-status-text">Connected</span>
                      {prefsFor(p.id) && (
                        <button
                          className="cal-sync-btn cal-sync-btn--prefs"
                          onClick={() => setOpenPrefs(openPrefs === p.id ? null : p.id)}
                          aria-expanded={openPrefs === p.id}
                        >
                          What syncs {openPrefs === p.id ? '▴' : '▾'}
                        </button>
                      )}
                      <button
                        className="cal-sync-btn cal-sync-btn--disconnect"
                        onClick={() => disconnect(p.id)}
                        disabled={disconnecting === p.id}
                      >
                        {disconnecting === p.id ? 'Removing…' : 'Disconnect'}
                      </button>
                    </>
                  ) : (
                    <button
                      className="cal-sync-btn cal-sync-btn--connect"
                      onClick={() => connect(p.id)}
                      disabled={!!connecting}
                    >
                      {connecting === p.id ? 'Redirecting…' : 'Connect'}
                    </button>
                  )}
                </div>
              </div>
              {isConnected(p.id) && openPrefs === p.id && prefsFor(p.id) && (
                <SyncPrefs
                  provider={p.id}
                  label={p.id === 'google' ? 'Google Calendar' : 'Outlook'}
                  prefs={prefsFor(p.id)}
                  hats={hats}
                  onChange={(prefs) => setPrefs(p.id, prefs)}
                />
              )}
              </React.Fragment>
            ))}
          </div>
        )}

        {hasConnections && (
          <div className="cal-sync-push-section">
            <button
              className="cal-sync-push-btn"
              onClick={syncNow}
              disabled={syncing}
            >
              {syncing ? 'Syncing…' : 'Sync all scheduled tasks now'}
            </button>
            {syncResult && (
              <p className={`cal-sync-result${syncResult.error ? ' cal-sync-result--error' : ''}`}>
                {syncResult.error
                  ? `Error: ${syncResult.error}`
                  : `Synced ${syncResult.pushed} task${syncResult.pushed !== 1 ? 's' : ''}${syncResult.removed ? `, removed ${syncResult.removed}` : ''}${syncResult.errCount > 0 ? ` (${syncResult.errCount} failed)` : ' ✓'}`}
              </p>
            )}
          </div>
        )}

        <p className="cal-sync-note">
          Changes to what's sent take effect at the next sync, which also removes events that no longer qualify.
          Only tasks with a scheduled date and time are synced. All-day events, declined meetings and events marked Free don't block time.
          Your timezone ({Intl.DateTimeFormat().resolvedOptions().timeZone}) is used automatically.
        </p>
      </div>
    </div>
  );
}
