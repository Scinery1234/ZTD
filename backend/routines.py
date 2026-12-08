"""Gentle daily reminders: an optional morning "plan your day" nudge and an
evening "wind down" nudge, at times the user picks, in their own time zone.

Pure logic lives here so it can be tested without a server; app.py owns the
database table, the routes and the background loop that sends the emails.
"""
from datetime import datetime, timedelta
import re

try:
    import pytz
except ImportError:          # pragma: no cover
    pytz = None

KINDS = ("morning", "evening")
DEFAULT_TIMES = {"morning": "08:00", "evening": "20:30"}
# A reminder is still sent if the server was asleep or busy at the exact
# minute, but not hours later: a 7am nudge arriving at noon is just noise.
SEND_WINDOW = timedelta(hours=2)
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def valid_time(value):
    """'HH:MM' (24-hour) or None."""
    if isinstance(value, str) and _TIME_RE.match(value.strip()):
        return value.strip()
    return None


def valid_tz(value):
    if pytz is not None and isinstance(value, str) and value in pytz.all_timezones_set:
        return value
    return None


def local_now(tz_name, now_utc=None):
    now_utc = now_utc or datetime.utcnow()
    tz = valid_tz(tz_name)
    if tz is None:
        return now_utc
    return pytz.utc.localize(now_utc).astimezone(pytz.timezone(tz)).replace(tzinfo=None)


def due_kinds(settings, now_utc=None):
    """Which reminders are due right now for one settings row (an object with
    morning_on, morning_time, last_morning, evening_on, ... and tz).
    Returns [(kind, local_date_iso)]."""
    local = local_now(getattr(settings, "tz", None), now_utc)
    today = local.date().isoformat()
    out = []
    for kind in KINDS:
        if not getattr(settings, f"{kind}_on", False):
            continue
        t = valid_time(getattr(settings, f"{kind}_time", None))
        if not t:
            continue
        if getattr(settings, f"last_{kind}", None) == today:
            continue
        h, m = (int(x) for x in t.split(":"))
        target = local.replace(hour=h, minute=m, second=0, microsecond=0)
        if target <= local < target + SEND_WINDOW:
            out.append((kind, today))
    return out
