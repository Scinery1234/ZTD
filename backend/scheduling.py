"""
Shared scheduling helpers for the AI hub tools (task assistant + coaches).

When the user mentions a concrete time ("exercise at 6am tomorrow"), the model
passes a clean task name plus scheduled_time / scheduled_date instead of baking
the time into the name. These helpers normalize those values and detect clashes
with tasks already on the user's timebox so the model can ask the user how to
resolve them rather than silently double-booking.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

try:
    import dateparser
except ImportError:  # pragma: no cover - dateparser ships with the app
    dateparser = None

try:
    import pytz
except ImportError:  # pragma: no cover - pytz is pinned in requirements.txt
    pytz = None

DEFAULT_DURATION = 30  # minutes, mirrors the Task model default

_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")


def local_now(tz_name=None):
    """What time it is for the user, as (naive local datetime, canonical tz name).

    The server runs in UTC, so its own clock is wrong for anyone elsewhere: for
    an Australian user it reports yesterday for roughly the first eleven hours
    of every day, and "9am" scheduled "later today" lands on tomorrow. The
    browser knows the real zone and sends its IANA name with each message; this
    turns that into the user's wall-clock time.

    The name is user-controlled and ends up in a prompt, so it is only used if
    it's a zone pytz recognises, and what's returned is pytz's own spelling of
    it — never the raw input. Anything else falls back to UTC, and the second
    value is None so callers can say the zone is a guess instead of pretending.
    """
    if pytz is not None and isinstance(tz_name, str) and tz_name in pytz.all_timezones_set:
        tz = pytz.timezone(tz_name)
        return datetime.now(tz).replace(tzinfo=None), tz.zone
    return datetime.utcnow(), None


# Common sense about the hour. The model was given the time but still
# treated 1:32am as part of a working day.
TIME_SENSE = (
    "Use common sense about the hour. Late at night (roughly 10pm to 5am) they "
    "are most likely winding down, in bed, or can't sleep — not mid-workday: "
    "don't ask how their work day is going or plan work for right now; ask how "
    "they're doing, and if it fits, gently say the rest can wait until tomorrow. "
    "Just after midnight, 'today' in their words often still means the day that "
    "just ended — check if it matters."
)


def part_of_day(hour):
    """'late at night', 'early morning', ... for an hour on the user's clock."""
    if hour < 5:
        return "late at night"
    if hour < 9:
        return "early morning"
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    if hour < 22:
        return "evening"
    return "late at night"


# A gap this long between two messages in one conversation is a new sitting.
SITTING_GAP = timedelta(hours=2)

HISTORY_TIME_NOTE = (
    "\nTIMING OF THIS CONVERSATION: the app puts a note like [sent yesterday "
    "at 16:10] at the start of a user message when time has passed since the "
    "one before. The user didn't type it; never write one yourself. When hours "
    "or days have passed, this is a new sitting: don't carry on as if it's the "
    "same moment, day, task or mood as before — notice the gap and the time "
    "now, and check in briefly before picking up where you left off."
)


def _local_from_iso(ts, tz_name):
    """A stored/browser ISO timestamp as a naive datetime on the user's clock."""
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:            # stored stamps are UTC without a zone
        if pytz is None:
            return dt
        dt = pytz.utc.localize(dt)
    if pytz is not None and tz_name:
        try:
            return dt.astimezone(pytz.timezone(tz_name)).replace(tzinfo=None)
        except Exception:
            pass
    return dt.astimezone(pytz.utc).replace(tzinfo=None) if pytz else dt.replace(tzinfo=None)


def _when(local_dt, now_local):
    days = (now_local.date() - local_dt.date()).days
    hm = local_dt.strftime("%H:%M")
    if days <= 0:
        return f"today at {hm}"
    if days == 1:
        return f"yesterday at {hm}"
    return f"{local_dt.strftime('%a')} {local_dt.day} {local_dt.strftime('%b')} at {hm}"


def _gap(delta):
    hours = delta.total_seconds() / 3600
    if hours < 24:
        return f"{round(hours)} hours"
    days = round(hours / 24)
    return f"{days} day{'s' if days != 1 else ''}"


def stamp_history(turns, message, now_local, tz_name):
    """The conversation as API messages, with a [sent ...] note on any user
    message that starts a new sitting (a new day, or SITTING_GAP since the one
    before). Without it a chat from yesterday afternoon and a message at
    1:32am read as one continuous session.

    `turns` are {role, content, ts?} dicts already trimmed and validated; the
    new `message` is being sent now.
    """
    out, prev = [], None
    for t in turns:
        content = t["content"]
        when = _local_from_iso(t.get("ts"), tz_name)
        if (t["role"] == "user" and when is not None and prev is not None
                and (when - prev >= SITTING_GAP or when.date() != prev.date())):
            content = f"[sent {_when(when, now_local)}] {content}"
        if when is not None:
            prev = when
        out.append({"role": t["role"], "content": content})
    if prev is not None and (now_local - prev >= SITTING_GAP or now_local.date() != prev.date()):
        message = (f"[sent {_when(now_local, now_local)}, {_gap(now_local - prev)} "
                   f"after the previous message] {message}")
    out.append({"role": "user", "content": message})
    return out


def clock_line(now, tz_name=None):
    """The sentence that tells the model when "now" is.

    Always states both the date and the time, and the zone — or says plainly
    that the zone is unknown. Without the time the model can't tell "this
    morning" from "tonight"; without the zone it can't tell whose clock it is.
    """
    stamp = f"{now.strftime('%Y-%m-%d')} ({now.strftime('%A')}) at {now.strftime('%H:%M')}"
    if tz_name:
        offset = pytz.timezone(tz_name).localize(now).strftime("%z") if pytz else ""
        offset = f"UTC{offset[:3]}:{offset[3:]}" if offset else ""
        where = f"{tz_name}{', ' + offset if offset else ''}"
        return (f"The current date and time for the user is {stamp} ({where}). "
                "You always know this — never say you can't tell the date or time. "
                "Resolve 'today', 'tonight', 'tomorrow', 'this afternoon' and "
                "weekday names from it.\n"
                f"It is {part_of_day(now.hour)} for them. {TIME_SENSE}")
    return (f"The current date and time is {stamp} UTC. The user's timezone is not "
            "known, so their local time may differ by up to a day: if the exact "
            "date or time matters for what they asked, ask what their local time is.")


def local_day(utc_dt, tz_name=None):
    """The calendar date a stored UTC timestamp falls on for the user."""
    if utc_dt is None:
        return None
    if pytz is not None and tz_name:
        try:
            return pytz.utc.localize(utc_dt).astimezone(pytz.timezone(tz_name)).date()
        except Exception:
            pass
    return utc_dt.date()


def age_phrase(utc_dt, tz_name=None, now_utc=None):
    """How long ago a stored UTC timestamp was, in words, on the user's calendar.

    Models are unreliable at date arithmetic: shown "2026-11-23" beside "today
    is 2026-12-05" they will often treat the older thing as current. Saying
    "12 days ago" outright is what lets them weigh it. Counted in the user's
    calendar days, so something from late last night is "yesterday", not
    "today", even when it was under 24 hours ago.
    """
    if utc_dt is None:
        return "at an unknown time"
    now_utc = now_utc or datetime.utcnow()
    then_day = local_day(utc_dt, tz_name)
    now_day = local_day(now_utc, tz_name)
    days = (now_day - then_day).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{round(days / 7)} weeks ago"
    if days < 365:
        return f"{round(days / 30)} months ago"
    years = round(days / 365)
    return "over a year ago" if years <= 1 else f"{years} years ago"


def stamp(utc_dt, tz_name=None, now_utc=None):
    """'12 days ago, Sun 23 Nov' — relative first (what the model needs), then
    the date so it can be quoted back to the user."""
    if utc_dt is None:
        return "at an unknown time"
    d = local_day(utc_dt, tz_name)
    return f"{age_phrase(utc_dt, tz_name, now_utc)}, {d.strftime('%a')} {d.day} {d.strftime('%b')}"


def parse_hhmm(value):
    """Normalize a time to 'HH:MM' (24h). Accepts '06:00', '6:00', or natural
    language like '6am' / '6.30 pm'. Returns None when there is no time."""
    text = (value or "").strip()
    if not text:
        return None
    m = _HHMM.match(text)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
        return None
    if dateparser is not None:
        parsed = dateparser.parse(text)
        if parsed is not None:
            return parsed.strftime("%H:%M")
    return None


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WEEKDAY = re.compile(
    r"^(this |next )?(mon|tue|tues|wed|weds|thu|thur|thurs|fri|sat|sun"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$")


def parse_due(value, now=None):
    """A typed due date ("tomorrow", "next Friday", "15 Jan") as YYYY-MM-DD, or
    None when it isn't a date. `now` is the person's own clock.

    A due date is something ahead, so "Monday" is the coming one and "15 Jan"
    in December is next month, not eleven months ago. dateparser alone reads
    both as past, and doesn't know "next Friday" at all."""
    text = " ".join(str(value or "").split())
    if not text:
        return None
    now = now or datetime.now()
    iso = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T ]\d.*)?$", text)
    if iso:
        try:
            datetime.strptime(iso.group(1), "%Y-%m-%d")
            return iso.group(1)
        except ValueError:
            return None
    low = re.sub(r"^(by|on|due|before) ", "", text.lower())
    if low in ("tonight", "this morning", "this afternoon", "this evening", "eod", "end of day",
               "end of the day"):
        return now.strftime("%Y-%m-%d")
    if low in ("eom", "end of month", "end of the month", "end of this month"):
        first_of_next = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
        return (first_of_next - timedelta(days=1)).strftime("%Y-%m-%d")
    day = _WEEKDAY.match(low)
    if day:
        target = next(i for i, name in enumerate(_WEEKDAYS) if name.startswith(day.group(2)[:3]))
        if day.group(1) == "next ":           # that day in next week (weeks start on Monday)
            ahead = 7 - now.weekday() + target
        else:                                 # the coming one; today counts
            ahead = (target - now.weekday()) % 7
        return (now + timedelta(days=ahead)).strftime("%Y-%m-%d")
    if dateparser is None:
        return None
    try:
        parsed = dateparser.parse(low, settings={"PREFER_DATES_FROM": "future", "RELATIVE_BASE": now})
    except Exception:                         # dateparser trips over some odd input
        return None
    return parsed.strftime("%Y-%m-%d") if parsed else None


def resolve_date(date_text, time_hhmm, now=None):
    """Resolve a natural-language date to YYYY-MM-DD. With a time but no date,
    schedule for today if the time is still ahead, otherwise tomorrow."""
    now = now or datetime.now()
    text = (date_text or "").strip()
    if text:
        if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
            return text
        if dateparser is not None:
            parsed = dateparser.parse(
                text, settings={"PREFER_DATES_FROM": "future",
                                "RELATIVE_BASE": now})
            if parsed is not None:
                return parsed.strftime("%Y-%m-%d")
        # Unparseable date text — fall through to the default rule.
    if not time_hhmm:
        return None
    h, mi = (int(p) for p in time_hhmm.split(":"))
    if (h, mi) <= (now.hour, now.minute):
        return (now + timedelta(days=1)).strftime("%Y-%m-%d")
    return now.strftime("%Y-%m-%d")


def parse_duration(value):
    """Minutes as int, or None for default. Accepts int, '45', '45 min'."""
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    text = (str(value or "")).strip()
    m = re.match(r"^(\d+)", text)
    if m and int(m.group(1)) > 0:
        return int(m.group(1))
    return None


def _mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def find_clash(Task, user_id, date_str, time_hhmm, duration, exclude_id=None,
               busy_model=None):
    """Return the first already-scheduled task overlapping the proposed window
    on that date, or None. Tasks with no scheduled_time never clash. With
    busy_model, meetings read from the user's calendars count too."""
    start = _mins(time_hhmm)
    end = start + (duration or DEFAULT_DURATION)
    q = Task.query.filter(Task.user_id == user_id,
                          Task.scheduled_time.isnot(None))
    for t in q.all():
        if exclude_id is not None and t.id == exclude_id:
            continue
        t_date = t.scheduled_date or t.due
        if t_date != date_str:
            continue
        try:
            ts = _mins(t.scheduled_time)
        except Exception:
            continue
        te = ts + (t.duration or DEFAULT_DURATION)
        if start < te and end > ts:
            return t
    if busy_model is not None:
        return find_calendar_clash(busy_model, user_id, date_str, start, end)
    return None


def find_calendar_clash(Busy, user_id, date_str, start, end):
    """First meeting from the user's own calendar (as last read by a calendar
    pull) overlapping [start, end) minutes on that date. Returned shaped like a
    task, so clash_info and the prompts treat it the same. The meeting's name
    is only included if the user let coaches see meeting names
    (Busy.for_ai decides); otherwise the AI just learns the time is taken."""
    from types import SimpleNamespace
    try:
        rows = Busy.for_ai(user_id, date_str)
    except Exception:
        return None
    for b_start, b_end, title in rows:
        try:
            bs, be = _mins(b_start), _mins(b_end)
        except Exception:
            continue
        if start < be and end > bs:
            return SimpleNamespace(
                description=(f"{title} (on your calendar)" if title
                             else "an event on your calendar"),
                scheduled_time=b_start, duration=be - bs,
                scheduled_date=date_str, due=None)
    return None


def clash_info(task):
    """Compact description of a clashing task for the model's tool result."""
    dur = task.duration or DEFAULT_DURATION
    start = _mins(task.scheduled_time)
    end = start + dur
    return {
        "conflicts_with": task.description,
        "conflict_time": f"{start // 60:02d}:{start % 60:02d}–{end // 60:02d}:{end % 60:02d}",
        "conflict_date": task.scheduled_date or task.due,
    }


# Prompt guidance shared by the coaches and the task assistant.
SCHEDULING_GUIDANCE = (
    "\n\nSCHEDULING: When the user commits to a specific time ('exercise at "
    "6am', 'call mum tomorrow at 3pm'), do NOT bake the time into the task "
    "name. Pass a clean, time-free name and set scheduled_time (24h HH:MM) "
    "plus scheduled_date (natural language like 'tomorrow' is fine; omit it "
    "to mean the next upcoming occurrence of that time). If the tool reports "
    "a clash with an already-scheduled task or a meeting on their calendar, do not force it: tell the user "
    "briefly what it clashes with and ask how to proceed — a different time, "
    "keep both anyway, or leave it unscheduled — then act on their answer "
    "(re-save with allow_clash true only if they explicitly want both)."
)
