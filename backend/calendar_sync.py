"""
Reading the user's Google Calendar / Outlook back into the app.

Pushing tasks out as busy blocks lives in app.py. This module holds the pure
pieces of the other direction, so they can be tested without a network:

* turning a provider's event into one shape (`busy` dicts with aware local
  datetimes), skipping what shouldn't block time: cancelled, declined,
  "free"/transparent and all-day events;
* splitting an event into per-day segments for the timebox grid;
* the "slot" string a task remembers per provider ("2026-12-11 09:00/45"), the
  last start and length both sides agreed on. Comparing the calendar's current
  slot with it tells who moved: if the calendar's slot differs, the user moved
  the event in their calendar; if it matches, any difference is an app edit
  that hasn't been pushed yet, and must not be undone.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone as dt_timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python 3.9+ has zoneinfo
    ZoneInfo = None

MAX_RANGE_DAYS = 31        # widest window one pull may ask for
MAX_SINGLE_LOOKUPS = 25    # linked events fetched one by one per pull


def tz_of(name):
    """ZoneInfo for an IANA name, or UTC if it's missing or unknown."""
    if ZoneInfo is not None and name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return dt_timezone.utc


_FRACTION = re.compile(r'(\.\d{6})\d+')


def parse_dt(value, assume_tz=None):
    """Parse an ISO-8601 timestamp from Google or Microsoft Graph into an aware
    datetime. Graph sends seven fractional digits and no offset (the zone is
    given separately), so trim the fraction and attach `assume_tz`."""
    if not value:
        return None
    s = _FRACTION.sub(r'\1', value.strip())
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=assume_tz or dt_timezone.utc)
    return dt


def slot_string(date_str, hhmm, duration):
    return f'{date_str} {hhmm}/{int(duration)}'


def slot_from_local(start_local, end_local):
    """(date, 'HH:MM', minutes) for an event's local start and end."""
    minutes = max(1, int((end_local - start_local).total_seconds() // 60))
    return start_local.strftime('%Y-%m-%d'), start_local.strftime('%H:%M'), minutes


def slot_from_naive_times(start_iso, end_iso):
    """Slot for the naive 'YYYY-MM-DDTHH:MM:SS' pair a push sends, so the slot
    remembered after a push is exactly what the calendar will report back
    (pushes clamp at midnight, so this can be shorter than the task)."""
    start = datetime.fromisoformat(start_iso)
    end = datetime.fromisoformat(end_iso)
    return slot_string(*slot_from_local(start, end))


def _declined(attendees, self_key='self'):
    for a in attendees or []:
        if a.get(self_key) and a.get('responseStatus') == 'declined':
            return True
    return False


def google_busy(ev, tz):
    """A Google event as a busy dict, or None if it shouldn't block time."""
    if not ev or ev.get('status') == 'cancelled':
        return None
    start, end = ev.get('start') or {}, ev.get('end') or {}
    if 'dateTime' not in start or 'dateTime' not in end:
        return None                               # all-day
    if ev.get('transparency') == 'transparent':
        return None                               # marked "Free"
    if _declined(ev.get('attendees')):
        return None
    s, e = parse_dt(start['dateTime']), parse_dt(end['dateTime'])
    if not s or not e or e <= s:
        return None
    organizer = ev.get('organizer') or {}
    others = [a for a in ev.get('attendees') or [] if not a.get('self') and not a.get('resource')]
    return {'provider': 'google', 'id': ev.get('id'),
            'title': ev.get('summary') or 'Busy',
            'start': s.astimezone(tz), 'end': e.astimezone(tz),
            # Only the organiser (or guests the organiser allowed) can change
            # a meeting's time; the app won't offer it otherwise.
            'can_modify': bool(organizer.get('self') or ev.get('guestsCanModify')),
            'has_guests': bool(others),
            'recurring': bool(ev.get('recurringEventId'))}


def google_event_slot(ev, tz):
    """Slot of a Google event the app pushed, ignoring busy/free filters (the
    user may have marked our block "Free" — it's still where they put it).
    None if the event is gone."""
    if not ev or ev.get('status') == 'cancelled':
        return None
    start, end = ev.get('start') or {}, ev.get('end') or {}
    s, e = parse_dt(start.get('dateTime')), parse_dt(end.get('dateTime'))
    if not s or not e or e <= s:
        return None
    return slot_string(*slot_from_local(s.astimezone(tz), e.astimezone(tz)))


def _ms_times(ev):
    start, end = ev.get('start') or {}, ev.get('end') or {}
    s_tz = tz_of(start.get('timeZone') or 'UTC')
    e_tz = tz_of(end.get('timeZone') or 'UTC')
    return parse_dt(start.get('dateTime'), s_tz), parse_dt(end.get('dateTime'), e_tz)


def ms_busy(ev, tz):
    """An Outlook (Graph) event as a busy dict, or None."""
    if not ev or ev.get('isCancelled') or ev.get('isAllDay'):
        return None
    if (ev.get('showAs') or 'busy') in ('free', 'workingElsewhere'):
        return None
    if ((ev.get('responseStatus') or {}).get('response')) == 'declined':
        return None
    s, e = _ms_times(ev)
    if not s or not e or e <= s:
        return None
    return {'provider': 'microsoft', 'id': ev.get('id'),
            'title': ev.get('subject') or 'Busy',
            'start': s.astimezone(tz), 'end': e.astimezone(tz)}


def ms_event_slot(ev, tz):
    if not ev or ev.get('isCancelled'):
        return None
    s, e = _ms_times(ev)
    if not s or not e or e <= s:
        return None
    return slot_string(*slot_from_local(s.astimezone(tz), e.astimezone(tz)))


def day_segments(busy):
    """Split a busy event into per-day pieces for the grid:
    [{'date', 'start': 'HH:MM', 'end': 'HH:MM'}]. A piece that runs to
    midnight ends at '24:00'."""
    out = []
    s, e = busy['start'], busy['end']
    cur = s
    while cur < e:
        day_end = (cur + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        piece_end = min(e, day_end)
        end_label = '24:00' if piece_end == day_end else piece_end.strftime('%H:%M')
        if piece_end > cur:
            out.append({'date': cur.strftime('%Y-%m-%d'),
                        'start': cur.strftime('%H:%M'), 'end': end_label})
        cur = day_end
        if len(out) > MAX_RANGE_DAYS:
            break
    return out


def parse_range(start_str, end_str, tz):
    """Validated [start, end) window from two YYYY-MM-DD strings (end inclusive
    in the request, so a one-day pull is start == end). Returns
    (start_date, end_date, start_utc, end_utc) or raises ValueError."""
    start_d = datetime.strptime(start_str, '%Y-%m-%d').date()
    end_d = datetime.strptime(end_str or start_str, '%Y-%m-%d').date()
    if end_d < start_d:
        raise ValueError('end is before start')
    if (end_d - start_d).days >= MAX_RANGE_DAYS:
        raise ValueError(f'ask for at most {MAX_RANGE_DAYS} days at a time')
    start_local = datetime(start_d.year, start_d.month, start_d.day, tzinfo=tz)
    end_local = datetime(end_d.year, end_d.month, end_d.day, tzinfo=tz) + timedelta(days=1)
    return (start_d, end_d, start_local.astimezone(dt_timezone.utc),
            end_local.astimezone(dt_timezone.utc))
