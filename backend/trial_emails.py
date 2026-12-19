"""The Premium trial email series: one short tip a day while someone's free
Premium pass runs, a "last day" email on the pass's final day, and a
"you're on Free" email the morning after it ends.

The series starts by itself when a pass starts (the automatic tester pass on
first sign-in, or "Give 10 days" in the admin panel). Pure logic lives here so
it can be tested without a server; app.py owns the columns on the user, the
unsubscribe route and the background loop that sends.

Rules
- Email 1 goes straight away. The rest go at 8am in the person's time zone
  (their reminder time zone if they set one, else Sydney), at most one a day.
- Tips 2-9 go on days 2-9 of the pass. If the pass is shorter, the remaining
  tips are skipped and the "last day" email goes on its final day.
- Email 10 ("Last day of Premium") goes on the last morning before the pass
  ends.
- Email 11 ("You're on happen Free") goes after the pass ends, only if the
  person is back on Free. If they paid or are on Pro, the series just stops.
- Nothing is sent once the person turns the tips off.
"""
from datetime import datetime, timedelta
import html as _html
import json
import os

try:
    import pytz
except ImportError:          # pragma: no cover
    pytz = None

DEFAULT_TZ = 'Australia/Sydney'
SEND_HOUR = 8
LAST_TIP = 9
LAST_DAY = 10
ENDED = 11
# One-off pauses: on these local dates nobody whose series began before the
# cutoff gets a tip (they got a one-off email instead), so their remaining
# tips shift back a day. Welcome, "last day" and "you're on Free" emails are
# tied to the pass dates and are never paused.
PAUSES = [
    # Plan your 2027 email, sent by hand at 8am Sydney on 20 Dec 2026.
    {'date': '2026-12-20', 'started_before': datetime(2026, 12, 19, 8, 0)},
]
STOP = 'stop'                # the series is over without another email

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'trial_emails.json')
_EMAILS = None


def emails():
    global _EMAILS
    if _EMAILS is None:
        with open(_PATH, encoding='utf-8') as fh:
            _EMAILS = {e['n']: e for e in json.load(fh)}
    return _EMAILS


def _local(dt_utc, tz_name):
    if pytz is None:
        return dt_utc
    try:
        tz = pytz.timezone(tz_name or DEFAULT_TZ)
    except Exception:
        tz = pytz.timezone(DEFAULT_TZ)
    return pytz.utc.localize(dt_utc).astimezone(tz).replace(tzinfo=None)


def local_date(dt_utc, tz_name):
    return _local(dt_utc, tz_name).date().isoformat()


def next_email(*, started_at, step, last_sent, off, tier, premium_until, now_utc, tz=None):
    """What to do for one person right now: an email number (1-11) to send,
    STOP to end the series without sending, or None to wait.

    started_at: when the series began (UTC), or None if not in a series.
    step: how many emails have been sent (0-11). last_sent: local date
    (YYYY-MM-DD) of the last send. premium_until: the pass end (UTC) or None.
    """
    if started_at is None or step is None or step >= ENDED or off:
        return None
    if step == 0:
        return 1
    local = _local(now_utc, tz)
    today = local.date()
    if last_sent == today.isoformat() or local.hour < SEND_HOUR:
        return None

    if premium_until is None:
        # The pass is over: ended on time, ended early, or the person paid
        # (paying clears premium_until and keeps their paid plan).
        return ENDED if tier == 'free' else STOP
    if premium_until <= now_utc:
        return None          # just expired; wait for the sweep to set the plan back

    # The last morning (SEND_HOUR local) that falls before the pass ends.
    last_day = (_local(premium_until, tz) - timedelta(hours=SEND_HOUR, seconds=1)).date()
    if step >= LAST_DAY:
        return None          # "last day" sent; wait for the pass to end
    if today >= last_day:
        return LAST_DAY
    if any(p['date'] == today.isoformat() and started_at < p['started_before'] for p in PAUSES):
        return None          # a one-off email went out instead today
    day = (today - _local(started_at, tz).date()).days + 1
    n = step + 1
    if n <= LAST_TIP and day >= n:
        return n
    return None


def first_name(name):
    first = (name or '').strip().split(' ')[0]
    return first or 'there'


def render(n, name, unsubscribe_url):
    """(subject, html, text) for email n."""
    e = emails()[n]
    who = first_name(name)
    html = (e['html'].replace('{{NAME}}', _html.escape(who))
            .replace('{{UNSUBSCRIBE_URL}}', _html.escape(unsubscribe_url, quote=True)))
    text = e['text'].replace('{{NAME}}', who).replace('{{UNSUBSCRIBE_URL}}', unsubscribe_url)
    return e['subject'], html, text
