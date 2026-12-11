"""
What syncs with each connected calendar.

Preferences are kept per connection, so someone can send work tasks to Outlook
and personal ones to Google, or read their work meetings without sending
anything back. Stored as JSON on calendar_connection.prefs; a missing or
partial value falls back to the defaults below, which match how sync behaved
before preferences existed.

    send_tasks     Send scheduled tasks to this calendar as events.
    event_titles   'task': the event is named after the task.
                   'busy': every event is just "Busy", so anyone who can see
                   the calendar sees the time is taken but not what for.
    hat_ids        Only send tasks from these hats. None means every hat.
    read_meetings  Show this calendar's meetings in the timebox, plan around
                   them, and let the AI check clashes against them.
    follow_changes When a task's event is moved or deleted in this calendar,
                   update the task. Off: the app's copy always wins, and the
                   next sync puts the event back where the task is.
    edit_meetings  Let the user change their meetings (time, length, name) from
                   the timebox. Off by default; every change is confirmed in
                   the app first, and only meetings the user may modify in
                   Google (organiser, or guests allowed) are offered.
    auto_sync      Sync on its own as tasks change, instead of waiting for the
                   Sync button. Which changes count is auto_sync_on.
    auto_sync_on   Any of: 'add' (a task put on the timebox), 'change' (its
                   time, length or name changed), 'remove' (taken off the
                   timebox or deleted: its event is removed). Completing a
                   task never removes its event; it stays as a record.
    ai_sees_titles Let the AI coaches see this calendar's meeting names, so a
                   clash reads "that clashes with Dentist". Off by default:
                   coaches still avoid the time but only learn that it's busy,
                   so no meeting names are sent to the AI provider. Opt-in,
                   because Google's Limited Use policy asks for clear consent
                   before calendar data goes to a third party.
"""
from __future__ import annotations

import json

DEFAULTS = {
    'send_tasks': True,
    'event_titles': 'task',
    'hat_ids': None,
    'read_meetings': True,
    'follow_changes': True,
    'ai_sees_titles': False,
    'edit_meetings': False,
    'auto_sync': True,
    'auto_sync_on': ['add', 'change', 'remove'],
}
AUTO_KINDS = ('add', 'change', 'remove')
EVENT_TITLES = ('task', 'busy')
BUSY_TITLE = 'Busy'
MAX_HATS = 50


def load(raw):
    """Stored JSON (or None) -> a complete prefs dict."""
    prefs = dict(DEFAULTS)
    try:
        stored = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        for key in DEFAULTS:
            if key in stored:
                prefs[key] = stored[key]
    return prefs


def validate(current, changes):
    """Apply a partial update. Returns (new_prefs, error). Unknown keys and
    wrong types are refused rather than silently dropped, so a client bug
    shows up instead of a setting quietly not saving."""
    if not isinstance(changes, dict):
        return None, 'Send an object of settings.'
    new = dict(current)
    for key, value in changes.items():
        if key not in DEFAULTS:
            return None, f'Unknown setting: {key}'
        if key in ('send_tasks', 'read_meetings', 'follow_changes', 'ai_sees_titles',
                   'auto_sync', 'edit_meetings'):
            if not isinstance(value, bool):
                return None, f'{key} must be true or false'
        elif key == 'auto_sync_on':
            if (not isinstance(value, list)
                    or not all(isinstance(k, str) and k in AUTO_KINDS for k in value)):
                return None, f'auto_sync_on must be a list of: {", ".join(AUTO_KINDS)}'
            value = [k for k in AUTO_KINDS if k in value]
        elif key == 'event_titles':
            if value not in EVENT_TITLES:
                return None, f'event_titles must be one of: {", ".join(EVENT_TITLES)}'
        elif key == 'hat_ids':
            if value is not None:
                if (not isinstance(value, list) or len(value) > MAX_HATS
                        or not all(isinstance(h, int) and not isinstance(h, bool) for h in value)):
                    return None, 'hat_ids must be null (every hat) or a list of hat ids'
                value = sorted(set(value))
        new[key] = value
    return new, None


def dump(prefs):
    return json.dumps(prefs, sort_keys=True)


def sends(prefs, task):
    """Does this task go to this calendar?"""
    if not prefs['send_tasks']:
        return False
    if prefs['hat_ids'] is None:
        return True
    return task.hat_id in prefs['hat_ids']


def event_title(prefs, task):
    return task.description if prefs['event_titles'] == 'task' else BUSY_TITLE


def auto(prefs, kind):
    """Should this kind of change sync on its own to this calendar?"""
    return bool(prefs['send_tasks'] and prefs['auto_sync'] and kind in prefs['auto_sync_on'])
