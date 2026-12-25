from flask import (Flask, request, jsonify, send_from_directory, Response, redirect,
                   stream_with_context, has_request_context)
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sqlalchemy import text, event as sa_event
from sqlalchemy.exc import DatabaseError, DataError, IntegrityError
from werkzeug.exceptions import HTTPException
from contextlib import contextmanager
import hmac
import time as _time
from flask_jwt_extended import (
    JWTManager, create_access_token, jwt_required, get_jwt_identity,
    verify_jwt_in_request
)
from werkzeug.security import generate_password_hash, check_password_hash
import os
import re
import json
from html import escape as html_escape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from datetime import datetime, timedelta
import stripe
import resend
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
from dotenv import load_dotenv
try:
    from emails import verify_html, VERIFY_SUBJECT, welcome_html, WELCOME_SUBJECT
    from emails import routine_html, routine_subject, plan_email_html
    import emails as emails_mod
except ImportError:
    # When run as `python -m flask --app backend.app`, backend/ isn't on sys.path
    import importlib.util as _ilu, os as _os
    _spec = _ilu.spec_from_file_location(
        'emails', _os.path.join(_os.path.dirname(__file__), 'emails.py')
    )
    _mod = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_mod)
    verify_html = _mod.verify_html; VERIFY_SUBJECT = _mod.VERIFY_SUBJECT
    welcome_html = _mod.welcome_html; WELCOME_SUBJECT = _mod.WELCOME_SUBJECT
    routine_html = _mod.routine_html; routine_subject = _mod.routine_subject
    plan_email_html = _mod.plan_email_html
    emails_mod = _mod

load_dotenv()

try:
    import calendar_prefs
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import calendar_prefs

try:
    import subtasks as subtasks_mod
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import subtasks as subtasks_mod

try:
    import scheduling
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import scheduling

try:
    import field_crypto
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import field_crypto
EncryptedText = field_crypto.EncryptedText

# static_folder=None: don't let Flask's built-in /static route shadow the
# React build's /static/* assets, which the SPA catch-all below serves.
app = Flask(__name__, static_folder=None)

# Restrict CORS to the known frontend origin in production.
# The iOS/iPadOS shell (Capacitor) serves the same web build from a native
# WKWebView, so its requests arrive from capacitor://localhost rather than the
# web origin — without these the mobile app can't reach the API at all.
_NATIVE_ORIGINS = [
    'capacitor://localhost',   # iOS
    'ionic://localhost',       # iOS (older webview scheme)
    'http://localhost',        # Android / live-reload during development
]


def _origin_variants(url):
    """Browser origins for a configured address. A browser's Origin is just
    scheme://host[:port] — no path, no trailing slash — so normalise to that,
    and accept both the www. and bare forms: one mistyped character here
    blocks the whole site from its own API."""
    url = (url or '').strip().strip('"\'')
    if not url:
        return []
    if '://' not in url:
        url = 'https://' + url
    parts = urlsplit(url)
    if not parts.netloc:
        return []
    host = parts.netloc.lower()
    out = [f'{parts.scheme.lower()}://{host}']
    if host.startswith('www.'):
        out.append(f'{parts.scheme.lower()}://{host[4:]}')
    elif host.count('.') == 1:            # bare domain like madehappen.com
        out.append(f'{parts.scheme.lower()}://www.{host}')
    return out


def _allowed_origins(frontend_url, extra=''):
    """'*' when nothing is configured (as before); otherwise the configured
    site(s) plus the native app shells. CORS_ORIGINS adds more, comma-separated."""
    configured = []
    for raw in [frontend_url or ''] + (extra or '').split(','):
        for o in _origin_variants(raw):
            if o not in configured:
                configured.append(o)
    if not configured:
        return '*'
    return configured + ['http://localhost:3000'] + _NATIVE_ORIGINS


CORS(app, origins=_allowed_origins(os.getenv('FRONTEND_URL'), os.getenv('CORS_ORIGINS')))


# === Every /api answer is JSON the app can show ===
# Flask's own error pages are HTML. The app can't read those, and told people
# "Expected JSON but received HTML ... REACT_APP_API_URL" when all they had done
# was mistype their password too many times.

_ERROR_TEXT = {
    400: "That request didn't make sense to the server. Please try again.",
    404: 'Not found.',
    405: "That isn't possible here.",
    413: 'That is too big to send.',
    415: 'The server expected JSON.',
    429: 'Too many tries. Please wait a few minutes, then try again.',
}


@app.errorhandler(HTTPException)
def _json_error(e):
    if not request.path.startswith('/api/') or not e.code or e.code < 400 or e.response is not None:
        return e
    response = e.get_response()
    response.data = json.dumps({'error': _ERROR_TEXT.get(
        e.code, 'Something went wrong on our side. Please try again in a minute.')})
    response.content_type = 'application/json'
    return response


@app.errorhandler(DataError)
def _bad_data(e):
    """The database wouldn't store a value: too long, or the wrong kind."""
    db.session.rollback()
    app.logger.warning('[bad-data] %s %s: %s', request.method, request.path, type(e.orig).__name__)
    return jsonify({'error': "Something in that is too long or isn't valid, so it wasn't saved."}), 400


def _drop_nul(value):
    """Text pasted from some PDFs carries NUL characters, which Postgres refuses."""
    if isinstance(value, str):
        return value.replace('\x00', '')
    if isinstance(value, list):
        return [_drop_nul(v) for v in value]
    if isinstance(value, dict):
        return {k: _drop_nul(v) for k, v in value.items()}
    return value


@app.before_request
def _check_json_body():
    """Every route here reads a JSON object: answer anything else once, here."""
    if not request.path.startswith('/api/') or request.method in ('GET', 'HEAD', 'OPTIONS') \
            or not request.is_json or request.path == '/api/stripe/webhook':
        return None
    data = request.get_json(silent=True)
    if data is not None and not isinstance(data, dict):
        return jsonify({'error': 'The server expected a JSON object.'}), 400
    if data and b'\\u0000' in request.get_data():
        cleaned = _drop_nul(data)        # same object, so request.json sees it too
        data.clear()
        data.update(cleaned)
    return None

# --- Configuration ---

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _sqlalchemy_database_uri() -> str:
    """Local dev uses SQLite; use DATABASE_URL (e.g. Railway Postgres) in production."""
    default_sqlite = f"sqlite:///{os.path.join(BASE_DIR, 'ztd.db')}"
    url = os.getenv("DATABASE_URL", default_sqlite)
    # Heroku / Railway: postgres:// is deprecated in SQLAlchemy; normalize to postgresql+psycopg2
    if url.startswith("postgres://"):
        url = "postgresql+psycopg2://" + url.removeprefix("postgres://")
    elif url.startswith("postgresql://") and not url.startswith("postgresql+psycopg2://"):
        url = "postgresql+psycopg2://" + url.removeprefix("postgresql://")
    if url.startswith("postgresql+psycopg2://"):
        parts = urlsplit(url)
        q = dict(parse_qsl(parts.query, keep_blank_values=True))
        ssl = os.getenv("DATABASE_SSLMODE", "require")
        if "sslmode" not in q and ssl and ssl.lower() != "disable":
            q["sslmode"] = ssl
        if q and urlencode(q) != parts.query:
            url = urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment)
            )
    return url


app.config["SQLALCHEMY_DATABASE_URI"] = _sqlalchemy_database_uri()
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['JWT_SECRET_KEY'] = os.getenv('JWT_SECRET_KEY', 'dev-secret-change-in-production')
app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(days=30)

db = SQLAlchemy(app)
jwt = JWTManager(app)

@jwt.expired_token_loader
def expired_token_callback(jwt_header, jwt_payload):
    return jsonify({'error': 'Token has expired', 'token_expired': True}), 401

@jwt.invalid_token_loader
def invalid_token_callback(error):
    return jsonify({'error': 'Invalid token', 'token_expired': True}), 401

@jwt.unauthorized_loader
def missing_token_callback(error):
    return jsonify({'error': 'Authorization required', 'token_expired': True}), 401

stripe.api_key = os.getenv('STRIPE_SECRET_KEY', '')

# --- Rate limiter (in-memory; swap storage_uri for Redis in production) ---
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri='memory://',
)

# --- Security headers ---
@app.after_request
def add_security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=(), payment=()'
    # HSTS only when behind HTTPS proxy (Railway sets X-Forwarded-Proto)
    if request.headers.get('X-Forwarded-Proto') == 'https':
        response.headers['Strict-Transport-Security'] = 'max-age=63072000; includeSubDomains; preload'
    return response

# --- Membership Tiers ---
TIERS = {
    'free':    {'name': 'Free',    'max_tasks': 10,   'price': 0},
    'pro':     {'name': 'Pro',     'max_tasks': None,  'price': 9},
    'premium': {'name': 'Premium', 'max_tasks': None,  'price': 19},
}

# Keep in step with frontend/src/constants/tiers.js and the homepage.
TIER_FEATURES = {
    'free':    ['Up to 10 active tasks', 'Hats, goals and Timebox', 'All AI coaches', '3 Loose Threads', '30 days of history'],
    'pro':     ['Unlimited tasks', 'Focus timer', 'Export to CSV or JSON', '10 Loose Threads', '90 days of history'],
    'premium': ['Everything in Pro', 'Natural voice, 1 hour a week', 'Calendar sync', 'Task notes', "Today's wins and analytics", 'Unlimited Loose Threads and full history'],
}

ARCHIVE_DAYS = {'free': 30, 'pro': 90, 'premium': None}   # None = unlimited
LT_LIMITS    = {'free': 3,  'pro': 10,  'premium': None}   # Loose Threads count limits


# --- Models ---
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    tier = db.Column(db.String(20), default='free')
    stripe_customer_id = db.Column(db.String(100), nullable=True)
    stripe_subscription_id = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    email_verified = db.Column(db.Boolean, default=False)
    # A free Premium pass given from the admin panel: Premium until this time,
    # then back to pass_prev_tier. Cleared when the person pays.
    premium_until = db.Column(db.DateTime, nullable=True)
    pass_prev_tier = db.Column(db.String(20), nullable=True)
    # Premium trial emails (see trial_emails.py): when the series started, how
    # many have gone, the local date of the last one, and whether they opted out.
    trial_started_at = db.Column(db.DateTime, nullable=True)
    trial_step = db.Column(db.Integer, nullable=True)
    trial_last_sent = db.Column(db.String(10), nullable=True)
    trial_emails_off = db.Column(db.Boolean, default=False)
    # The 30-day Premium trial with a card, started from /plan. One per person.
    card_trial_at = db.Column(db.DateTime, nullable=True)
    card_trial_ends = db.Column(db.DateTime, nullable=True)
    card_trial_reminded = db.Column(db.Boolean, default=False)
    # Where they first came from before signing up (google, instagram, plan...).
    signup_source = db.Column(db.String(40), nullable=True)
    # Left out of the admin panel's counts (the owner's own testing).
    exclude_from_stats = db.Column(db.Boolean, default=False)

    tasks = db.relationship('Task', backref='user', lazy=True, cascade='all, delete-orphan')
    done_tasks = db.relationship('DoneTask', backref='user', lazy=True, cascade='all, delete-orphan')
    hats = db.relationship('Hat', backref='user', lazy=True, cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id,
            'email': self.email,
            'name': self.name,
            'tier': self.tier,
            'tier_name': TIERS[self.tier]['name'],
            'created_at': self.created_at.isoformat(),
            'email_verified': bool(self.email_verified),
            'premium_until': self.premium_until.isoformat() + 'Z' if self.premium_until else None,
            'no_stats': bool(self.exclude_from_stats),
        }


class Hat(db.Model):
    """A workspace / area of life that groups tasks."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    name = db.Column(EncryptedText, nullable=False)   # encrypted at rest
    emoji = db.Column(db.String(10), default='🎩')
    color = db.Column(db.String(20), default='#667eea')
    position = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    tasks = db.relationship('Task', backref='hat', lazy=True)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'emoji': self.emoji,
            'color': self.color,
            'position': self.position,
        }


class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    hat_id = db.Column(db.Integer, db.ForeignKey('hat.id'), nullable=True)
    description = db.Column(EncryptedText, nullable=False)   # encrypted at rest
    category = db.Column(db.String(100), default='')
    priority = db.Column(db.String(50), default='')
    recurring = db.Column(db.String(50), default='')
    due = db.Column(db.String(20), nullable=True)
    position = db.Column(db.Integer, default=0)
    subtasks = db.Column(EncryptedText, default='[]')   # JSON: [{id, text, done}]
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    duration = db.Column(db.Integer, default=30)           # minutes
    scheduled_time = db.Column(db.String(5), nullable=True)  # HH:MM
    scheduled_date = db.Column(db.String(10), nullable=True) # YYYY-MM-DD
    locked = db.Column(db.Boolean, default=False)            # locked in timebox
    notes = db.Column(EncryptedText, nullable=True)                # rich notes (premium)
    pomodoro_count = db.Column(db.Integer, default=0)        # focus sessions logged (premium)
    gcal_event_id = db.Column(db.String(200), nullable=True) # Google Calendar event id
    ms_event_id   = db.Column(db.String(200), nullable=True) # Microsoft Outlook event id
    # Last slot ("YYYY-MM-DD HH:MM/minutes") this task and its calendar event
    # agreed on, per provider. Lets a pull tell a move made in the calendar
    # (event differs from this) from an app edit not yet pushed (event matches).
    gcal_synced_slot = db.Column(db.String(40), nullable=True)
    ms_synced_slot   = db.Column(db.String(40), nullable=True)
    milestone_id = db.Column(db.Integer, nullable=True)      # links task → goal milestone

    def subtasks_list(self):
        return subtasks_mod.normalize(self.subtasks)

    def to_dict(self):
        return {
            'id': self.id,
            'hat_id': self.hat_id,
            'description': self.description,
            'category': self.category or '',
            'priority': self.priority or '',
            'recurring': self.recurring or '',
            'due': self.due,
            'position': self.position,
            'subtasks': self.subtasks_list(),
            'duration': self.duration if self.duration is not None else 30,
            'scheduled_time': self.scheduled_time,
            'scheduled_date': self.scheduled_date,
            'locked': bool(self.locked),
            'notes': self.notes or '',
            'pomodoro_count': self.pomodoro_count or 0,
            'gcal_event_id': self.gcal_event_id,
            'ms_event_id': self.ms_event_id,
            'milestone_id': self.milestone_id,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class DoneTask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    hat_id = db.Column(db.Integer, db.ForeignKey('hat.id'), nullable=True)
    description = db.Column(EncryptedText, nullable=False)   # encrypted at rest
    category = db.Column(db.String(100), default='')
    priority = db.Column(db.String(50), default='')
    recurring = db.Column(db.String(50), default='')
    due = db.Column(db.String(20), nullable=True)
    last_done = db.Column(db.String(20), nullable=True)
    subtasks = db.Column(EncryptedText, default='[]')
    completed_at = db.Column(db.DateTime, default=datetime.utcnow)
    added_at = db.Column(db.DateTime, nullable=True)   # the task's created_at, kept for restoring
    notes = db.Column(EncryptedText, nullable=True)
    restore = db.Column(db.Text, nullable=True)        # JSON: _RESTORE_FIELDS, for un-ticking

    def subtasks_list(self):
        return subtasks_mod.normalize(self.subtasks)

    def to_dict(self):
        return {
            'id': self.id,
            'hat_id': self.hat_id,
            'description': self.description,
            'category': self.category or '',
            'priority': self.priority or '',
            'recurring': self.recurring or '',
            'due': self.due,
            'last_done': self.last_done,
            'subtasks': self.subtasks_list(),
            'completed_at': self.completed_at.isoformat(),
            'notes': self.notes or '',
        }


class CalendarConnection(db.Model):
    """One row per (user, provider) pair. Stores OAuth tokens."""
    __tablename__ = 'calendar_connection'
    id            = db.Column(db.Integer, primary_key=True)
    user_id       = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    provider      = db.Column(db.String(20), nullable=False)   # 'google' | 'microsoft'
    access_token  = db.Column(EncryptedText, nullable=False)    # encrypted at rest
    refresh_token = db.Column(EncryptedText, nullable=True)
    expires_at    = db.Column(db.DateTime, nullable=True)
    calendar_id   = db.Column(db.String(200), default='primary')
    prefs         = db.Column(db.Text, nullable=True)   # JSON; see calendar_prefs.py
    __table_args__ = (db.UniqueConstraint('user_id', 'provider', name='uq_cal_user_provider'),)

    def prefs_dict(self):
        return calendar_prefs.load(self.prefs)

    def to_dict(self):
        return {
            'provider': self.provider,
            'calendar_id': self.calendar_id,
            'connected': True,
            'prefs': self.prefs_dict(),
        }


class CalendarBusy(db.Model):
    """Busy time read from the user's own calendars (meetings, appointments),
    one row per event per day it touches. A cache, rebuilt for each window the
    app pulls, so the AI can avoid double-booking without calling Google or
    Microsoft mid-conversation. Events the app pushed for its own tasks are
    not stored here: the tasks already stand for them."""
    __tablename__ = 'calendar_busy'
    id       = db.Column(db.Integer, primary_key=True)
    user_id  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    provider = db.Column(db.String(20), nullable=False)
    event_id = db.Column(db.String(300), nullable=False)
    date     = db.Column(db.String(10), nullable=False)   # YYYY-MM-DD, local
    start    = db.Column(db.String(5), nullable=False)    # HH:MM
    end      = db.Column(db.String(5), nullable=False)    # HH:MM, '24:00' = midnight
    title    = db.Column(db.String(300), default='')
    # Whether the user may change this meeting from the timebox: they can
    # modify it in Google and it fits in one day. Plus what the confirmation
    # screen needs to warn about.
    editable   = db.Column(db.Boolean, default=False)
    has_guests = db.Column(db.Boolean, default=False)
    recurring  = db.Column(db.Boolean, default=False)

    def to_dict(self):
        return {'provider': self.provider, 'id': self.event_id, 'date': self.date,
                'start': self.start, 'end': self.end, 'title': self.title or '',
                'editable': bool(self.editable), 'has_guests': bool(self.has_guests),
                'recurring': bool(self.recurring)}

    @classmethod
    def for_ai(cls, user_id, date_str):
        """Busy time on one day as the AI may see it: (start, end, title),
        where title is None unless the user let coaches see meeting names
        for that calendar (calendar_prefs ai_sees_titles)."""
        allowed = {c.provider for c in CalendarConnection.query.filter_by(user_id=user_id).all()
                   if c.prefs_dict()['ai_sees_titles']}
        return [(b.start, b.end, (b.title or None) if b.provider in allowed else None)
                for b in cls.query.filter_by(user_id=user_id, date=date_str).all()]


class CalendarOrphan(db.Model):
    """A calendar event whose task was deleted. Tasks are deleted from many
    places (the list, the timebox, the AI, undo); recording the event here,
    at the database level, means none of them leave it stranded in the
    user's calendar. The next sync removes it, if the user lets removals sync."""
    __tablename__ = 'calendar_orphan'
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    provider   = db.Column(db.String(20), nullable=False)
    event_id   = db.Column(db.String(300), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


@sa_event.listens_for(Task, 'before_delete')
def _remember_task_calendar_events(mapper, connection, target):
    """A deleted task's events become orphans to clean up. Completing a task
    deletes its row too, but sets _keep_calendar_event: the event stays in the
    calendar as a record of what was done."""
    if getattr(target, '_keep_calendar_event', False):
        return
    for provider, event_id in (('google', target.gcal_event_id),
                               ('microsoft', target.ms_event_id)):
        if event_id:
            connection.execute(CalendarOrphan.__table__.insert().values(
                user_id=target.user_id, provider=provider, event_id=event_id,
                created_at=datetime.utcnow()))


class ChatUndo(db.Model):
    """One per AI-chat turn that mutated tasks. Stores inverse operations so the
    whole turn can be undone as a single unit (per-turn undo stack)."""
    __tablename__ = 'chat_undo'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    summary = db.Column(db.String(300), default='')
    payload = db.Column(db.Text, default='[]')   # JSON list of inverse ops


class ChatThread(db.Model):
    """The active conversation for one hub tool (task assistant or a coach),
    persisted server-side so closing the tab / switching devices never loses
    the chat — reopening the tool picks up where it left off."""
    __tablename__ = 'chat_thread'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    tool_id = db.Column(db.String(20), nullable=False)   # 'assistant' | coach id
    messages = db.Column(EncryptedText, default='[]')    # JSON list of message dicts, encrypted at rest
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint('user_id', 'tool_id', name='uq_thread_user_tool'),)

    def messages_list(self):
        try:
            raw = json.loads(self.messages or '[]')
            return raw if isinstance(raw, list) else []
        except Exception:
            return []


MAX_THREAD_MESSAGES = 200  # per tool; oldest turns are trimmed


def append_chat_thread(user_id, tool_id, new_messages):
    """Append messages to the user's thread for a tool, creating it if needed."""
    thread = ChatThread.query.filter_by(user_id=user_id, tool_id=tool_id).first()
    if thread is None:
        thread = ChatThread(user_id=user_id, tool_id=tool_id, messages='[]')
        db.session.add(thread)
    msgs = thread.messages_list()
    # Stamp each message with when it was said. Excerpts of this thread are
    # shown to the other coaches, and without a time they read a weeks-old
    # "I've got the flu" as if it were today.
    now_iso = datetime.utcnow().isoformat(timespec='seconds')
    msgs.extend({**m, 'ts': m.get('ts') or now_iso} for m in new_messages)
    thread.messages = json.dumps(msgs[-MAX_THREAD_MESSAGES:])
    db.session.commit()


class TimeboxDismissed(db.Model):
    """Task ids dismissed from a day's timebox pool — synced server-side so a
    task dismissed on desktop stays dismissed on mobile."""
    __tablename__ = 'timebox_dismissed'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    date = db.Column(db.String(10), nullable=False)   # YYYY-MM-DD
    task_ids = db.Column(db.Text, default='[]')       # JSON list of ints
    __table_args__ = (db.UniqueConstraint('user_id', 'date', name='uq_dismissed_user_date'),)


class UsageCount(db.Model):
    """How often each person used a feature, per day: messages to each coach
    and the assistant, voice-mode turns, and days active. Counts only, never
    what was said. Feeds the admin panel."""
    __tablename__ = 'usage_count'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    day = db.Column(db.String(10), nullable=False)        # YYYY-MM-DD (UTC)
    feature = db.Column(db.String(40), nullable=False)    # coach:cbt, assistant, voice_mode, active
    count = db.Column(db.Integer, default=0, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'day', 'feature', name='uq_usage_count'),)


class TesterInvite(db.Model):
    """An email added to the tester list. Their free Premium pass starts the
    first time that person signs up or signs in, not when they're added."""
    __tablename__ = 'tester_invite'
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    days = db.Column(db.Integer, default=10, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    claimed_at = db.Column(db.DateTime, nullable=True)


class VoiceUsage(db.Model):
    """Characters of natural (ElevenLabs) voice used per user per month, so
    each Premium user stays inside their allowance."""
    __tablename__ = 'voice_usage'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    month = db.Column(db.String(7), nullable=False)       # YYYY-MM (UTC)
    characters = db.Column(db.Integer, default=0, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'month', name='uq_voice_usage_user_month'),)


class VoiceMinutes(db.Model):
    """Seconds of voice audio each person heard, per kind ("studio" =
    ElevenLabs, weekly; "standard" = cheaper provider, daily), with the
    characters behind it — the pair gives real cost per minute."""
    __tablename__ = 'voice_minutes'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    kind = db.Column(db.String(10), nullable=False)
    period = db.Column(db.String(10), nullable=False)      # 2026-W50 or 2026-12-08
    seconds = db.Column(db.Float, default=0, nullable=False)
    characters = db.Column(db.Integer, default=0, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'kind', 'period', name='uq_voice_minutes'),)


class VoiceTopup(db.Model):
    """Bought studio-voice time that hasn't been used yet. Never expires."""
    __tablename__ = 'voice_topup'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    seconds = db.Column(db.Float, default=0, nullable=False)


class VoiceTopupPurchase(db.Model):
    """One row per paid top-up, keyed by the Stripe checkout id, so a resent
    webhook can't credit the same payment twice."""
    __tablename__ = 'voice_topup_purchase'
    id = db.Column(db.Integer, primary_key=True)
    ref = db.Column(db.String(120), nullable=False, unique=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    minutes = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class VoicePlan(db.Model):
    """Natural-voice extras that aren't the main plan: the one-off free trial
    and the monthly voice add-on (its own Stripe subscription)."""
    __tablename__ = 'voice_plan'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    trial_started_at = db.Column(db.DateTime, nullable=True)
    addon_tier = db.Column(db.String(20), nullable=True)
    addon_subscription_id = db.Column(db.String(100), nullable=True, index=True)


class YearPlan(db.Model):
    """The person's latest "Plan your year" result, so they can reopen it."""
    __tablename__ = 'year_plan'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    year = db.Column(db.Integer, nullable=False)
    data = db.Column(EncryptedText, nullable=False, default='{}')   # encrypted at rest
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class PendingPlan(db.Model):
    """A plan made at /plan without an account and emailed to its owner. The
    email's "Set it up in happen" link carries the token; claiming it after
    sign-up builds the plan in their account. Kept 60 days."""
    __tablename__ = 'pending_plan'
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), nullable=False, unique=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    name = db.Column(EncryptedText, default='')
    data = db.Column(EncryptedText, nullable=False, default='{}')   # encrypted at rest
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    claimed_by = db.Column(db.Integer, nullable=True)


class SiteStat(db.Model):
    """Website counts per day: visits per page, where visitors came from,
    device type and what they clicked. Counts only; no cookies, nothing
    that identifies a person."""
    __tablename__ = 'site_stat'
    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.String(10), nullable=False, index=True)
    page = db.Column(db.String(20), nullable=False)
    event = db.Column(db.String(20), nullable=False)      # visit, source, device, click, signup_click
    key = db.Column(db.String(80), nullable=False, default='')
    count = db.Column(db.Integer, nullable=False, default=0)
    __table_args__ = (db.UniqueConstraint('day', 'page', 'event', 'key', name='uq_site_stat'),)


class PlanRun(db.Model):
    """One person's go at /plan: the name they gave and how far they got, so
    the admin panel can show who used it. Never what they wrote. Deleted after
    60 days. run_id is a random id the page makes when they press Start."""
    __tablename__ = 'plan_run'
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    name = db.Column(EncryptedText, nullable=True)   # encrypted at rest
    user_id = db.Column(db.Integer, nullable=True, index=True)
    furthest = db.Column(db.String(30), nullable=True)
    furthest_rank = db.Column(db.Integer, default=0, nullable=False)
    finished = db.Column(db.Boolean, default=False, nullable=False)
    emailed = db.Column(db.Boolean, default=False, nullable=False)
    signed_up = db.Column(db.Boolean, default=False, nullable=False)
    started_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class PlanStat(db.Model):
    """Counts for the /plan activity: how many people reached each step, per
    day. Counts only, never what anyone wrote; no cookies. user_id is 0 for
    someone not signed in (e.g. the sign-up screen)."""
    __tablename__ = 'plan_stat'
    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.String(10), nullable=False)
    event = db.Column(db.String(40), nullable=False)
    user_id = db.Column(db.Integer, nullable=False, default=0, index=True)
    count = db.Column(db.Integer, nullable=False, default=0)
    __table_args__ = (db.UniqueConstraint('day', 'event', 'user_id', name='uq_plan_stat'),)


class RoutineReminder(db.Model):
    """Optional morning / evening reminder emails, at the user's chosen local
    times. last_morning / last_evening hold the local date of the last send,
    so each one goes out at most once a day even with several workers."""
    __tablename__ = 'routine_reminder'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    morning_on = db.Column(db.Boolean, default=False, nullable=False)
    morning_time = db.Column(db.String(5), default='08:00')
    evening_on = db.Column(db.Boolean, default=False, nullable=False)
    evening_time = db.Column(db.String(5), default='20:30')
    tz = db.Column(db.String(64), nullable=True)
    last_morning = db.Column(db.String(10), nullable=True)
    last_evening = db.Column(db.String(10), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'morning_on': bool(self.morning_on),
            'morning_time': self.morning_time or '08:00',
            'evening_on': bool(self.evening_on),
            'evening_time': self.evening_time or '20:30',
            'timezone': self.tz,
        }


class TimeBlock(db.Model):
    """Named time that isn't a task — a school run, a standup, a gym slot.

    Blocks show on the timebox grid and auto-schedule routes around them, but
    they never appear in the task list and never count toward task limits.

    Recurrence is stored as a rule rather than materialised rows: occurrences
    are expanded for whichever days are on screen, so "every weekday" doesn't
    grow the table forever and editing the series stays a single-row edit.
    Skipping one occurrence appends its date to `exceptions`.
    """
    __tablename__ = 'time_block'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    label = db.Column(db.String(120), default='')
    start = db.Column(db.String(5), nullable=False)     # HH:MM
    end = db.Column(db.String(5), nullable=False)       # HH:MM
    date = db.Column(db.String(10), nullable=True)      # one-off; null when recurring
    recurrence = db.Column(db.String(10), default='none')  # none|daily|weekdays|weekly
    recur_days = db.Column(db.Text, default='[]')      # weekly: [0=Mon .. 6=Sun]
    recur_from = db.Column(db.String(10), nullable=True)   # first day of the series
    recur_until = db.Column(db.String(10), nullable=True)  # optional last day
    exceptions = db.Column(db.Text, default='[]')      # YYYY-MM-DD skipped occurrences
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def _json_list(self, raw):
        try:
            v = json.loads(raw or '[]')
            return v if isinstance(v, list) else []
        except Exception:
            return []

    def to_dict(self):
        return {
            'id': self.id,
            'label': self.label or '',
            'start': self.start,
            'end': self.end,
            'date': self.date,
            'recurrence': self.recurrence or 'none',
            'recur_days': self._json_list(self.recur_days),
            'recur_from': self.recur_from,
            'recur_until': self.recur_until,
            'exceptions': self._json_list(self.exceptions),
        }


class CoachMemory(db.Model):
    """A short durable note the AI hub keeps about a user, shared across the
    task assistant and every coach so conversations pick up where they left
    off. Users can view and delete notes via /api/coach/memory."""
    __tablename__ = 'coach_memory'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    coach_id = db.Column(db.String(20), default='')   # which tool saved it ('' = assistant)
    content = db.Column(EncryptedText, nullable=False)   # encrypted at rest; memory_notes caps it at 500 chars
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # Set when a note is rewritten. Without it a corrected note ("user has
    # recovered from the flu") kept the date of the stale one it replaced, so
    # the model couldn't tell the correction was the newest thing it knew.
    updated_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        return {
            'id': self.id,
            'coach_id': self.coach_id or '',
            'content': self.content,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


try:
    import goals as goals_mod
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import goals as goals_mod

try:
    import calendar_sync
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import calendar_sync


class Goal(db.Model):
    """A goal in the goal-setting framework: Goal → milestones → tasks.
    A small number of meaningful outcomes per hat (max
    goals_mod.MAX_ACTIVE_GOALS_PER_HAT active each), each broken into
    milestones; progress = share of milestones done. Managed via /api/goals
    and by the AI guide coach's goal tools."""
    __tablename__ = 'goal'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    hat_id = db.Column(db.Integer, db.ForeignKey('hat.id'), nullable=True)
    title = db.Column(EncryptedText, nullable=False)   # encrypted at rest
    why = db.Column(EncryptedText, default='')
    target_date = db.Column(db.String(10), nullable=True)      # YYYY-MM-DD
    status = db.Column(db.String(10), default='active')        # active|achieved|archived
    checkin_every_days = db.Column(db.Integer, default=goals_mod.DEFAULT_CHECKIN_DAYS)
    last_checkin_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_checkin_note = db.Column(EncryptedText, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    achieved_at = db.Column(db.DateTime, nullable=True)
    milestones = db.relationship(
        'GoalMilestone', backref='goal', cascade='all, delete-orphan',
        order_by='GoalMilestone.position, GoalMilestone.id')

    def to_dict(self):
        return goals_mod.goal_to_dict(self)


class GoalMilestone(db.Model):
    """A step on the way to a goal. Tasks link here via Task.milestone_id;
    completing the last open linked task marks the milestone done."""
    __tablename__ = 'goal_milestone'
    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(db.Integer, db.ForeignKey('goal.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(EncryptedText, nullable=False)   # encrypted at rest
    position = db.Column(db.Integer, default=0)
    done = db.Column(db.Boolean, default=False)
    done_at = db.Column(db.DateTime, nullable=True)
    due = db.Column(db.String(10), nullable=True)           # YYYY-MM-DD, optional

    def to_dict(self):
        return goals_mod.milestone_to_dict(self)


# --- Helpers ---
# The shortcuts typed after a task: @category !priority ~repeat ^due date.
_TASK_MARKERS = (
    ('cat', re.compile(r'\s+@([^@!~^]+)$')),
    ('prio', re.compile(r'\s*!\s*(urgent|today|tomorrow|later)$', re.IGNORECASE)),
    ('recur', re.compile(r'\s*~\s*(daily|weekly|monthly)$', re.IGNORECASE)),
    ('due', re.compile(r'\s*\^\s*([^@!~^]+)$')),
)


def parse_task_input(input_str, now=None):
    """Split "Buy milk @home !urgent ^friday" into (description, category,
    priority, repeat, due). The shortcuts can come in any order: they are read
    off the end one at a time until what's left is the task itself."""
    rest, found, again = (input_str or '').strip(), {}, True
    while again:
        again = False
        for kind, pattern in _TASK_MARKERS:
            m = None if kind in found else pattern.search(rest)
            if not m or not rest[:m.start()].strip():
                continue
            value = m.group(1).strip()
            if kind == 'due':
                value = scheduling.parse_due(value, now)
                if not value:
                    continue        # not a date: leave the words where they were typed
            found[kind] = value
            rest, again = rest[:m.start()].strip(), True
    return (rest, found.get('cat', '')[:100], found.get('prio', '').lower(),
            found.get('recur', '').lower(), found.get('due'))


def check_task_limit(user, adding=1):
    limit = TIERS[user.tier]['max_tasks']
    if limit is None:
        return None
    count = Task.query.filter_by(user_id=user.id).count()
    if count + adding <= limit:
        return None
    if count >= limit:
        error = f'Task limit reached. The Free tier allows {limit} tasks. Upgrade to Pro for unlimited tasks.'
    else:
        error = (f'That would add {adding} tasks, and you have room for {limit - count} more. '
                 f'The Free tier allows {limit} tasks. Upgrade to Pro for unlimited tasks.')
    return {'error': error, 'upgrade_required': True, 'current_tier': user.tier}


# === Reading what the app sends ===

def _user_now():
    """The person's own date and time. The app sends its time zone with every
    request; the server's clock is UTC, which for someone in Sydney is still
    yesterday until late morning."""
    return scheduling.local_now(_user_tz())[0]


def _user_tz():
    return request.headers.get('X-Timezone') if has_request_context() else None


def _body():
    """The request's JSON object ({} when there isn't one)."""
    data = request.get_json(silent=True) if request.is_json else None
    return data if isinstance(data, dict) else {}


def _text(value, limit=None):
    """A trimmed string; anything that isn't text or a number becomes ''."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ''
    value = str(value).strip()
    return value[:limit] if limit else value


def _id(value):
    """A row id from a request, or None."""
    if isinstance(value, bool):
        return None
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if 0 < value < 2 ** 31 else None


def _day(value):
    """YYYY-MM-DD for a real date, else None."""
    try:
        return datetime.strptime(_text(value)[:10], '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        return None


def _minutes(value):
    """A task's length in minutes, or None if it isn't a usable number."""
    try:
        value = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return value if 0 < value <= 24 * 60 else None


# === Email helpers ===

DEFAULT_FROM_EMAIL = 'happen <noreply@madehappen.com>'
_EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+(\.[\w-]+)+')
# The most recent send failure, for /api/health. Email addresses are removed,
# since that route is public.
_last_email_error = {'message': None, 'at': None}
_last_calendar_error = {'provider': None, 'message': None, 'at': None}


def _email_from() -> str:
    return (os.getenv('RESEND_FROM_EMAIL') or DEFAULT_FROM_EMAIL).strip()


def _email_hint(message: str) -> str:
    """A plain-English next step for the Resend errors people actually hit."""
    m = (message or '').lower()
    if 'domain' in m and ('verif' in m or 'not found' in m):
        return ('The sending domain is not verified in Resend. Verify it at '
                'resend.com/domains, or set RESEND_FROM_EMAIL to an address on a '
                'domain that is verified.')
    if 'testing emails' in m or 'own email address' in m:
        return ('Resend is in test mode: it only sends to the account owner until '
                'a domain is verified at resend.com/domains.')
    if 'api key' in m or 'api_key' in m or 'unauthor' in m or 'forbidden' in m:
        return 'RESEND_API_KEY is wrong, revoked, or lacks sending permission.'
    if 'from' in m and ('invalid' in m or 'format' in m):
        return 'RESEND_FROM_EMAIL must look like: happen <noreply@yourdomain.com>'
    return ''


def _send_email_result(to: str, subject: str, html: str, text: str = None, headers: dict = None,
                       from_addr: str = None):
    """Send via Resend. Returns (ok, reason) where reason is None on success,
    'not_configured' without a key, or the provider's error message."""
    key = os.getenv('RESEND_API_KEY', '').strip()
    if not key:
        app.logger.warning('[email] RESEND_API_KEY not set — skipping send to %s', to)
        return False, 'not_configured'
    resend.api_key = key
    from_addr = from_addr or _email_from()
    try:
        params = {'from': from_addr, 'to': [to], 'subject': subject, 'html': html}
        if text:
            params['text'] = text
        if headers:
            params['headers'] = headers
        resend.Emails.send(params)
        return True, None
    except Exception as exc:
        message = str(getattr(exc, 'message', '') or exc) or exc.__class__.__name__
        hint = _email_hint(message)
        app.logger.error('[email] Resend refused the send (from %s): %s%s',
                         from_addr, message, f' — {hint}' if hint else '')
        _last_email_error['message'] = _EMAIL_RE.sub('[email]', message)[:300]
        _last_email_error['at'] = datetime.utcnow().isoformat(timespec='seconds') + 'Z'
        return False, message


def _send_email(to: str, subject: str, html: str) -> bool:
    """Send an email via Resend. True on success."""
    return _send_email_result(to, subject, html)[0]


def _email_diagnostics() -> dict:
    """What /api/health reports about email — no secrets, no addresses of
    users (the sender address is public anyway: it's on every email)."""
    from_addr = _email_from()
    m = re.search(r'@([\w.-]+)', from_addr)
    frontend = os.getenv('FRONTEND_URL', '')
    return {
        'api_key_set': bool(os.getenv('RESEND_API_KEY', '').strip()),
        'from': from_addr,
        'from_domain': m.group(1).rstrip('>').lower() if m else None,
        'from_is_default': not os.getenv('RESEND_FROM_EMAIL'),
        'frontend_url_set': bool(frontend),
        'links_go_to': _frontend_url(),
        'links_point_to_localhost': 'localhost' in _frontend_url(),
        'last_error': _last_email_error['message'],
        'last_error_hint': _email_hint(_last_email_error['message'] or '') or None,
        'last_error_at': _last_email_error['at'],
    }


def _request_base_url() -> str:
    """This server's own public address, as the browser reached it. Railway
    terminates HTTPS in front of us, so trust its X-Forwarded-Proto/Host."""
    try:
        proto = (request.headers.get('X-Forwarded-Proto') or request.scheme or 'http').split(',')[0].strip()
        host = (request.headers.get('X-Forwarded-Host') or request.host or '').split(',')[0].strip()
        return f'{proto}://{host}'.rstrip('/') if host else ''
    except RuntimeError:          # outside a request
        return ''


def _frontend_url() -> str:
    """Where links in emails and redirects should send people. FRONTEND_URL
    if set; otherwise this server's own address (it serves the app at /app),
    which beats the old default of localhost."""
    return (os.getenv('FRONTEND_URL') or _request_base_url() or 'http://localhost:3000').rstrip('/')


def _backend_url() -> str:
    """Public address of this API, for OAuth redirect URIs. BACKEND_URL if set,
    else the address this request came in on. Deliberately not FRONTEND_URL:
    if the site's domain points at a static host, /api/... there never reaches
    this server, and Google/Microsoft would send people to a dead end."""
    return (os.getenv('BACKEND_URL') or _request_base_url() or 'http://localhost:5001').rstrip('/')


def _note_calendar_error(provider, message):
    _last_calendar_error.update(
        provider=provider,
        message=_EMAIL_RE.sub('[email]', str(message or ''))[:300],
        at=datetime.utcnow().isoformat(timespec='seconds') + 'Z')


def _calendar_diagnostics() -> dict:
    """For /api/health: which calendar settings are present (never values),
    and the exact redirect URIs to register with Google and Microsoft."""
    out = {}
    for provider in ('google', 'microsoft'):
        prefix = provider.upper()
        out[provider] = {
            'client_id_set': bool((os.getenv(f'{prefix}_CLIENT_ID') or '').strip()),
            'client_secret_set': bool((os.getenv(f'{prefix}_CLIENT_SECRET') or '').strip()),
            'redirect_uri_to_register': _calendar_redirect_uri(provider),
        }
    out['backend_url_set'] = bool(os.getenv('BACKEND_URL'))
    out['last_error'] = _last_calendar_error['message']
    out['last_error_provider'] = _last_calendar_error['provider']
    out['last_error_at'] = _last_calendar_error['at']
    return out


def _calendar_redirect_uri(provider: str) -> str:
    return f"{_backend_url()}/api/calendar/callback/{provider}"


def _make_signed_token(value: str, salt: str) -> str:
    s = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY'])
    return s.dumps(value, salt=salt)


def _load_signed_token(token: str, salt: str, max_age: int) -> str:
    """Returns the decoded value, or raises SignatureExpired / BadSignature."""
    s = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY'])
    return s.loads(token, salt=salt, max_age=max_age)


# === Calendar helpers ===

def _task_event_times(task, timezone='UTC'):
    """Return (start_dt_str, end_dt_str) as ISO-8601 for a scheduled task."""
    start_min = int(task.scheduled_time.split(':')[0]) * 60 + int(task.scheduled_time.split(':')[1])
    end_min = start_min + (task.duration or 30)
    end_h, end_m = divmod(end_min % (24 * 60), 60)
    # If task bleeds past midnight, clamp to 23:59
    if end_min >= 24 * 60:
        end_h, end_m = 23, 59
    date = task.scheduled_date
    start_dt = f"{date}T{task.scheduled_time}:00"
    end_dt   = f"{date}T{end_h:02d}:{end_m:02d}:00"
    return start_dt, end_dt


# ── Google Calendar ───────────────────────────────────────────────────────────

def _google_credentials(conn):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request as GRequest
    creds = Credentials(
        token=conn.access_token,
        refresh_token=conn.refresh_token,
        token_uri='https://oauth2.googleapis.com/token',
        client_id=os.getenv('GOOGLE_CLIENT_ID'),
        client_secret=os.getenv('GOOGLE_CLIENT_SECRET'),
    )
    if creds.expired and creds.refresh_token:
        creds.refresh(GRequest())
        conn.access_token = creds.token
        if creds.expiry:
            conn.expires_at = creds.expiry
        db.session.commit()
    return creds


def _google_push(task, conn, timezone='UTC'):
    from googleapiclient.discovery import build
    svc = build('calendar', 'v3', credentials=_google_credentials(conn), cache_discovery=False)
    start_dt, end_dt = _task_event_times(task, timezone)
    body = {
        'summary': calendar_prefs.event_title(conn.prefs_dict(), task),
        'start':   {'dateTime': start_dt, 'timeZone': timezone},
        'end':     {'dateTime': end_dt,   'timeZone': timezone},
        'status':  'confirmed',
        'transparency': 'opaque',   # shows as "Busy"
    }
    cal = conn.calendar_id or 'primary'
    if task.gcal_event_id:
        try:
            svc.events().update(calendarId=cal, eventId=task.gcal_event_id, body=body).execute()
            return task.gcal_event_id
        except Exception:
            task.gcal_event_id = None  # stale id — fall through to create
    event = svc.events().insert(calendarId=cal, body=body).execute()
    return event['id']


def _google_patch(conn, event_id, body, notify):
    """Change fields of an existing event. notify: email the guests."""
    from googleapiclient.discovery import build
    svc = build('calendar', 'v3', credentials=_google_credentials(conn), cache_discovery=False)
    svc.events().patch(calendarId=conn.calendar_id or 'primary', eventId=event_id, body=body,
                       sendUpdates='all' if notify else 'none').execute()


def _google_delete_id(conn, event_id):
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    try:
        svc = build('calendar', 'v3', credentials=_google_credentials(conn), cache_discovery=False)
        svc.events().delete(calendarId=conn.calendar_id or 'primary', eventId=event_id).execute()
    except HttpError as exc:
        if getattr(getattr(exc, 'resp', None), 'status', None) not in (404, 410):
            raise                   # a real failure: try again next sync
        # already deleted


def _google_delete(task, conn):
    from googleapiclient.errors import HttpError
    if not task.gcal_event_id:
        return
    try:
        _google_delete_id(conn, task.gcal_event_id)
    except HttpError:
        pass
    task.gcal_event_id = None


# ── Microsoft / Outlook ───────────────────────────────────────────────────────

def _ms_access_token(conn):
    import msal, requests as req
    if conn.expires_at and datetime.utcnow() < conn.expires_at - timedelta(seconds=60):
        return conn.access_token
    authority = 'https://login.microsoftonline.com/common'
    app_ms = msal.ConfidentialClientApplication(
        os.getenv('MICROSOFT_CLIENT_ID'),
        authority=authority,
        client_credential=os.getenv('MICROSOFT_CLIENT_SECRET'),
    )
    result = app_ms.acquire_token_by_refresh_token(
        conn.refresh_token,
        scopes=['https://graph.microsoft.com/Calendars.ReadWrite'],
    )
    if 'access_token' not in result:
        raise RuntimeError(f"MS token refresh failed: {result.get('error_description')}")
    conn.access_token = result['access_token']
    conn.expires_at = datetime.utcnow() + timedelta(seconds=result.get('expires_in', 3600))
    db.session.commit()
    return conn.access_token


def _ms_push(task, conn, timezone='UTC'):
    import requests as req
    token = _ms_access_token(conn)
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    start_dt, end_dt = _task_event_times(task, timezone)
    body = {
        'subject': calendar_prefs.event_title(conn.prefs_dict(), task),
        'start':   {'dateTime': start_dt, 'timeZone': timezone},
        'end':     {'dateTime': end_dt,   'timeZone': timezone},
        'showAs':  'busy',
        'isAllDay': False,
    }
    base = 'https://graph.microsoft.com/v1.0'
    if task.ms_event_id:
        r = req.patch(f'{base}/me/events/{task.ms_event_id}', headers=headers, json=body, timeout=10)
        if r.ok:
            return task.ms_event_id
        task.ms_event_id = None  # stale id — fall through
    r = req.post(f'{base}/me/events', headers=headers, json=body, timeout=10)
    r.raise_for_status()
    return r.json()['id']


def _ms_delete_id(conn, event_id):
    import requests as req
    headers = {'Authorization': f'Bearer {_ms_access_token(conn)}'}
    r = req.delete(f'https://graph.microsoft.com/v1.0/me/events/{event_id}', headers=headers, timeout=10)
    if not r.ok and r.status_code not in (404, 410):
        r.raise_for_status()


def _ms_delete(task, conn):
    if not task.ms_event_id:
        return
    try:
        _ms_delete_id(conn, task.ms_event_id)
    except Exception:
        pass
    task.ms_event_id = None


# ── Reading calendars back (two-way sync) ─────────────────────────────────────

class _EventGone(Exception):
    """The provider says this event no longer exists."""


def _google_list(conn, start_utc, end_utc):
    """Raw Google events overlapping [start_utc, end_utc), recurring ones
    expanded into single occurrences."""
    from googleapiclient.discovery import build
    svc = build('calendar', 'v3', credentials=_google_credentials(conn), cache_discovery=False)
    items, token = [], None
    for _ in range(5):                       # 5 pages × 250 is plenty for a month
        resp = svc.events().list(
            calendarId=conn.calendar_id or 'primary',
            timeMin=start_utc.isoformat(), timeMax=end_utc.isoformat(),
            singleEvents=True, orderBy='startTime', maxResults=250,
            pageToken=token,
        ).execute()
        items.extend(resp.get('items', []))
        token = resp.get('nextPageToken')
        if not token:
            break
    return items


def _google_get(conn, event_id):
    """One Google event; raises _EventGone if deleted."""
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    svc = build('calendar', 'v3', credentials=_google_credentials(conn), cache_discovery=False)
    try:
        ev = svc.events().get(calendarId=conn.calendar_id or 'primary', eventId=event_id).execute()
    except HttpError as exc:
        if getattr(getattr(exc, 'resp', None), 'status', None) in (404, 410):
            raise _EventGone() from exc
        raise
    if ev.get('status') == 'cancelled':
        raise _EventGone()
    return ev


_MS_SELECT = 'id,subject,start,end,showAs,isAllDay,isCancelled,responseStatus'


def _ms_list(conn, start_utc, end_utc):
    """Raw Outlook events overlapping the window (calendarView expands
    recurring series). Times come back in UTC."""
    import requests as req
    headers = {'Authorization': f'Bearer {_ms_access_token(conn)}',
               'Prefer': 'outlook.timezone="UTC"'}
    fmt = '%Y-%m-%dT%H:%M:%SZ'
    url = 'https://graph.microsoft.com/v1.0/me/calendarView'
    params = {'startDateTime': start_utc.strftime(fmt), 'endDateTime': end_utc.strftime(fmt),
              '$select': _MS_SELECT, '$top': '200'}
    items = []
    for _ in range(5):
        r = req.get(url, headers=headers, params=params, timeout=15)
        r.raise_for_status()
        data = r.json()
        items.extend(data.get('value', []))
        url, params = data.get('@odata.nextLink'), None
        if not url:
            break
    return items


def _ms_get(conn, event_id):
    """One Outlook event; raises _EventGone if deleted."""
    import requests as req
    headers = {'Authorization': f'Bearer {_ms_access_token(conn)}',
               'Prefer': 'outlook.timezone="UTC"'}
    r = req.get(f'https://graph.microsoft.com/v1.0/me/events/{event_id}',
                headers=headers, params={'$select': _MS_SELECT}, timeout=10)
    if r.status_code in (404, 410):
        raise _EventGone()
    r.raise_for_status()
    ev = r.json()
    if ev.get('isCancelled'):
        raise _EventGone()
    return ev


_CAL = {
    # provider: (task event-id field, task synced-slot field, list, get, busy, slot)
    'google':    ('gcal_event_id', 'gcal_synced_slot', _google_list, _google_get,
                  calendar_sync.google_busy, calendar_sync.google_event_slot),
    'microsoft': ('ms_event_id', 'ms_synced_slot', _ms_list, _ms_get,
                  calendar_sync.ms_busy, calendar_sync.ms_event_slot),
}


def _task_slot(task):
    """The slot a push would give this task, as the calendar will report it."""
    if not (task.scheduled_date and task.scheduled_time):
        return None
    start_dt, end_dt = _task_event_times(task)
    return calendar_sync.slot_from_naive_times(start_dt, end_dt)


def _apply_calendar_change(task, provider, event_slot, connections):
    """Bring one linked task in line with its calendar event.

    event_slot is the event's current slot, or None if the user deleted it.
    Returns True if the task itself changed. The rule: the calendar only wins
    when *it* moved since the last sync; otherwise the task may hold an app
    edit that simply hasn't been pushed yet, and that must survive.
    """
    id_field, slot_field = _CAL[provider][0], _CAL[provider][1]
    synced = getattr(task, slot_field)

    if event_slot is None:                       # deleted in the calendar
        setattr(task, id_field, None)
        setattr(task, slot_field, None)
        if synced and _task_slot(task) == synced:
            # The task hadn't moved in the app: the deletion is the user's
            # decision, so take it off the timebox (the task itself stays).
            task.scheduled_date = None
            task.scheduled_time = None
            for conn in connections:             # and from the other calendar
                if conn.provider == provider:
                    continue
                try:
                    (_google_delete if conn.provider == 'google' else _ms_delete)(task, conn)
                except Exception as exc:
                    app.logger.warning('Calendar mirror delete failed (%s): %s', conn.provider, exc)
                setattr(task, _CAL[conn.provider][1], None)
            return True
        return False

    if synced is None:
        # Linked before two-way sync existed: no record of who moved last.
        # Take the event's position as the baseline and change nothing.
        setattr(task, slot_field, event_slot)
        return False
    if event_slot == synced:
        return False                             # the calendar didn't move
    date_part, rest = event_slot.split(' ')
    hhmm, minutes = rest.split('/')
    task.scheduled_date = date_part
    task.scheduled_time = hhmm
    task.duration = int(minutes)
    setattr(task, slot_field, event_slot)
    # Keep the other calendar in step, if the task is on that one too.
    for conn in connections:
        other_id, other_slot = _CAL.get(conn.provider, (None, None))[:2]
        if conn.provider == provider or not other_id or not getattr(task, other_id):
            continue
        if not calendar_prefs.sends(conn.prefs_dict(), task):
            continue
        try:
            push = _google_push if conn.provider == 'google' else _ms_push
            setattr(task, other_id, push(task, conn, getattr(conn, '_tz_name', None) or 'UTC'))
            setattr(task, other_slot, _task_slot(task))
        except Exception as exc:
            app.logger.warning('Calendar mirror move failed (%s): %s', conn.provider, exc)
    return True


def _pull_calendars(user_id, start_str, end_str, tz_name):
    """Read every connected calendar for the window: refresh the busy cache,
    apply moves/deletions of the app's own events to their tasks.
    Returns (busy_rows_as_dicts, changed_tasks, errors)."""
    tz = calendar_sync.tz_of(tz_name)
    start_d, end_d, start_utc, end_utc = calendar_sync.parse_range(start_str, end_str, tz)
    connections = CalendarConnection.query.filter_by(user_id=user_id).all()
    for conn in connections:
        conn._tz_name = tz_name            # for mirror pushes; not a column
    tasks = Task.query.filter_by(user_id=user_id).all()
    changed, errors = {}, []
    range_dates = {(start_d + timedelta(days=i)).isoformat()
                   for i in range((end_d - start_d).days + 1)}

    for conn in connections:
        provider = conn.provider
        if provider not in _CAL:
            continue
        id_field, slot_field, list_fn, get_fn, busy_fn, slot_fn = _CAL[provider]
        prefs = conn.prefs_dict()
        if not prefs['read_meetings']:
            # Not reading meetings from this calendar: keep none of them.
            CalendarBusy.query.filter_by(user_id=user_id, provider=provider).delete(
                synchronize_session=False)
            if not prefs['follow_changes']:
                continue                   # nothing to read here at all
        try:
            raw = list_fn(conn, start_utc, end_utc)
        except Exception as exc:
            app.logger.warning('Calendar read failed (%s): %s', provider, exc)
            _note_calendar_error(provider, str(exc))
            errors.append({'provider': provider, 'error': str(exc)[:300]})
            continue                       # keep this provider's old cache

        linked = {getattr(t, id_field): t for t in tasks if getattr(t, id_field)}
        seen = set()
        CalendarBusy.query.filter(CalendarBusy.user_id == user_id,
                                  CalendarBusy.provider == provider,
                                  CalendarBusy.date.in_(range_dates)).delete(synchronize_session=False)
        for ev in raw:
            ev_id = ev.get('id')
            task = linked.get(ev_id)
            if task is not None:           # one of ours: a task, not a meeting
                seen.add(ev_id)
                if (prefs['follow_changes']
                        and _apply_calendar_change(task, provider, slot_fn(ev, tz), connections)):
                    changed[task.id] = task
                continue
            if not prefs['read_meetings']:
                continue
            busy = busy_fn(ev, tz)
            if busy is None:
                continue
            segments = calendar_sync.day_segments(busy)
            editable = bool(busy.get('can_modify')) and len(segments) == 1
            for seg in segments:
                if seg['date'] in range_dates:
                    db.session.add(CalendarBusy(
                        user_id=user_id, provider=provider, event_id=str(ev_id)[:300],
                        date=seg['date'], start=seg['start'], end=seg['end'],
                        title=(busy['title'] or '')[:300], editable=editable,
                        has_guests=bool(busy.get('has_guests')),
                        recurring=bool(busy.get('recurring'))))

        # Linked events that should be in this window but weren't listed:
        # moved out of it, or deleted. Ask about each one.
        lookups = 0
        for ev_id, task in (linked.items() if prefs['follow_changes'] else ()):
            if ev_id in seen:
                continue
            synced = getattr(task, slot_field)
            expected_date = synced.split(' ')[0] if synced else task.scheduled_date
            if expected_date not in range_dates:
                continue
            if lookups >= calendar_sync.MAX_SINGLE_LOOKUPS:
                break
            lookups += 1
            try:
                ev_slot = slot_fn(get_fn(conn, ev_id), tz)
            except _EventGone:
                ev_slot = None
            except Exception as exc:       # unknown: never unschedule on a hiccup
                errors.append({'provider': provider, 'task_id': task.id, 'error': str(exc)[:300]})
                continue
            if _apply_calendar_change(task, provider, ev_slot, connections):
                changed[task.id] = task

    db.session.commit()
    busy = (CalendarBusy.query.filter(CalendarBusy.user_id == user_id,
                                      CalendarBusy.date.in_(range_dates))
            .order_by(CalendarBusy.date, CalendarBusy.start).all())
    return [b.to_dict() for b in busy], list(changed.values()), errors


# === Auth Endpoints ===

@app.route('/api/auth/register', methods=['POST'])
@limiter.limit('5 per minute; 20 per hour')
def register():
    data = _body()
    email, name = _text(data.get('email')).lower(), _text(data.get('name'), 100)
    password = data.get('password')
    if not email or not name or not isinstance(password, str) or not password:
        return jsonify({'error': 'Email, name, and password are required'}), 400
    # Loose on purpose: o'brien@example.com is a real address.
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s.]+', email) or len(email) > 120:
        return jsonify({'error': 'Please enter a valid email address'}), 400
    if len(password) < 8:
        return jsonify({'error': 'Password must be at least 8 characters'}), 400

    if User.query.filter_by(email=email).first():
        return jsonify({'error': 'An account with this email already exists'}), 409

    user = User(
        email=email,
        name=name,
        password_hash=generate_password_hash(password),
        signup_source=normalize_source(data.get('source')) if data.get('source') else None,
    )
    db.session.add(user)
    try:
        db.session.flush()  # get user.id before commit
    except IntegrityError:  # the button was pressed twice: the other one won
        db.session.rollback()
        return jsonify({'error': 'An account with this email already exists'}), 409

    # Create default "Main Hat" for new users
    main_hat = Hat(user_id=user.id, name='Main Hat', emoji='🎩', color='#667eea', position=0)
    db.session.add(main_hat)
    db.session.commit()
    _claim_tester_pass(user)

    # Send email verification
    frontend_url = _frontend_url()
    verify_token = _make_signed_token(email, 'email-verify')
    verify_url = f"{frontend_url}/app#verify-email?token={verify_token}"
    html = verify_html(user.name, verify_url, frontend_url)
    _ok, reason = _send_email_result(email, VERIFY_SUBJECT, html)
    if reason == 'not_configured':
        # Dev fallback: print the link so it can be tested without Resend
        print(f'[register] verify URL (set RESEND_API_KEY to email instead): {verify_url}', flush=True)

    access_token = create_access_token(identity=str(user.id))
    return jsonify({'token': access_token, 'access_token': access_token, 'user': user.to_dict()}), 201


@app.route('/api/auth/login', methods=['POST'])
@limiter.limit('10 per minute; 50 per hour')
def login():
    data = _body()
    email, password = _text(data.get('email')).lower(), data.get('password')
    if not email or not password or not isinstance(password, str):
        return jsonify({'error': 'Email and password are required'}), 400

    user = User.query.filter_by(email=email).first()

    if not user or not check_password_hash(user.password_hash, password):
        return jsonify({'error': 'Invalid email or password'}), 401

    _claim_tester_pass(user)
    token = create_access_token(identity=str(user.id))
    # Return both keys for compatibility across mixed frontend/backend deploys.
    return jsonify({'token': token, 'access_token': token, 'user': user.to_dict()})


# === Continue with Google (sign in / sign up) ===
# Its own OAuth flow (openid, email, profile only), separate from calendar.
# Uses the same Google client as calendar sync; the callback address must be
# listed in that client's "Authorized redirect URIs" in Google Cloud.

_GOOGLE_NEXT = {'/app', '/plan', '/coach'}


def _google_next_ok(path):
    """Only our own pages: /app, /plan, /coach or /coach/<coach>."""
    return path in _GOOGLE_NEXT or bool(re.fullmatch(r'/coach/[a-z-]{1,40}', path or ''))


def _google_login_redirect_uri():
    return f"{_backend_url()}/api/auth/google/callback"


@app.route('/api/auth/google/start', methods=['GET'])
@limiter.limit('20 per minute')
def google_login_start():
    next_path = request.args.get('next') or '/app'
    if not _google_next_ok(next_path):
        next_path = '/app'
    front = _frontend_url()
    client_id = (os.getenv('GOOGLE_CLIENT_ID') or '').strip()
    if not client_id or not (os.getenv('GOOGLE_CLIENT_SECRET') or '').strip():
        return redirect(f"{front}{next_path}?google_error=not_configured")
    import secrets
    from urllib.parse import urlencode
    state = _make_signed_token(json.dumps({'next': next_path, 'n': secrets.token_urlsafe(8),
                                           'src': normalize_source(request.args.get('src'))
                                           if request.args.get('src') else ''}), 'google-login-state')
    params = {
        'client_id': client_id, 'redirect_uri': _google_login_redirect_uri(),
        'response_type': 'code', 'scope': 'openid email profile',
        'state': state, 'prompt': 'select_account', 'access_type': 'online',
    }
    return redirect('https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(params))


def _google_identity(code):
    """Swap the code for Google's signed ID token and check it. Returns
    (email, name) for a verified Google email, or raises."""
    import requests as req
    from google.oauth2 import id_token as g_id_token
    from google.auth.transport.requests import Request as GRequest
    r = req.post('https://oauth2.googleapis.com/token', data={
        'code': code, 'client_id': os.getenv('GOOGLE_CLIENT_ID', ''),
        'client_secret': os.getenv('GOOGLE_CLIENT_SECRET', ''),
        'redirect_uri': _google_login_redirect_uri(), 'grant_type': 'authorization_code',
    }, timeout=15)
    r.raise_for_status()
    info = g_id_token.verify_oauth2_token(r.json()['id_token'], GRequest(), os.getenv('GOOGLE_CLIENT_ID', ''))
    if not info.get('email') or not info.get('email_verified'):
        raise ValueError('Google account has no verified email')
    return info['email'].strip().lower(), (info.get('name') or info.get('given_name') or '').strip()


@app.route('/api/auth/google/callback', methods=['GET'])
def google_login_callback():
    front = _frontend_url()
    try:
        st = json.loads(_load_signed_token(request.args.get('state', ''), 'google-login-state', 900))
    except Exception:
        return redirect(f"{front}/app?google_error=expired")
    next_path = st.get('next') if _google_next_ok(st.get('next')) else '/app'
    if request.args.get('error') or not request.args.get('code'):
        return redirect(f"{front}{next_path}?google_error=cancelled")
    try:
        email, name = _google_identity(request.args['code'])
        email = email.strip().lower()
    except Exception as exc:
        app.logger.error('[google-login] %s', exc)
        return redirect(f"{front}{next_path}?google_error=failed")
    user = User.query.filter_by(email=email).first()
    if user is None:
        import secrets
        user = User(email=email, name=(name or email.split('@')[0])[:100],
                    password_hash=generate_password_hash(secrets.token_urlsafe(32)),
                    email_verified=True, signup_source=st.get('src') or 'google sign-in')
        db.session.add(user)
        db.session.flush()
        db.session.add(Hat(user_id=user.id, name='Main Hat', emoji='🎩', color='#667eea', position=0))
        db.session.commit()
        _claim_tester_pass(user)
        try:
            _send_email(email, WELCOME_SUBJECT, welcome_html(user.name, f'{front}/app', front))
        except Exception:
            pass
    elif not user.email_verified:
        user.email_verified = True        # Google has confirmed the address
        db.session.commit()
        _claim_tester_pass(user)
    code = _make_signed_token(str(user.id), 'google-login-code')
    return redirect(f"{front}{next_path}?google_code={code}")


@app.route('/api/auth/google/exchange', methods=['POST'])
@limiter.limit('20 per minute')
def google_login_exchange():
    """The page swaps the short-lived code from the callback for a sign-in token."""
    code = _text(_body().get('code'))
    try:
        user_id = int(_load_signed_token(code, 'google-login-code', 120))
    except Exception:
        return jsonify({'error': 'That Google sign-in link has expired. Please try again.'}), 400
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': 'Account not found.'}), 404
    token = create_access_token(identity=str(user.id))
    return jsonify({'token': token, 'access_token': token, 'user': user.to_dict()})


@app.route('/api/auth/forgot-password', methods=['POST'])
@limiter.limit('3 per minute; 10 per hour')
def forgot_password():
    email = _text(_body().get('email')).lower()
    if not email:
        return jsonify({'error': 'Email is required'}), 400

    user = User.query.filter_by(email=email).first()
    # Always return the same message — don't leak whether the email exists
    if user:
        s = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY'])
        token = s.dumps(email, salt='pw-reset')
        frontend_url = _frontend_url()
        reset_url = f"{frontend_url}/app#reset-password?token={token}"

        html = (
            f'<p>Hi {html_escape(user.name)},</p>'
            f'<p>Click the link below to reset your password. '
            f'The link expires in 1 hour.</p>'
            f'<p><a href="{reset_url}" style="color:#f97316;font-weight:600">'
            f'Reset my password</a></p>'
            f'<p style="color:#888;font-size:13px">If you didn\'t request this, '
            f'you can safely ignore this email.</p>'
        )
        _ok, reason = _send_email_result(email, 'Reset your happen password', html)
        if reason == 'not_configured':
            # Dev fallback: print the link so it can be tested without Resend.
            # Never when a real send fails: the link opens the account, and
            # anyone who can read the server's logs could use it.
            print(f'[forgot-password] reset URL: {reset_url}', flush=True)

    return jsonify({'message': 'If an account exists with that email, a reset link has been sent.'}), 200


@app.route('/api/auth/reset-password', methods=['POST'])
@limiter.limit('5 per minute')
def reset_password():
    data = _body()
    token = _text(data.get('token'))
    new_password = data.get('password')

    if not token or not new_password or not isinstance(new_password, str):
        return jsonify({'error': 'Token and new password are required'}), 400
    if len(new_password) < 8:
        return jsonify({'error': 'Password must be at least 8 characters'}), 400

    s = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY'])
    try:
        email = s.loads(token, salt='pw-reset', max_age=3600)  # 1-hour expiry
    except SignatureExpired:
        return jsonify({'error': 'Reset link has expired. Please request a new one.'}), 400
    except BadSignature:
        # "Set your password" links from the Premium trial email last 14 days.
        try:
            email = s.loads(token, salt='pw-set', max_age=14 * 24 * 3600)
        except SignatureExpired:
            return jsonify({'error': 'That link has expired. Use "Forgot password" to get a new one.'}), 400
        except BadSignature:
            return jsonify({'error': 'Invalid reset link.'}), 400

    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({'error': 'Account not found.'}), 404

    user.password_hash = generate_password_hash(new_password)
    db.session.commit()
    return jsonify({'message': 'Password updated successfully.'}), 200


@app.route('/api/auth/verify-email', methods=['GET'])
def verify_email():
    token = request.args.get('token', '').strip()
    if not token:
        return jsonify({'error': 'Verification token is required'}), 400

    try:
        email = _load_signed_token(token, 'email-verify', max_age=86400)  # 24 h
    except SignatureExpired:
        return jsonify({'error': 'Verification link has expired. Please request a new one.'}), 400
    except BadSignature:
        return jsonify({'error': 'Invalid verification link.'}), 400

    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({'error': 'Account not found.'}), 404

    already_verified = bool(user.email_verified)
    if not already_verified:
        user.email_verified = True
        db.session.commit()
        # Send welcome email
        frontend_url = _frontend_url()
        app_url = f"{frontend_url}/app"
        _send_email(email, WELCOME_SUBJECT, welcome_html(user.name, app_url, frontend_url))
        _claim_tester_pass(user)
        # Sign the person in on the first verification only. The link works
        # for 24 hours and can be clicked again, so later clicks must not hand
        # out a session; they go to sign-in as before. This covers the link
        # opening in a different browser from the one they signed up in.
        token = create_access_token(identity=str(user.id))
        return jsonify({'message': 'Email verified successfully.', 'already_verified': False,
                        'token': token, 'access_token': token, 'user': user.to_dict()}), 200

    return jsonify({'message': 'Email verified successfully.', 'already_verified': already_verified}), 200


@app.route('/api/auth/resend-verification', methods=['POST'])
@jwt_required()
@limiter.limit('3 per hour')
def resend_verification():
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    if user.email_verified:
        return jsonify({'message': 'Email is already verified.'}), 200

    frontend_url = _frontend_url()
    verify_token = _make_signed_token(user.email, 'email-verify')
    verify_url = f"{frontend_url}/app#verify-email?token={verify_token}"
    html = verify_html(user.name, verify_url, frontend_url)
    ok, reason = _send_email_result(user.email, VERIFY_SUBJECT, html)
    if not ok:
        if reason == 'not_configured':
            print(f'[resend-verification] verify URL: {verify_url}', flush=True)
            return jsonify({'error': "Email isn't set up yet. Please try again later."}), 503
        return jsonify({'error': "We couldn't send the email just now. Please try again later."}), 502

    return jsonify({'message': 'Verification email sent.'}), 200


@app.route('/api/auth/me', methods=['GET'])
@jwt_required()
def get_me():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    _claim_tester_pass(user)   # already signed in when added to the tester list
    return jsonify(user.to_dict())


@app.route('/api/auth/me', methods=['PATCH'])
@jwt_required()
def update_me():
    """Change the display name."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    name = _text(_body().get('name'))
    if not name:
        return jsonify({'error': 'Please enter a name'}), 400
    if len(name) > 100:
        return jsonify({'error': 'Name is too long (100 characters max)'}), 400
    user.name = name
    db.session.commit()
    return jsonify(user.to_dict())


@app.route('/api/auth/change-password', methods=['POST'])
@jwt_required()
@limiter.limit('5 per minute; 20 per hour')
def change_password():
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    data = _body()
    current, new = (v if isinstance(v, str) else '' for v in
                    (data.get('current_password'), data.get('new_password')))
    if not check_password_hash(user.password_hash, current):
        return jsonify({'error': 'Your current password is incorrect'}), 401
    if len(new) < 8:
        return jsonify({'error': 'New password must be at least 8 characters'}), 400
    if check_password_hash(user.password_hash, new):
        return jsonify({'error': 'That is already your password'}), 400
    user.password_hash = generate_password_hash(new)
    db.session.commit()
    return jsonify({'message': 'Password changed.'})


@app.route('/api/auth/change-email', methods=['POST'])
@jwt_required()
@limiter.limit('5 per minute; 20 per hour')
def change_email():
    """Move the account to a new address. Needs the password; the new address
    starts unverified and gets a verification email."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    data = _body()
    password = data.get('password')
    if not check_password_hash(user.password_hash, password if isinstance(password, str) else ''):
        return jsonify({'error': 'Your password is incorrect'}), 401
    email = _text(data.get('email')).lower()
    if not _EMAIL_RE.fullmatch(email) or len(email) > 120:
        return jsonify({'error': 'Please enter a valid email address'}), 400
    if email == user.email:
        return jsonify({'error': 'That is already your email address'}), 400
    if User.query.filter(User.email == email, User.id != user.id).first():
        return jsonify({'error': 'Another account already uses that email'}), 409
    user.email = email
    user.email_verified = False
    db.session.commit()

    frontend_url = _frontend_url()
    verify_url = f"{frontend_url}/app#verify-email?token={_make_signed_token(email, 'email-verify')}"
    sent, reason = _send_email_result(email, VERIFY_SUBJECT, verify_html(user.name, verify_url, frontend_url))
    if reason == 'not_configured':
        print(f'[change-email] verify URL: {verify_url}', flush=True)
    return jsonify({'user': user.to_dict(), 'verification_sent': sent})


@app.route('/api/auth/me', methods=['DELETE'])
@jwt_required()
def delete_account():
    """Permanently delete the account and everything belonging to it.

    Required by the App Store (guideline 5.1.1(v)): an app that lets people
    create an account must let them delete it from inside the app, not just
    deactivate it. Password confirmation guards against a stolen or borrowed
    session doing this by accident.
    """
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    password = _body().get('password')
    if not check_password_hash(user.password_hash, password if isinstance(password, str) else ''):
        return jsonify({'error': 'Password is incorrect'}), 401

    # Stop the payments first: with the account gone, nobody could.
    voice = _voice_plan_row(user_id)
    for subscription_id in (user.stripe_subscription_id, voice and voice.addon_subscription_id):
        if subscription_id and not _cancel_subscription(subscription_id):
            return jsonify({'error': "We couldn't cancel your subscription just now, so nothing was "
                                     'deleted. Please try again in a minute.'}), 502

    # Everything with this person's id on it, read from the tables themselves:
    # the database refuses to delete a user that any row still points at, so a
    # list kept by hand breaks this the day someone adds a table. Children
    # (milestones) go before their parents (goals).
    for table in reversed(db.metadata.sorted_tables):
        if 'user_id' in table.c:
            db.session.execute(table.delete().where(table.c.user_id == user_id))
    PendingPlan.query.filter(db.or_(PendingPlan.claimed_by == user_id, PendingPlan.email == user.email)) \
        .delete(synchronize_session=False)

    db.session.expire_all()
    db.session.delete(user)
    db.session.commit()
    return jsonify({'deleted': True,
                    'message': 'Your account and all its data have been deleted.'})


# === Hat Endpoints ===

@app.route('/api/hats', methods=['GET'])
@jwt_required()
def get_hats():
    user_id = int(get_jwt_identity())
    hats = Hat.query.filter_by(user_id=user_id).order_by(Hat.position, Hat.id).all()
    return jsonify([h.to_dict() for h in hats])


def _emoji(value):
    """One emoji. Families and flags are several characters joined together, and
    cutting one in the middle leaves a broken symbol: too long is refused."""
    value = _text(value)
    return value if len(value) <= 10 else ''


def _colour(value):
    value = _text(value)
    return value if len(value) <= 20 else ''


@app.route('/api/hats', methods=['POST'])
@jwt_required()
def create_hat():
    user_id = int(get_jwt_identity())
    data = _body()
    name = _text(data.get('name'), 100)
    if not name:
        return jsonify({'error': 'Hat name is required'}), 400

    max_pos = db.session.query(db.func.max(Hat.position)).filter_by(user_id=user_id).scalar() or 0
    hat = Hat(
        user_id=user_id,
        name=name,
        emoji=_emoji(data.get('emoji')) or '🎩',
        color=_colour(data.get('color')) or '#667eea',
        position=max_pos + 1,
    )
    db.session.add(hat)
    db.session.commit()
    return jsonify(hat.to_dict()), 201


@app.route('/api/hats/<int:hat_id>', methods=['PUT'])
@jwt_required()
def update_hat(hat_id):
    user_id = int(get_jwt_identity())
    hat = Hat.query.filter_by(id=hat_id, user_id=user_id).first()
    if not hat:
        return jsonify({'error': 'Hat not found'}), 404

    data = _body()
    if 'name' in data:
        name = _text(data['name'], 100)
        if not name:
            return jsonify({'error': 'Hat name is required'}), 400
        hat.name = name
    if 'emoji' in data:
        hat.emoji = _emoji(data['emoji']) or hat.emoji
    if 'color' in data:
        hat.color = _colour(data['color']) or hat.color

    db.session.commit()
    return jsonify(hat.to_dict())


@app.route('/api/hats/<int:hat_id>', methods=['DELETE'])
@jwt_required()
def delete_hat(hat_id):
    user_id = int(get_jwt_identity())
    hat = Hat.query.filter_by(id=hat_id, user_id=user_id).first()
    if not hat:
        return jsonify({'error': 'Hat not found'}), 404

    # Keep everything filed under this hat, with no hat. Every table that
    # points at hat.id has to be here: the database refuses to delete a hat
    # that something still refers to.
    for model in (Task, DoneTask, Goal):
        model.query.filter_by(hat_id=hat_id, user_id=user_id).update({'hat_id': None})
    # A calendar limited to certain hats must forget this one too, or its
    # settings can't be saved again. An empty list stays empty ("no hats"):
    # None would mean "every hat" and start sending tasks nobody chose to send.
    for conn in CalendarConnection.query.filter_by(user_id=user_id).all():
        prefs = conn.prefs_dict()
        if prefs['hat_ids'] and hat_id in prefs['hat_ids']:
            prefs['hat_ids'] = [h for h in prefs['hat_ids'] if h != hat_id]
            conn.prefs = calendar_prefs.dump(prefs)

    db.session.delete(hat)
    db.session.commit()
    return jsonify({'message': 'Hat deleted'})


@app.route('/api/hats/reorder', methods=['POST'])
@jwt_required()
def reorder_hats():
    user_id = int(get_jwt_identity())
    hat_ids = _body().get('hat_ids')
    mine = {h.id: h for h in Hat.query.filter_by(user_id=user_id).all()}
    for position, hat_id in enumerate(hat_ids if isinstance(hat_ids, list) else []):
        hat = mine.get(_id(hat_id))
        if hat:
            hat.position = position
    db.session.commit()
    hats = Hat.query.filter_by(user_id=user_id).order_by(Hat.position, Hat.id).all()
    return jsonify([h.to_dict() for h in hats])


# === Task Endpoints ===

@app.route('/api/tasks', methods=['GET'])
@jwt_required()
def get_tasks():
    user_id = int(get_jwt_identity())
    hat_id = request.args.get('hat_id', type=int)
    # view_date lets the frontend request tasks visible on a future date (e.g. tomorrow's pool)
    view_date = _day(request.args.get('view_date')) or _user_now().strftime('%Y-%m-%d')
    q = Task.query.filter_by(user_id=user_id)
    if hat_id is not None:
        q = q.filter_by(hat_id=hat_id)
    # Hide recurring tasks whose due date is after the requested view date
    q = q.filter(
        db.or_(
            Task.recurring == None,
            Task.recurring == '',
            Task.due == None,
            Task.due <= view_date,
        )
    )
    try:
        tasks = q.order_by(Task.position, Task.id).all()
    except Exception:
        # Schema may be missing new columns — run migration then retry
        db.session.rollback()
        migrate_db()
        tasks = q.order_by(Task.position, Task.id).all()
    return jsonify([t.to_dict() for t in tasks])


def _my_hat_id(user_id, hat_id):
    """The id if it's one of this person's hats, else None."""
    hat_id = _id(hat_id)
    hat = Hat.query.filter_by(id=hat_id, user_id=user_id).first() if hat_id else None
    return hat.id if hat else None


def _main_hat_id(user_id):
    """Where a task goes when no hat was picked. Hat names are encrypted, so the
    database can't look one up by name: compare here."""
    hats = Hat.query.filter_by(user_id=user_id).order_by(Hat.position, Hat.id).all()
    return next((h.id for h in hats if h.name == 'Main Hat'), None)


def _hhmm_or_none(value):
    """HH:MM, or None."""
    value = _text(value)
    return value if re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', value) else None


@app.route('/api/tasks', methods=['POST'])
@jwt_required()
def add_task():
    try:
        user_id = int(get_jwt_identity())
        user = db.session.get(User, user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        data = _body()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        input_str = _text(data.get('input'))
        # A comma starts another task, except the one in "Jan 5, 2027".
        tasks_raw = [t.strip() for t in re.split(r',(?!\s*\d{4}\s*(?:$|[,@!~^]))', input_str) if t.strip()]

        limit_error = check_task_limit(user, adding=max(1, len(tasks_raw)))
        if limit_error:
            return jsonify(limit_error), 403

        hat_id = _my_hat_id(user_id, data.get('hat_id')) or _main_hat_id(user_id)

        max_pos = db.session.query(db.func.max(Task.position)).filter_by(user_id=user_id).scalar() or 0
        next_pos = max_pos + 1

        all_tasks = []

        if input_str:
            for task_raw in tasks_raw:
                desc, cat, prio, recur, due = parse_task_input(task_raw, _user_now())
                if not desc:
                    continue
                task = Task(user_id=user_id, hat_id=hat_id, description=desc, category=cat,
                            priority=prio, recurring=recur, due=due, position=next_pos)
                db.session.add(task)
                all_tasks.append(task)
                next_pos += 1
        else:
            description = _text(data.get('description'))
            if not description:
                return jsonify({'error': 'Task description is required'}), 400
            due_val = scheduling.parse_due(_text(data.get('due')), _user_now())
            milestone_id = _id(data.get('milestone_id'))
            if milestone_id:
                m = GoalMilestone.query.filter_by(id=milestone_id, user_id=user_id).first()
                milestone_id = m.id if m else None
            task = Task(
                user_id=user_id,
                hat_id=hat_id,
                description=description,
                category=_text(data.get('category'), 100),
                priority=_text(data.get('priority'), 50).lower(),
                recurring=_text(data.get('recurring'), 50).lower(),
                due=due_val,
                position=next_pos,
                duration=_minutes(data.get('duration')) or 30,
                scheduled_time=_hhmm_or_none(data.get('scheduled_time')),
                scheduled_date=_day(data.get('scheduled_date')),
                notes=_text(data.get('notes')) or None,
                milestone_id=milestone_id,
            )
            db.session.add(task)
            all_tasks.append(task)

        if not all_tasks:
            return jsonify({'error': 'No valid tasks to add'}), 400

        db.session.commit()
        return jsonify(all_tasks[-1].to_dict()), 201

    except (HTTPException, DataError):
        raise
    except Exception:
        # Never the exception's own text: it can hold the query and its values.
        db.session.rollback()
        app.logger.exception('[tasks] adding a task failed')
        return jsonify({'error': "Something went wrong and the task wasn't added. Please try again."}), 500


@app.route('/api/tasks/<int:task_id>', methods=['PUT'])
@jwt_required()
def update_task(task_id):
    user_id = int(get_jwt_identity())
    task = Task.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return jsonify({'error': 'Task not found'}), 404

    # A value that can't be used leaves the task as it was, so one bad field
    # never costs someone the rest of their edit.
    data = _body()
    if 'description' in data:
        task.description = _text(data['description']) or task.description
    if 'category' in data:
        task.category = _text(data['category'], 100)
    if 'priority' in data:
        task.priority = _text(data['priority'], 50).lower()
    if 'recurring' in data:
        task.recurring = _text(data['recurring'], 50).lower()
    if 'due' in data:
        due_text = _text(data['due'])
        task.due = (scheduling.parse_due(due_text, _user_now()) or task.due) if due_text else None
    if 'hat_id' in data:
        task.hat_id = _my_hat_id(user_id, data['hat_id'])
    if 'subtasks' in data:
        task.subtasks = json.dumps(subtasks_mod.normalize(data['subtasks']))
    if 'duration' in data:
        task.duration = (_minutes(data['duration']) or task.duration) if data['duration'] else 30
    if 'scheduled_time' in data:
        task.scheduled_time = (_hhmm_or_none(data['scheduled_time']) or task.scheduled_time
                               if data['scheduled_time'] else None)
    if 'scheduled_date' in data:
        task.scheduled_date = (_day(data['scheduled_date']) or task.scheduled_date
                               if data['scheduled_date'] else None)
    if 'locked' in data:
        task.locked = bool(data.get('locked', False))
    if 'notes' in data:
        task.notes = _text(data['notes']) or None
    if 'milestone_id' in data:
        mid = _id(data['milestone_id'])
        if mid:
            m = GoalMilestone.query.filter_by(id=mid, user_id=user_id).first()
            task.milestone_id = m.id if m else task.milestone_id
        else:
            task.milestone_id = None

    db.session.commit()
    return jsonify(task.to_dict())


@app.route('/api/tasks/<int:task_id>', methods=['DELETE'])
@jwt_required()
def delete_task(task_id):
    user_id = int(get_jwt_identity())
    task = Task.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return jsonify({'error': 'Task not found'}), 404

    task_dict = task.to_dict()
    db.session.delete(task)
    db.session.commit()
    return jsonify({'message': 'Task deleted', 'task': task_dict})


_RESTORE_FIELDS = ('duration', 'scheduled_time', 'scheduled_date', 'locked', 'position',
                   'milestone_id', 'pomodoro_count', 'gcal_event_id', 'ms_event_id',
                   'gcal_synced_slot', 'ms_synced_slot')


def _complete_task(user_id, task):
    """Move a task to Done, exactly as ticking it in the app does: keep its
    calendar event, tick off a finished milestone, and bring a repeating task
    back with its next due date. Returns (done_task, respawned_task_or_None).
    Doesn't commit."""
    today = _user_now().date()
    # What Done doesn't show but un-ticking needs, to put the task back as it was.
    before = {field: getattr(task, field) for field in _RESTORE_FIELDS}

    done_task = DoneTask(
        user_id=user_id,
        hat_id=task.hat_id,
        description=task.description,
        category=task.category,
        priority=task.priority,
        recurring=task.recurring,
        due=task.due,
        subtasks=task.subtasks,
        notes=task.notes,
        added_at=task.created_at,
        last_done=today.strftime("%Y-%m-%d") if task.recurring else None,
    )
    db.session.add(done_task)
    task._keep_calendar_event = True      # a finished task's event stays as a record
    db.session.delete(task)

    # Goal → milestones → tasks: finishing the last open task linked to a
    # milestone marks the milestone done, moving the goal's progress bar.
    if task.milestone_id:
        remaining = Task.query.filter(
            Task.milestone_id == task.milestone_id,
            Task.user_id == user_id,
            Task.id != task.id,
        ).count()
        if remaining == 0:
            milestone = GoalMilestone.query.filter_by(
                id=task.milestone_id, user_id=user_id).first()
            if milestone and not milestone.done:
                milestone.done = True
                milestone.done_at = datetime.utcnow()
                before['finished_milestone'] = True

    # Respawn recurring tasks with next due date, subtasks reset to undone
    if task.recurring:
        repeat = task.recurring.strip().lower()      # "~Weekly" used to be stored as typed
        if repeat == 'daily':
            next_due = today + timedelta(days=1)
        elif repeat == 'weekly':
            next_due = today + timedelta(weeks=1)
        elif repeat == 'monthly':
            # same day next month
            month = today.month + 1
            year = today.year + (month - 1) // 12
            month = ((month - 1) % 12) + 1
            import calendar
            day = min(today.day, calendar.monthrange(year, month)[1])
            next_due = today.replace(year=year, month=month, day=day)
        else:
            next_due = today + timedelta(days=1)

        # Reset all subtasks to undone
        reset_subtasks = json.dumps([{**s, 'done': False} for s in task.subtasks_list()])

        max_pos = db.session.query(db.func.max(Task.position)).filter_by(user_id=user_id).scalar() or 0
        new_task = Task(
            user_id=user_id,
            hat_id=task.hat_id,
            description=task.description,
            category=task.category,
            priority=task.priority,
            recurring=task.recurring,
            due=next_due.strftime("%Y-%m-%d"),
            subtasks=reset_subtasks,
            notes=task.notes,
            duration=task.duration,
            position=max_pos + 1,
            created_at=task.created_at,     # the same task coming round again
        )
        db.session.add(new_task)
        db.session.flush()
        done_task.restore = json.dumps({**before, 'respawn_id': new_task.id})
        return done_task, new_task
    done_task.restore = json.dumps(before)
    db.session.flush()
    return done_task, None


def _complete_task_by_id(user_id, task_id):
    """For the AI: mark one task done. Returns what undo needs, or None."""
    task = Task.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return None
    before = task.to_dict()
    done_task, respawn = _complete_task(user_id, task)
    db.session.commit()
    return {'task': before, 'done_id': done_task.id,
            'respawn_id': respawn.id if respawn else None}


def _uncomplete_task(user_id, done_id, respawn_id):
    """Undo for _complete_task_by_id: drop the Done entry and any respawned
    repeat (the caller recreates the original task)."""
    if done_id:
        DoneTask.query.filter_by(id=done_id, user_id=user_id).delete()
    if respawn_id:
        Task.query.filter_by(id=respawn_id, user_id=user_id).delete()


@app.route('/api/tasks/<int:task_id>/done', methods=['POST'])
@jwt_required()
def mark_task_done(task_id):
    user_id = int(get_jwt_identity())
    task = Task.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return jsonify({'error': 'Task not found'}), 404

    done_task, _ = _complete_task(user_id, task)
    db.session.commit()
    return jsonify(done_task.to_dict())


@app.route('/api/tasks/done/<int:done_task_id>/restore', methods=['POST'])
@jwt_required()
def restore_done_task(done_task_id):
    user_id = int(get_jwt_identity())
    done_task = DoneTask.query.filter_by(id=done_task_id, user_id=user_id).first()
    if not done_task:
        return jsonify({'error': 'Task not found'}), 404

    task = Task(
        user_id=user_id,
        hat_id=done_task.hat_id,
        description=done_task.description,
        category=done_task.category,
        priority=done_task.priority,
        recurring=done_task.recurring,
        due=done_task.due,
        subtasks=done_task.subtasks,
        notes=done_task.notes,
        created_at=done_task.added_at or datetime.utcnow(),
    )
    try:
        before = json.loads(done_task.restore or '{}')
    except ValueError:
        before = {}
    for field in _RESTORE_FIELDS:
        if before.get(field) is not None:
            setattr(task, field, before[field])
    if task.milestone_id:
        milestone = GoalMilestone.query.filter_by(id=task.milestone_id, user_id=user_id).first()
        if milestone is None:
            task.milestone_id = None        # deleted since
        elif before.get('finished_milestone'):
            milestone.done, milestone.done_at = False, None
    # A repeating task already came back for next time. Un-ticking means that
    # hasn't happened yet, so take the next one away again, unless its day has
    # come and it's in the list being worked on.
    if before.get('respawn_id'):
        nxt = Task.query.filter_by(id=before['respawn_id'], user_id=user_id).first()
        if nxt and nxt.due and nxt.due > _user_now().strftime('%Y-%m-%d'):
            db.session.delete(nxt)
    db.session.add(task)
    db.session.delete(done_task)
    db.session.commit()
    return jsonify(task.to_dict())


@app.route('/api/tasks/done', methods=['GET'])
@jwt_required()
def get_done_tasks():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    hat_id = request.args.get('hat_id', type=int)
    q = DoneTask.query.filter_by(user_id=user_id)
    if hat_id is not None:
        q = q.filter_by(hat_id=hat_id)
    # Archive gating: limit history by tier
    days = ARCHIVE_DAYS.get(user.tier if user else 'free', 30)
    if days is not None:
        cutoff = datetime.utcnow() - timedelta(days=days)
        q = q.filter(DoneTask.completed_at >= cutoff)
    done_tasks = q.order_by(DoneTask.completed_at.desc()).all()
    return jsonify([t.to_dict() for t in done_tasks])


@app.route('/api/tasks/categories', methods=['GET'])
@jwt_required()
def get_tasks_by_category():
    user_id = int(get_jwt_identity())
    hat_id = request.args.get('hat_id', type=int)
    q = Task.query.filter_by(user_id=user_id)
    if hat_id is not None:
        q = q.filter_by(hat_id=hat_id)
    tasks = q.order_by(Task.position, Task.id).all()
    from collections import defaultdict
    grouped = defaultdict(list)
    for task in tasks:
        category = task.category.strip() if task.category else "Uncategorized"
        grouped[category].append(task.to_dict())
    return jsonify(dict(grouped))


@app.route('/api/tasks/reorder', methods=['POST'])
@jwt_required()
def reorder_tasks():
    user_id = int(get_jwt_identity())
    sent = _body().get('tasks')
    if not sent or not isinstance(sent, list):
        return jsonify({'error': 'No tasks provided'}), 400

    everything = Task.query.filter_by(user_id=user_id).order_by(Task.position, Task.id).all()
    left = {t.id: t for t in everything}
    moved = [left.pop(_id(t.get('id')), None) for t in sent if isinstance(t, dict)]
    # One hat or category can be dragged on its own: the tasks it left out keep
    # their order after it, as the app shows them, instead of sharing numbers.
    tasks = [t for t in moved if t] + list(left.values())
    for position, task in enumerate(tasks):
        task.position = position
    db.session.commit()
    return jsonify({'message': 'Tasks reordered successfully', 'tasks': [t.to_dict() for t in tasks]}), 200


# === Pomodoro count (premium) ===

@app.route('/api/tasks/<int:task_id>/pomodoro', methods=['POST'])
@jwt_required()
def increment_pomodoro(task_id):
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium subscription required'}), 403
    task = Task.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return jsonify({'error': 'Task not found'}), 404
    task.pomodoro_count = (task.pomodoro_count or 0) + 1
    db.session.commit()
    return jsonify({'pomodoro_count': task.pomodoro_count}), 200


# === Analytics Endpoint (premium) ===

@app.route('/api/analytics', methods=['GET'])
@jwt_required()
def get_analytics():
    from collections import defaultdict, Counter

    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium required', 'upgrade_required': True}), 403

    today = _user_now().date()
    thirty_ago = datetime.utcnow() - timedelta(days=30)

    done_all = DoneTask.query.filter_by(user_id=user_id).all()
    done_30  = [d for d in done_all if d.completed_at and d.completed_at >= thirty_ago]
    active   = Task.query.filter_by(user_id=user_id).all()

    # Completions by day (last 30 days)
    by_day = defaultdict(int)
    for dt in done_30:
        by_day[scheduling.local_day(dt.completed_at, _user_tz()).isoformat()] += 1

    completed_by_day = [
        {'date': (today - timedelta(days=i)).isoformat(),
         'count': by_day.get((today - timedelta(days=i)).isoformat(), 0)}
        for i in range(29, -1, -1)
    ]

    # Category + priority breakdowns
    cat_done    = Counter(d.category or 'Uncategorized' for d in done_all)
    prio_done   = Counter(d.priority or '' for d in done_all)
    cat_active  = Counter(t.category or 'Uncategorized' for t in active)
    prio_active = Counter(t.priority or '' for t in active)

    # Streak (consecutive days ending today)
    streak = 0
    d = today
    while by_day.get(d.isoformat(), 0) > 0:
        streak += 1
        d -= timedelta(days=1)

    # Overdue
    today_str = today.isoformat()
    overdue = sum(1 for t in active if t.due and t.due < today_str)

    return jsonify({
        'total_completed': len(done_all),
        'completed_last_30': len(done_30),
        'completed_by_day': completed_by_day,
        'completed_by_category': dict(cat_done.most_common(10)),
        'active_by_category': dict(cat_active.most_common(10)),
        'completed_by_priority': dict(prio_done),
        'active_by_priority': dict(prio_active),
        'overdue_count': overdue,
        'avg_per_day': round(len(done_30) / 30, 1),
        'streak': streak,
        # Shown instead of the streak: a running total that a missed day can't
        # wipe out (streaks that reset tend to feel like failure).
        'active_days_30': sum(1 for c in by_day.values() if c > 0),
    })


# === Export Endpoint (pro + premium) ===

@app.route('/api/export', methods=['GET'])
@jwt_required()
def export_tasks():
    import csv as csvmod, io as iomod

    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user or user.tier not in ('pro', 'premium'):
        return jsonify({'error': 'Pro or Premium required', 'upgrade_required': True}), 403

    fmt = request.args.get('format', 'json').lower()
    active = Task.query.filter_by(user_id=user_id).order_by(Task.position).all()
    done   = DoneTask.query.filter_by(user_id=user_id).order_by(DoneTask.completed_at.desc()).all()
    hats   = {h.id: h.name for h in Hat.query.filter_by(user_id=user_id).all()}

    def task_row(t, status):
        return {
            'status': status,
            'description': t.description,
            'notes': (t.notes or '').replace('\n', ' '),
            'category': t.category or '',
            'priority': t.priority or '',
            'recurring': t.recurring or '',
            'due': t.due or '',
            'hat': hats.get(t.hat_id, ''),
            'created_at': (t.created_at.isoformat() if hasattr(t, 'created_at') and t.created_at else ''),
            'completed_at': (t.completed_at.isoformat() if hasattr(t, 'completed_at') and t.completed_at else ''),
        }

    rows = [task_row(t, 'active') for t in active] + [task_row(t, 'completed') for t in done]

    if fmt == 'csv':
        out = iomod.StringIO()
        if rows:
            writer = csvmod.DictWriter(out, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        return Response(
            out.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename=happen-export.csv'},
        )
    return Response(
        json.dumps(rows, indent=2),
        mimetype='application/json',
        headers={'Content-Disposition': 'attachment; filename=happen-export.json'},
    )


# === Subscription Info (includes archive days) ===

# === Stripe Endpoints ===

@app.route('/api/stripe/tiers', methods=['GET'])
def get_tiers():
    return jsonify({
        tier: {
            'name': TIERS[tier]['name'],
            'price': TIERS[tier]['price'],
            'max_tasks': TIERS[tier]['max_tasks'],
            'features': TIER_FEATURES[tier],
        }
        for tier in TIERS
    })


@app.route('/api/stripe/create-checkout-session', methods=['POST'])
@jwt_required()
def create_checkout_session():
    if not stripe.api_key:
        return jsonify({'error': 'Stripe is not configured on the server. Contact the administrator.'}), 503

    try:
        user_id = int(get_jwt_identity())
        user = User.query.get(user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        tier = _text(_body().get('tier'))

        price_map = {
            'pro':     os.getenv('STRIPE_PRO_PRICE_ID'),
            'premium': os.getenv('STRIPE_PREMIUM_PRICE_ID'),
        }
        price_id = price_map.get(tier)
        if not price_id:
            return jsonify({'error': 'Invalid tier selected'}), 400

        if not user.stripe_customer_id:
            customer = stripe.Customer.create(email=user.email, name=user.name)
            user.stripe_customer_id = customer.id
            db.session.commit()

        frontend_url = _frontend_url()
        session = stripe.checkout.Session.create(
            customer=user.stripe_customer_id,
            payment_method_types=['card'],
            line_items=[{'price': price_id, 'quantity': 1}],
            mode='subscription',
            # The app itself: "/" is the marketing page, and there is no /pricing.
            success_url=f"{frontend_url}/app?upgrade=success",
            cancel_url=f"{frontend_url}/app",
            metadata={'user_id': str(user_id), 'tier': tier},
        )
        return jsonify({'url': session.url})

    except stripe.error.StripeError as e:
        return jsonify({'error': str(e)}), 400


@app.route('/api/stripe/billing-portal', methods=['POST'])
@jwt_required()
def billing_portal():
    """A Stripe customer-portal link where the user can change card, see
    invoices, or cancel."""
    if not stripe.api_key:
        return jsonify({'error': 'Billing is not set up on this server.'}), 503
    user = db.session.get(User, int(get_jwt_identity()))
    if not user or not user.stripe_customer_id:
        return jsonify({'error': 'There is no billing account to manage yet.'}), 404
    frontend_url = _frontend_url()
    try:
        session = stripe.billing_portal.Session.create(
            customer=user.stripe_customer_id, return_url=f'{frontend_url}/app')
        return jsonify({'url': session.url})
    except stripe.error.StripeError as e:
        app.logger.error('[billing-portal] %s', e)
        return jsonify({'error': "Couldn't open billing just now. Please try again later."}), 502


def _cancel_subscription(subscription_id, **options):
    """End a Stripe subscription now. True if it's over (or already was).
    prorate=True credits the unused time to the customer's next invoice."""
    if not stripe.api_key:
        return True
    try:
        stripe.Subscription.cancel(subscription_id, **options)
        return True
    except stripe.error.InvalidRequestError as e:
        if e.code == 'resource_missing' or 'canceled' in str(e).lower():
            return True
        app.logger.error('[billing] could not cancel %s: %s', subscription_id, e)
        return False
    except stripe.error.StripeError as e:
        app.logger.error('[billing] could not cancel %s: %s', subscription_id, e)
        return False


def _checkout_user(session):
    """The madeHappen user a completed checkout belongs to, or None.

    The Stripe account is shared with other sites, so this endpoint also
    receives their checkouts. Every madeHappen checkout is made for the
    user's own Stripe customer, so only a session whose customer matches the
    user named in its metadata counts."""
    meta = session.get('metadata') or {}
    try:
        user_id = int(meta.get('user_id') or 0)
    except (TypeError, ValueError):
        return None
    if not user_id:
        return None
    user = User.query.get(user_id)
    if not user or not user.stripe_customer_id:
        return None
    if session.get('customer') != user.stripe_customer_id:
        return None
    return user


@app.route('/api/stripe/webhook', methods=['POST'])
def stripe_webhook():
    if not stripe.api_key:
        return jsonify({'error': 'Stripe not configured'}), 503

    payload = request.get_data()
    sig_header = request.headers.get('Stripe-Signature')
    webhook_secret = os.getenv('STRIPE_WEBHOOK_SECRET')

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except (ValueError, stripe.error.SignatureVerificationError):
        return jsonify({'error': 'Invalid signature'}), 400

    event_type = event['type']

    # Voice add-ons are their own subscriptions: never let one change the plan.
    if _voice_addon_webhook(event_type, event['data']['object']):
        return jsonify({'received': True})

    if event_type == 'checkout.session.completed' and \
            (event['data']['object'].get('metadata') or {}).get('kind') == 'voice_topup':
        session = event['data']['object']
        meta = session.get('metadata') or {}
        if session.get('payment_status') == 'paid' and _checkout_user(session):
            try:
                minutes = int(meta.get('minutes') or voice_minutes.topup_minutes())
            except ValueError:
                minutes = voice_minutes.topup_minutes()
            voice_minutes.add_topup(db, VoiceTopup, VoiceTopupPurchase,
                                    int(meta['user_id']), minutes, session['id'])
    elif event_type == 'checkout.session.completed':
        session = event['data']['object']
        tier = (session.get('metadata') or {}).get('tier')
        subscription_id = session.get('subscription')
        if tier in ('pro', 'premium'):
            user = _checkout_user(session)
            if user:
                replaced = user.stripe_subscription_id
                user.tier = tier
                user.stripe_subscription_id = subscription_id
                user.premium_until = None        # paying ends any free pass
                user.pass_prev_tier = None
                db.session.commit()
                # Going from Pro to Premium makes a new subscription. Without
                # this the old one goes on charging, and nothing here knows it.
                if replaced and subscription_id and replaced != subscription_id:
                    _cancel_subscription(replaced, prorate=True)
                if (session.get('metadata') or {}).get('kind') == 'plan_trial':
                    _start_card_trial(user, subscription_id,
                                      (session.get('metadata') or {}).get('new_account') == '1')

    elif event_type in ('customer.subscription.deleted', 'customer.subscription.paused'):
        subscription = event['data']['object']
        user = User.query.filter_by(stripe_subscription_id=subscription['id']).first()
        if user:
            user.tier = 'free'
            user.stripe_subscription_id = None
            user.premium_until = None
            user.pass_prev_tier = None
            db.session.commit()

    return jsonify({'received': True})


@app.route('/api/stripe/subscription', methods=['GET'])
@jwt_required()
def get_subscription():
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    tier = user.tier
    active_count = Task.query.filter_by(user_id=user_id).count()
    max_tasks = TIERS[tier]['max_tasks']

    result = {
        'tier': tier,
        'tier_name': TIERS[tier]['name'],
        'price': TIERS[tier]['price'],
        'max_tasks': max_tasks,
        'active_task_count': active_count,
        'at_limit': (max_tasks is not None and active_count >= max_tasks),
        'has_subscription': bool(user.stripe_subscription_id),
        'premium_until': user.premium_until.isoformat() + 'Z' if user.premium_until else None,
    }

    if user.stripe_subscription_id and stripe.api_key:
        try:
            sub = stripe.Subscription.retrieve(user.stripe_subscription_id)
            result['subscription_status'] = sub.status
            result['current_period_end'] = sub.current_period_end
        except Exception:
            pass

    return jsonify(result)


_premium_users_applied = False


@app.route('/api/health', methods=['GET'])
def health():
    global _premium_users_applied
    if not _premium_users_applied:
        _premium_users_applied = True
        try:
            raw = os.environ.get("PREMIUM_USERS") or ""
            emails = [e.strip().lower() for e in raw.split(",") if e.strip()]
            for email in emails:
                user = User.query.filter_by(email=email).first()
                if user is not None and user.tier != "premium":
                    user.tier = "premium"
                    db.session.commit()
                    print(f"[health/PREMIUM_USERS] upgraded user {user.id} to premium", flush=True)
        except Exception as e:
            print(f"[health/PREMIUM_USERS] error: {e}", flush=True)
    # AI readiness booleans (no secrets) — lets a deployer see at a glance why
    # /api/chat and /api/coach might answer 503 "not configured".
    try:
        import anthropic as _anthropic_probe  # noqa: F401
        sdk_installed = True
    except ImportError:
        sdk_installed = False
    # A set-but-rejected key answers 401 from the API rather than 503 here, so
    # report enough to tell a truncated paste from a quoted or padded one.
    # Booleans and a length only — never any key material; this route is public.
    try:
        ai_info = {'sdk_installed': sdk_installed, **_chat_module().key_diagnostics()}
    except Exception:
        ai_info = {'sdk_installed': sdk_installed,
                   'api_key_set': bool(os.getenv('ANTHROPIC_API_KEY'))}
    voice_info = {
        'api_key_set': bool(natural_voice.api_key()),
        'voice_id_set': bool(natural_voice.voices()),
        'voices': [v['name'] for v in natural_voice.voices()],
        **natural_voice.voices_diagnostics(),
        'last_error': natural_voice.last_error['code'] or natural_voice.last_error['message'],
        'last_error_hint': natural_voice.last_error['hint'],
        'last_error_at': natural_voice.last_error['at'],
        'model': natural_voice.model_id(),
        'studio_minutes_per_week': voice_minutes.studio_minutes_per_week(),
        'standard_minutes_per_day': voice_minutes.standard_minutes_per_day(),
        'topup_ready': bool(voice_minutes.topup_price_id()) and bool(stripe.api_key),
        'ready': natural_voice.configured(),
    }
    return jsonify({'status': 'ok', 'ai': ai_info, 'email': _email_diagnostics(),
                    'natural_voice': voice_info, 'calendar': _calendar_diagnostics(),
                    'encryption': field_crypto.diagnostics()})


@app.route('/api/admin/test-email', methods=['POST'])
@limiter.limit('5 per minute')
def admin_test_email():
    """Send a test email and return exactly what Resend said. Needs
    ADMIN_SECRET_KEY, like the other admin route."""
    admin_key = os.getenv('ADMIN_SECRET_KEY')
    if not admin_key:
        return jsonify({'error': 'Admin access not configured'}), 403
    data = request.json or {}
    if data.get('admin_key') != admin_key:
        return jsonify({'error': 'Invalid admin key'}), 403
    to = (data.get('to') or '').strip()
    if not _EMAIL_RE.fullmatch(to):
        return jsonify({'error': 'Give a valid "to" address'}), 400
    ok, reason = _send_email_result(
        to, 'happen test email',
        '<p>This is a test email from happen. If you can read this, email works.</p>')
    return jsonify({'sent': ok, 'from': _email_from(),
                    'error': None if ok else reason,
                    'hint': None if ok else (_email_hint(reason or '') or None)}), (200 if ok else 502)


# === Usage counts and Premium passes (admin panel) ===

def _record_usage(user_id, feature, n=1, voice=False):
    """Count one use of a feature for today. Never raises: usage counting
    must not break the thing being counted."""
    features = [feature] + (['voice_mode'] if voice else [])
    day = datetime.utcnow().strftime('%Y-%m-%d')
    for f in features:
        try:
            row = UsageCount.query.filter_by(user_id=user_id, day=day, feature=f).first()
            if row is None:
                db.session.add(UsageCount(user_id=user_id, day=day, feature=f, count=n))
            else:
                row.count = (row.count or 0) + n
            db.session.commit()
        except Exception:
            db.session.rollback()
            try:   # lost a race to insert the same row: add to it instead
                UsageCount.query.filter_by(user_id=user_id, day=day, feature=f).update(
                    {UsageCount.count: UsageCount.count + n})
                db.session.commit()
            except Exception:
                db.session.rollback()


_seen_today = set()          # (user_id, day) already counted as active in this process
_last_pass_sweep = [0.0]


def _expire_premium_passes():
    """Pass over: back to the plan they had before. Runs at most once a minute."""
    now = _time.time()
    if now - _last_pass_sweep[0] < 60:
        return
    _last_pass_sweep[0] = now
    try:
        for user in User.query.filter(User.premium_until.isnot(None),
                                      User.premium_until < datetime.utcnow()).all():
            if user.tier == 'premium':
                user.tier = user.pass_prev_tier or 'free'
            user.premium_until = None
            user.pass_prev_tier = None
        db.session.commit()
    except Exception:
        db.session.rollback()


def _start_premium_pass(user, days):
    """Premium for `days` days; adds to a pass already running. Returns False
    if they already have Premium that isn't a pass (paid or permanent)."""
    if user.tier == 'premium' and not user.premium_until:
        return False
    now = datetime.utcnow()
    if user.premium_until and user.premium_until > now:
        user.premium_until = user.premium_until + timedelta(days=days)
    else:
        user.pass_prev_tier = user.tier
        user.premium_until = now + timedelta(days=days)
        if user.trial_started_at is None:
            # First pass this person has had: start the trial email series.
            # The background loop sends email 1 within a few minutes.
            user.trial_started_at = now
            user.trial_step = 0
            user.trial_last_sent = None
    user.tier = 'premium'
    return True


def _claim_tester_pass(user):
    """If this person is on the tester list and hasn't used their pass yet,
    start it now. Called on sign-up, sign-in and app load."""
    if not user or not user.email:
        return
    try:
        invite = TesterInvite.query.filter_by(email=user.email.lower(), claimed_at=None).first()
        if not invite:
            return
        _start_premium_pass(user, invite.days or 10)
        invite.claimed_at = datetime.utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()


@app.before_request
def _usage_before_request():
    if not request.path.startswith('/api/'):
        return
    _expire_premium_passes()
    try:
        verify_jwt_in_request(optional=True)
        ident = get_jwt_identity()
    except Exception:
        return
    if not ident:
        return
    key = (int(ident), datetime.utcnow().strftime('%Y-%m-%d'))
    if key not in _seen_today:
        if len(_seen_today) > 50000:
            _seen_today.clear()
        _seen_today.add(key)
        _record_usage(key[0], 'active')


def _admin_ok():
    """ADMIN_SECRET_KEY, as the X-Admin-Key header (the admin page) or ?key=."""
    admin_key = os.getenv('ADMIN_SECRET_KEY') or ''
    given = request.headers.get('X-Admin-Key') or request.args.get('key') or ''
    return bool(admin_key) and hmac.compare_digest(given.encode(), admin_key.encode())


@app.route('/admin', methods=['GET'])
def admin_page():
    """The admin panel. The page itself holds no data: it asks for the admin
    key and reads /api/admin/usage with it."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'admin_page.html')
    with open(path, encoding='utf-8') as fh:
        resp = Response(fh.read(), mimetype='text/html')
    resp.headers['X-Robots-Tag'] = 'noindex'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


# The /plan funnel, in order. Steps are counted when reached.
PLAN_FUNNEL = [
    ('view', 'Opened /plan'),
    ('start', 'Started'),
    ('step:areas', 'Areas of life'),
    ('step:aspiration', 'Aspiration'),
    ('step:focus', 'Focus'),
    ('step:habit', 'Habit'),
    ('step:hard', 'Hard days'),
    ('step:first', 'First step'),
    ('finish', 'Finished (saved or emailed)'),
]
PLAN_EXTRA = [
    ('resume', 'Resumed a saved draft'),
    ('ai_focus_ideas', 'Got focus ideas'),
    ('ai_habit_ideas', 'Asked for habit ideas'),
    ('habit_too_big', 'Habit flagged as big'),
    ('another_focus', 'Added another focus'),
    ('tip_saved', 'Saved a tip to try'),
    ('print', 'Printed or saved the plan'),
    ('emailed', 'Emailed themselves the plan'),
    ('account_created', 'Signed up or signed in on /plan'),
    ('claimed', 'Set up an emailed plan in happen'),
    ('open_app', 'Opened happen from the plan'),
    ('trial_offer', 'Saw the free Premium month offer'),
    ('trial_checkout', 'Went to checkout for the free month'),
    ('trial_started', 'Started the free Premium month (card added)'),
    ('trial_cancelled', 'Left checkout without starting'),
]
PLAN_EVENTS = {e for e, _ in PLAN_FUNNEL + PLAN_EXTRA}


# === Website counts (homepage, about, help, /plan) ===

SITE_PAGES = {'home', 'about', 'help', 'plan', 'privacy', 'terms'}
_SOURCE_MAP = [
    (r'(^|\.)google\.', 'google'), (r'(^|\.)bing\.com$', 'bing'), (r'duckduckgo', 'duckduckgo'),
    (r'(^|\.)(t\.co|twitter\.com|x\.com)$', 'x / twitter'), (r'facebook\.com$|^fb\.', 'facebook'),
    (r'instagram\.com$', 'instagram'), (r'linkedin\.com$|^lnkd\.in$', 'linkedin'),
    (r'reddit\.com$', 'reddit'), (r'tiktok\.com$', 'tiktok'), (r'youtube\.com$|^youtu\.be$', 'youtube'),
    (r'chatgpt\.com$|openai\.com$', 'chatgpt'), (r'perplexity\.ai$', 'perplexity'),
    (r'claude\.ai$', 'claude'), (r'mail\.|gmail|outlook|yahoo', 'email'),
    (r'madehappen\.com$|railway\.app$|^localhost$|^127\.0\.0\.1$', 'internal'),
]


def normalize_source(raw):
    """A short, tidy label for where someone came from."""
    s_ = re.sub(r'[^a-z0-9._ /-]', '', str(raw or '').strip().lower())[:60]
    if not s_ or s_ == 'direct':
        return 'direct'
    host = re.sub(r'^www\.', '', s_)
    for pat, label in _SOURCE_MAP:
        if re.search(pat, host):
            return label
    return host[:40]


def _site_count(day, page, event, key):
    row = SiteStat.query.filter_by(day=day, page=page, event=event, key=key).first()
    if row is None:
        row = SiteStat(day=day, page=page, event=event, key=key, count=0)
        db.session.add(row)
    row.count = (row.count or 0) + 1


@app.route('/api/site/event', methods=['POST'])
@limiter.limit('60 per minute')
def site_event():
    """Count a website visit or click. No cookies; nothing about the person."""
    d = request.get_json(silent=True) or {}
    page = str(d.get('page') or '')
    event = str(d.get('event') or '')
    if page not in SITE_PAGES or event not in ('visit', 'click'):
        return jsonify({'error': 'Unknown event'}), 400
    src = normalize_source(d.get('src'))
    device = d.get('device') if d.get('device') in ('phone', 'tablet', 'desktop') else 'unknown'
    day = datetime.utcnow().strftime('%Y-%m-%d')
    try:
        if event == 'visit':
            _site_count(day, page, 'visit', '')
            _site_count(day, page, 'source', src)
            _site_count(day, page, 'device', device)
        else:
            key = ' '.join(str(d.get('key') or '').split())[:80]
            if not key:
                return jsonify({'ok': True})
            _site_count(day, page, 'click', key)
            if re.search(r'(sign ?up|get started|start free|try|create|register)', key, re.I):
                _site_count(day, page, 'signup_click', src)
        db.session.commit()
    except Exception:
        db.session.rollback()
    return jsonify({'ok': True})


def _site_stats(since, users):
    rows = SiteStat.query.filter(SiteStat.day >= since).all()
    pages, sources, devices, clicks, signup_clicks, daily = {}, {}, {}, {}, {}, {}
    for r in rows:
        if r.event == 'visit':
            pages[r.page] = pages.get(r.page, 0) + r.count
            if r.page == 'home':
                daily[r.day] = daily.get(r.day, 0) + r.count
        elif r.event == 'source':
            sources.setdefault(r.key, {'source': r.key, 'visits': 0, 'signup_clicks': 0, 'signups': 0})
            sources[r.key]['visits'] += r.count
        elif r.event == 'device':
            devices[r.key] = devices.get(r.key, 0) + r.count
        elif r.event == 'click' and r.page == 'home':
            clicks[r.key] = clicks.get(r.key, 0) + r.count
        elif r.event == 'signup_click':
            signup_clicks[r.key] = signup_clicks.get(r.key, 0) + r.count
    since_dt = datetime.strptime(since, '%Y-%m-%d')
    new_users = [u for u in users if u.created_at and u.created_at >= since_dt]
    for k, n in signup_clicks.items():
        sources.setdefault(k, {'source': k, 'visits': 0, 'signup_clicks': 0, 'signups': 0})['signup_clicks'] = n
    for u in new_users:
        k = u.signup_source or 'unknown'
        sources.setdefault(k, {'source': k, 'visits': 0, 'signup_clicks': 0, 'signups': 0})['signups'] += 1
    signups_daily = {}
    for u in new_users:
        d = u.created_at.strftime('%Y-%m-%d')
        signups_daily[d] = signups_daily.get(d, 0) + 1
    home = pages.get('home', 0)
    signup_click_total = sum(signup_clicks.values())
    return {
        'pages': pages,
        'home_visits': home,
        'signup_clicks': signup_click_total,
        'signups': len(new_users),
        'verified': sum(1 for u in new_users if u.email_verified),
        'paying': sum(1 for u in new_users if u.stripe_subscription_id),
        'trials': sum(1 for u in new_users if u.card_trial_at),
        'sources': sorted(sources.values(), key=lambda x: (-x['visits'], -x['signups'])),
        'devices': devices,
        'clicks': [{'label': k, 'count': v} for k, v in sorted(clicks.items(), key=lambda kv: -kv[1])[:20]],
        'daily': [{'day': d, 'visits': daily.get(d, 0), 'signups': signups_daily.get(d, 0)}
                  for d in sorted(set(daily) | set(signups_daily))],
    }


@app.route('/api/plan/event', methods=['POST'])
@limiter.limit('120 per minute')
def plan_event():
    """Count one /plan event. Works signed in or not. Keeps the name they gave
    and how far they got (see PlanRun), never what they wrote."""
    event = _text(_body().get('event'))
    if event not in PLAN_EVENTS:
        return jsonify({'error': 'Unknown event'}), 400
    user_id = 0
    try:
        verify_jwt_in_request(optional=True)
        ident = get_jwt_identity()
        user_id = int(ident) if ident else 0
    except Exception:
        user_id = 0
    day = datetime.utcnow().strftime('%Y-%m-%d')
    try:
        row = PlanStat.query.filter_by(day=day, event=event, user_id=user_id).first()
        if row is None:
            row = PlanStat(day=day, event=event, user_id=user_id, count=0)
            db.session.add(row)
        row.count = (row.count or 0) + 1
        db.session.commit()
    except Exception:
        db.session.rollback()      # a race on the first count of the day: fine to drop
    _record_plan_run(request.json or {}, event, user_id)
    return jsonify({'ok': True})


# Steps in order, for "how far did they get".
_PLAN_RANK = {e: i for i, (e, _) in enumerate(PLAN_FUNNEL)}
_RUN_ID_RE = re.compile(r'^[a-z0-9]{8,40}$')


def _record_plan_run(data, event, user_id):
    """Keep one row per go at /plan: their name and the furthest step."""
    if user_id:
        u = db.session.get(User, user_id)
        if u and u.exclude_from_stats:
            return
    run_id = str(data.get('run') or '')
    if not _RUN_ID_RE.match(run_id):
        return
    name = ' '.join(str(data.get('name') or '').split())[:40] or None
    try:
        now = datetime.utcnow()
        PlanRun.query.filter(PlanRun.updated_at < now - timedelta(days=60)).delete()
        row = PlanRun.query.filter_by(run_id=run_id).first()
        if row is None:
            row = PlanRun(run_id=run_id, started_at=now, furthest_rank=0)
            db.session.add(row)
        if name:
            row.name = name
        if user_id:
            row.user_id = user_id
        rank = _PLAN_RANK.get(event)
        if rank is not None and rank >= (row.furthest_rank or 0):
            row.furthest_rank, row.furthest = rank, event
        if event == 'finish':
            row.finished = True
        elif event == 'emailed':
            row.emailed = True
        elif event in ('account_created', 'claimed', 'trial_checkout'):
            row.signed_up = True
        row.updated_at = now
        db.session.commit()
    except Exception:
        db.session.rollback()


def _plan_stats(since, excluded=frozenset()):
    rows = PlanStat.query.filter(PlanStat.day >= since).all()
    agg = {}
    for r in rows:
        if r.user_id in excluded:
            continue
        a = agg.setdefault(r.event, {'total': 0, 'people': set()})
        a['total'] += r.count or 0
        if r.user_id:
            a['people'].add(r.user_id)

    def line(e, label):
        a = agg.get(e, {'total': 0, 'people': set()})
        return {'event': e, 'label': label, 'total': a['total'], 'people': len(a['people'])}
    # Most people do this signed out, so funnel rates use visits (the page
    # counts each step once per visit), not signed-in people.
    started = agg.get('start', {}).get('total', 0)
    plans = YearPlan.query.filter(YearPlan.updated_at >= datetime.strptime(since, '%Y-%m-%d'),
                                  ~YearPlan.user_id.in_(excluded or [0])).count()
    return {
        'funnel': [line(e, l) for e, l in PLAN_FUNNEL],
        'extra': [line(e, l) for e, l in PLAN_EXTRA],
        'started': started,
        'plans_saved': plans,
        'plans_total': YearPlan.query.filter(~YearPlan.user_id.in_(excluded or [0])).count(),
        'runs': _plan_runs(since, excluded=excluded),
    }


def _plan_runs(since, limit=100, excluded=frozenset()):
    labels = dict(PLAN_FUNNEL)
    rows = (PlanRun.query.filter(PlanRun.started_at >= datetime.strptime(since, '%Y-%m-%d'))
            .order_by(PlanRun.started_at.desc()).limit(limit).all())
    rows = [r for r in rows if not (r.user_id and r.user_id in excluded)]
    return [{'name': r.name or '—', 'furthest': labels.get(r.furthest, '—'),
             'step': r.furthest_rank or 0, 'of': len(PLAN_FUNNEL) - 1,
             'finished': r.finished, 'emailed': r.emailed, 'signed_up': r.signed_up,
             'signed_in': bool(r.user_id),
             'started': r.started_at.isoformat() + 'Z' if r.started_at else None,
             'last_seen': r.updated_at.isoformat() + 'Z' if r.updated_at else None} for r in rows]


@app.route('/api/admin/usage', methods=['GET'])
@limiter.limit('30 per minute')
def admin_usage():
    if not _admin_ok():
        return jsonify({'error': 'Invalid admin key'}), 403
    try:
        days = max(1, min(365, int(request.args.get('days') or 30)))
    except ValueError:
        days = 30
    now = datetime.utcnow()
    since = (now - timedelta(days=days - 1)).strftime('%Y-%m-%d')
    week = (now - timedelta(days=6)).strftime('%Y-%m-%d')
    coach_names = {'assistant': 'Task Assistant'}
    try:
        coach_names.update({cid: c.get('name', cid) for cid, c in _coaching_module().COACHES.items()})
    except Exception:
        pass

    all_users = User.query.order_by(User.created_at.desc()).all()
    excluded = frozenset(u.id for u in all_users if u.exclude_from_stats)
    users = [u for u in all_users if u.id not in excluded]      # what the totals count
    counts = [c for c in UsageCount.query.filter(UsageCount.day >= since).all() if c.user_id not in excluded]
    per_user = {}
    modules = {}
    daily = {}
    for c in counts:
        u = per_user.setdefault(c.user_id, {'messages': 0, 'voice_turns': 0, 'active_days': 0,
                                            'last_active': None, 'modules': {}})
        if c.feature == 'active':
            u['active_days'] += 1
            u['last_active'] = max(u['last_active'] or '', c.day)
            daily.setdefault(c.day, {'active': 0, 'messages': 0})['active'] += 1
        elif c.feature == 'voice_mode':
            u['voice_turns'] += c.count
        else:
            mod = c.feature.split(':', 1)[1] if c.feature.startswith('coach:') else c.feature
            u['messages'] += c.count
            u['modules'][mod] = u['modules'].get(mod, 0) + c.count
            m = modules.setdefault(mod, {'id': mod, 'name': coach_names.get(mod, mod),
                                         'messages': 0, 'users': set(), 'messages_7d': 0})
            m['messages'] += c.count
            m['users'].add(c.user_id)
            if c.day >= week:
                m['messages_7d'] += c.count
            daily.setdefault(c.day, {'active': 0, 'messages': 0})['messages'] += c.count

    # Voice audio heard (VoiceMinutes periods are weeks or days, so count by
    # whole rows whose period falls in range: close enough for testing).
    voice_rows = VoiceMinutes.query.all()
    voice = {'studio_minutes': 0.0, 'standard_minutes': 0.0, 'users': set()}
    voice_by_user = {}
    since_week = (now - timedelta(days=days)).strftime('%G-W%V')
    for v in voice_rows:
        if v.user_id in excluded:
            continue
        in_range = v.period >= (since_week if v.kind == 'studio' else since)
        if not in_range:
            continue
        mins = (v.seconds or 0) / 60
        voice[f'{v.kind}_minutes'] = voice.get(f'{v.kind}_minutes', 0) + mins
        voice['users'].add(v.user_id)
        voice_by_user[v.user_id] = voice_by_user.get(v.user_id, 0) + mins

    tiers = {}
    for u in users:
        tiers[u.tier] = tiers.get(u.tier, 0) + 1
    active_7d = {uid for uid, u in per_user.items() if (u['last_active'] or '') >= week}

    def iso(d):
        return d.isoformat() + 'Z' if d else None

    return jsonify({
        'days': days,
        'generated_at': iso(now),
        'tracking_note': 'Coach and activity counts start from when the admin panel was installed.',
        'summary': {
            'users': len(users),
            'new_7d': sum(1 for u in users if u.created_at and u.created_at >= now - timedelta(days=7)),
            'active_7d': len(active_7d),
            'tiers': tiers,
            'on_pass': sum(1 for u in users if u.premium_until),
            'messages': sum(m['messages'] for m in modules.values()),
        },
        'modules': sorted(({**m, 'users': len(m['users'])} for m in modules.values()),
                          key=lambda m: -m['messages']),
        'voice': {'studio_minutes': round(voice.get('studio_minutes', 0), 1),
                  'standard_minutes': round(voice.get('standard_minutes', 0), 1),
                  'users': len(voice['users']),
                  'voice_mode_turns': sum(u['voice_turns'] for u in per_user.values())},
        'daily': [{'day': d, **v} for d, v in sorted(daily.items())],
        'plan': _plan_stats(since, excluded),
        'site': _site_stats(since, users),
        'users': [{
            'id': u.id, 'email': u.email, 'name': u.name, 'tier': u.tier,
            'paying': bool(u.stripe_subscription_id),
            'premium_until': iso(u.premium_until),
            'trial_emails': (None if u.trial_started_at is None else
                             {'sent': min(u.trial_step or 0, 11), 'of': 11,
                              'off': bool(u.trial_emails_off)}),
            'joined': iso(u.created_at), 'verified': bool(u.email_verified),
            'source': u.signup_source or '',
            'card_trial_ends': iso(u.card_trial_ends) if u.card_trial_ends else None,
            'not_counted': bool(u.exclude_from_stats),
            'last_active': per_user.get(u.id, {}).get('last_active'),
            'active_days': per_user.get(u.id, {}).get('active_days', 0),
            'messages': per_user.get(u.id, {}).get('messages', 0),
            'voice_turns': per_user.get(u.id, {}).get('voice_turns', 0),
            'voice_minutes': round(voice_by_user.get(u.id, 0), 1),
            'modules': per_user.get(u.id, {}).get('modules', {}),
            'tasks': Task.query.filter_by(user_id=u.id).count(),
            'done': DoneTask.query.filter_by(user_id=u.id).count(),
        } for u in all_users],
    })


@app.route('/api/admin/premium-pass', methods=['POST', 'DELETE'])
@limiter.limit('30 per minute')
def admin_premium_pass():
    """POST {email, days=10}: Premium for that many days (adds to a pass
    already running). DELETE {email}: end the pass now."""
    if not _admin_ok():
        return jsonify({'error': 'Invalid admin key'}), 403
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({'error': f'No account with email: {email}'}), 404
    if request.method == 'DELETE':
        if user.premium_until:
            if user.tier == 'premium':
                user.tier = user.pass_prev_tier or 'free'
            user.premium_until = None
            user.pass_prev_tier = None
            db.session.commit()
        return jsonify({'ok': True, 'email': user.email, 'tier': user.tier, 'premium_until': None})
    try:
        days = max(1, min(90, int(data.get('days') or 10)))
    except (TypeError, ValueError):
        return jsonify({'error': 'days must be a number'}), 400
    if not _start_premium_pass(user, days):
        return jsonify({'error': f'{user.email} already has Premium (paid or permanent).'}), 409
    db.session.commit()
    return jsonify({'ok': True, 'email': user.email, 'tier': user.tier,
                    'premium_until': user.premium_until.isoformat() + 'Z'})


def _invite_dict(inv):
    user = User.query.filter_by(email=inv.email).first()
    if inv.claimed_at:
        status = 'active' if (user and user.premium_until and user.premium_until > datetime.utcnow()) else 'ended'
    else:
        status = 'waiting'
    iso = lambda d: d.isoformat() + 'Z' if d else None
    return {'email': inv.email, 'days': inv.days, 'status': status,
            'has_account': bool(user), 'added_at': iso(inv.created_at),
            'started_at': iso(inv.claimed_at),
            'premium_until': iso(user.premium_until) if user else None}


@app.route('/api/admin/testers', methods=['GET', 'POST', 'DELETE'])
@limiter.limit('60 per minute')
def admin_testers():
    """The tester list. POST {email, days=10} adds someone: their Premium pass
    starts the first time they sign up or sign in. DELETE {email} takes them
    off the list (a pass already running keeps going; end it from Users)."""
    if not _admin_ok():
        return jsonify({'error': 'Invalid admin key'}), 403
    if request.method == 'GET':
        invites = TesterInvite.query.order_by(TesterInvite.created_at.desc()).all()
        return jsonify({'testers': [_invite_dict(i) for i in invites]})
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    if not email or '@' not in email or len(email) > 255:
        return jsonify({'error': 'Enter a valid email'}), 400
    if request.method == 'DELETE':
        inv = TesterInvite.query.filter_by(email=email).first()
        if inv:
            db.session.delete(inv)
            db.session.commit()
        return jsonify({'ok': True})
    try:
        days = max(1, min(90, int(data.get('days') or 10)))
    except (TypeError, ValueError):
        return jsonify({'error': 'days must be a number'}), 400
    inv = TesterInvite.query.filter_by(email=email).first()
    if inv and inv.claimed_at:
        return jsonify({'error': f'{email} already used their tester pass. Use +10 days in Users to extend it.'}), 409
    if inv:
        inv.days = days
    else:
        inv = TesterInvite(email=email, days=days)
        db.session.add(inv)
    db.session.commit()
    return jsonify({'ok': True, 'tester': _invite_dict(inv)})


# === Admin endpoint (no Stripe required) ===
@app.route('/api/admin/set-tier', methods=['POST'])
def admin_set_tier():
    admin_key = os.getenv('ADMIN_SECRET_KEY')
    if not admin_key:
        return jsonify({'error': 'Admin access not configured'}), 403

    data = request.json or {}
    if data.get('admin_key') != admin_key:
        return jsonify({'error': 'Invalid admin key'}), 403

    email = data.get('email', '').strip().lower()
    tier = data.get('tier', 'premium')
    if tier not in TIERS:
        return jsonify({'error': f'Invalid tier. Choose: {list(TIERS.keys())}'}), 400

    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({'error': f'No user found with email: {email}'}), 404

    user.tier = tier
    db.session.commit()
    return jsonify({'ok': True, 'email': user.email, 'tier': user.tier})


# === Calendar OAuth & Sync Endpoints (premium) ===

@app.route('/api/calendar/auth/<provider>', methods=['POST'])
@jwt_required()
def calendar_auth_start(provider):
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium subscription required'}), 403
    if provider not in ('google', 'microsoft'):
        return jsonify({'error': 'Provider must be google or microsoft'}), 400

    # Without these the login link is built with no client_id and the user lands
    # on the provider's own error page (Microsoft: AADSTS900144), which says
    # nothing about what to fix. Say it here, naming the setting.
    prefix = provider.upper()
    missing = [name for name in (f'{prefix}_CLIENT_ID', f'{prefix}_CLIENT_SECRET')
               if not (os.getenv(name) or '').strip()]
    if missing:
        label = 'Google' if provider == 'google' else 'Microsoft'
        return jsonify({
            'error': f'{label} calendar sync isn\'t set up on this server yet: '
                     f'{" and ".join(missing)} {"is" if len(missing) == 1 else "are"} not set.',
            'not_configured': True,
        }), 503

    redirect_uri = _calendar_redirect_uri(provider)
    state = _make_signed_token(str(user_id), 'cal-oauth-state')

    if provider == 'google':
        from google_auth_oauthlib.flow import Flow
        client_config = {
            'web': {
                'client_id': os.getenv('GOOGLE_CLIENT_ID', ''),
                'client_secret': os.getenv('GOOGLE_CLIENT_SECRET', ''),
                'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
                'token_uri': 'https://oauth2.googleapis.com/token',
                'redirect_uris': [redirect_uri],
            }
        }
        flow = Flow.from_client_config(
            client_config,
            scopes=['https://www.googleapis.com/auth/calendar.events'],
            redirect_uri=redirect_uri,
        )
        auth_url, _ = flow.authorization_url(
            access_type='offline',
            include_granted_scopes='true',
            prompt='consent',
            state=state,
        )
        return jsonify({'url': auth_url})

    import msal
    authority = 'https://login.microsoftonline.com/common'
    app_ms = msal.ConfidentialClientApplication(
        os.getenv('MICROSOFT_CLIENT_ID', ''),
        authority=authority,
        client_credential=os.getenv('MICROSOFT_CLIENT_SECRET', ''),
    )
    auth_url = app_ms.get_authorization_request_url(
        # Not 'offline_access': msal adds it (and openid/profile) itself and raises
        # ValueError if it's passed in. The refresh token still comes back.
        scopes=['https://graph.microsoft.com/Calendars.ReadWrite'],
        redirect_uri=redirect_uri,
        state=state,
    )
    return jsonify({'url': auth_url})


@app.route('/api/calendar/callback/<provider>', methods=['GET'])
def calendar_auth_callback(provider):
    frontend_url = _frontend_url()
    error_redirect = f"{frontend_url}/app#calendar-connected?error=1"

    code = request.args.get('code')
    state = request.args.get('state', '')

    if not code:
        err = request.args.get('error_description') or request.args.get('error')
        if err:
            _note_calendar_error(provider, err)
        return redirect(error_redirect)

    try:
        user_id_str = _load_signed_token(state, 'cal-oauth-state', max_age=600)
        user_id = int(user_id_str)
    except Exception:
        return redirect(error_redirect)

    user = db.session.get(User, user_id)
    if not user:
        return redirect(error_redirect)

    redirect_uri = _calendar_redirect_uri(provider)

    # Allow insecure transport in dev (Google rejects http:// otherwise)
    if not redirect_uri.startswith('https://'):
        os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

    try:
        if provider == 'google':
            from google_auth_oauthlib.flow import Flow
            client_config = {
                'web': {
                    'client_id': os.getenv('GOOGLE_CLIENT_ID', ''),
                    'client_secret': os.getenv('GOOGLE_CLIENT_SECRET', ''),
                    'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
                    'token_uri': 'https://oauth2.googleapis.com/token',
                    'redirect_uris': [redirect_uri],
                }
            }
            flow = Flow.from_client_config(
                client_config,
                scopes=['https://www.googleapis.com/auth/calendar.events'],
                redirect_uri=redirect_uri,
            )
            flow.fetch_token(code=code)
            creds = flow.credentials
            conn = CalendarConnection.query.filter_by(user_id=user_id, provider='google').first()
            if not conn:
                conn = CalendarConnection(user_id=user_id, provider='google')
                db.session.add(conn)
            conn.access_token = creds.token
            conn.refresh_token = creds.refresh_token or getattr(conn, 'refresh_token', None) or ''
            conn.expires_at = creds.expiry

        elif provider == 'microsoft':
            import msal
            authority = 'https://login.microsoftonline.com/common'
            app_ms = msal.ConfidentialClientApplication(
                os.getenv('MICROSOFT_CLIENT_ID', ''),
                authority=authority,
                client_credential=os.getenv('MICROSOFT_CLIENT_SECRET', ''),
            )
            result = app_ms.acquire_token_by_authorization_code(
                code=code,
                # Not 'offline_access': msal adds it (and openid/profile) itself and raises
                # ValueError if it's passed in. The refresh token still comes back.
                scopes=['https://graph.microsoft.com/Calendars.ReadWrite'],
                redirect_uri=redirect_uri,
            )
            if 'access_token' not in result:
                app.logger.error('MS token exchange failed: %s', result.get('error_description'))
                _note_calendar_error(provider, result.get('error_description') or result.get('error') or 'token exchange failed')
                return redirect(error_redirect)
            conn = CalendarConnection.query.filter_by(user_id=user_id, provider='microsoft').first()
            if not conn:
                conn = CalendarConnection(user_id=user_id, provider='microsoft')
                db.session.add(conn)
            conn.access_token = result['access_token']
            conn.refresh_token = result.get('refresh_token', conn.refresh_token if conn.id else '')
            conn.expires_at = datetime.utcnow() + timedelta(seconds=result.get('expires_in', 3600))
        else:
            return redirect(error_redirect)

        db.session.commit()
        return redirect(f"{frontend_url}/app#calendar-connected?provider={provider}")

    except Exception as exc:
        app.logger.error('Calendar auth callback error (%s): %s', provider, exc)
        _note_calendar_error(provider, str(exc))
        return redirect(error_redirect)


@app.route('/api/calendar/connections', methods=['GET'])
@jwt_required()
def get_calendar_connections():
    user_id = int(get_jwt_identity())
    connections = CalendarConnection.query.filter_by(user_id=user_id).all()
    return jsonify([c.to_dict() for c in connections])


@app.route('/api/calendar/push', methods=['POST'])
@jwt_required()
def calendar_push():
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium subscription required'}), 403

    connections = CalendarConnection.query.filter_by(user_id=user_id).all()
    if not connections:
        return jsonify({'error': 'No calendar connected', 'no_connection': True}), 400

    data = request.json or {}
    timezone = data.get('timezone', 'UTC')
    task_ids = data.get('task_ids')

    q = Task.query.filter_by(user_id=user_id).filter(
        Task.scheduled_date.isnot(None),
        Task.scheduled_time.isnot(None),
    )
    if task_ids:
        q = q.filter(Task.id.in_(task_ids))
    tasks_to_sync = q.all()

    result = _sync_tasks(tasks_to_sync, connections, timezone, reconcile=True,
                         push_to=lambda conn, task: True)
    # Events of deleted tasks: a manual sync always tidies them up.
    result['removed'] += _clear_orphans(user_id, connections, result['errors'])
    db.session.commit()
    return jsonify({**result, 'tasks': [t.to_dict() for t in tasks_to_sync]})


def _delete_event(task, conn):
    """Remove a task's event from one calendar and forget the link."""
    id_field, slot_field = _CAL[conn.provider][:2]
    (_google_delete_id if conn.provider == 'google' else _ms_delete_id)(conn, getattr(task, id_field))
    setattr(task, id_field, None)
    setattr(task, slot_field, None)


def _sync_tasks(tasks, connections, timezone, reconcile, push_to):
    """Send tasks to the connected calendars.

    reconcile: first take any move/deletion made in the calendar since the
    last sync (manual Sync). Auto-sync skips it: it runs because of an app
    edit made seconds ago, which is the newer intent.
    push_to(conn, task): whether this run should send the task to conn, on
    top of the calendar's own preferences (hats, sending on/off).
    Returns {'pushed', 'removed', 'errors'}."""
    tz = calendar_sync.tz_of(timezone)
    for conn in connections:
        conn._tz_name = timezone
    pushed = removed = 0
    errors = []
    for task in tasks:
        if reconcile:
            for conn in connections:
                if conn.provider not in _CAL or not conn.prefs_dict()['follow_changes']:
                    continue
                id_field, _slot, _list, get_fn, _busy, slot_fn = _CAL[conn.provider]
                event_id = getattr(task, id_field)
                if not event_id:
                    continue
                try:
                    ev_slot = slot_fn(get_fn(conn, event_id), tz)
                except _EventGone:
                    ev_slot = None
                except Exception:
                    continue                # the push below updates or recreates it
                _apply_calendar_change(task, conn.provider, ev_slot, connections)
        if not (task.scheduled_date and task.scheduled_time):
            continue                        # deleted in the calendar: now unscheduled
        for conn in connections:
            if conn.provider not in _CAL:
                continue
            id_field, slot_field = _CAL[conn.provider][:2]
            if not calendar_prefs.sends(conn.prefs_dict(), task):
                # Not sent here (any more): take back an event we put there before.
                if getattr(task, id_field):
                    try:
                        _delete_event(task, conn)
                        removed += 1
                    except Exception as exc:
                        errors.append({'task_id': task.id, 'provider': conn.provider, 'error': str(exc)})
                continue
            if not push_to(conn, task):
                continue
            try:
                push = _google_push if conn.provider == 'google' else _ms_push
                setattr(task, id_field, push(task, conn, timezone))
                setattr(task, slot_field, _task_slot(task))
                pushed += 1
            except Exception as exc:
                errors.append({'task_id': task.id, 'provider': conn.provider, 'error': str(exc)})
    return {'pushed': pushed, 'removed': removed, 'errors': errors}


def _clear_orphans(user_id, connections, errors):
    """Remove events whose tasks were deleted, from each given calendar.
    Ones that fail stay recorded and are tried again next time."""
    removed = 0
    for conn in connections:
        if conn.provider not in _CAL:
            continue
        for orphan in CalendarOrphan.query.filter_by(user_id=user_id, provider=conn.provider).all():
            try:
                (_google_delete_id if conn.provider == 'google' else _ms_delete_id)(conn, orphan.event_id)
                db.session.delete(orphan)
                removed += 1
            except Exception as exc:
                errors.append({'provider': conn.provider, 'error': str(exc)[:300]})
    return removed


@app.route('/api/calendar/auto', methods=['POST'])
@jwt_required()
@limiter.limit('60 per minute')
def calendar_auto():
    """Automatic sync, sent by the app a moment after tasks change.

    Body: {add: [task ids put on the timebox], change: [ids whose time,
    length or name changed], remove: [ids taken off the timebox], timezone}.
    Each calendar only gets the kinds of change its preferences let sync
    automatically (calendar_prefs.auto). Events of deleted tasks are cleared
    too, where removals sync automatically. Returns the updated tasks."""
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium subscription required'}), 403
    connections = [c for c in CalendarConnection.query.filter_by(user_id=user_id).all()
                   if c.provider in _CAL]
    data = request.json or {}
    timezone = data.get('timezone') or 'UTC'

    def ids(key):
        raw = data.get(key) or []
        return {i for i in raw if isinstance(i, int) and not isinstance(i, bool)} if isinstance(raw, list) else set()
    add_ids, change_ids, remove_ids = ids('add'), ids('change'), ids('remove')

    touched = add_ids | change_ids | remove_ids
    tasks = (Task.query.filter(Task.user_id == user_id, Task.id.in_(touched)).all()
             if touched else [])
    by_kind = {t.id: ('add' if t.id in add_ids else 'change') for t in tasks}

    to_send = [t for t in tasks if t.id in add_ids | change_ids]
    result = _sync_tasks(
        to_send, connections, timezone, reconcile=False,
        push_to=lambda conn, task: calendar_prefs.auto(conn.prefs_dict(), by_kind[task.id]))

    for task in tasks:
        if task.id not in remove_ids or (task.scheduled_date and task.scheduled_time):
            continue
        for conn in connections:
            if not calendar_prefs.auto(conn.prefs_dict(), 'remove'):
                continue
            if getattr(task, _CAL[conn.provider][0]):
                try:
                    _delete_event(task, conn)
                    result['removed'] += 1
                except Exception as exc:
                    result['errors'].append({'task_id': task.id, 'provider': conn.provider,
                                             'error': str(exc)})

    result['removed'] += _clear_orphans(
        user_id, [c for c in connections if calendar_prefs.auto(c.prefs_dict(), 'remove')],
        result['errors'])
    db.session.commit()
    return jsonify({**result, 'tasks': [t.to_dict() for t in tasks]})


@app.route('/api/calendar/prefs/<provider>', methods=['PUT'])
@jwt_required()
def calendar_set_prefs(provider):
    """Change what syncs with one connected calendar. Body: any of the
    settings in calendar_prefs.DEFAULTS. Returns the connection with its full
    preferences. Events already sent that no longer qualify are removed at
    the next sync, not here, so saving stays instant."""
    user_id = int(get_jwt_identity())
    conn = CalendarConnection.query.filter_by(user_id=user_id, provider=provider).first()
    if not conn:
        return jsonify({'error': 'That calendar is not connected'}), 404
    prefs, error = calendar_prefs.validate(conn.prefs_dict(), request.json)
    if error:
        return jsonify({'error': error}), 400
    if prefs['hat_ids'] is not None:
        own = {h.id for h in Hat.query.filter_by(user_id=user_id).all()}
        if not set(prefs['hat_ids']) <= own:
            return jsonify({'error': 'Unknown hat'}), 400
    conn.prefs = calendar_prefs.dump(prefs)
    if not prefs['read_meetings']:
        # Stop keeping anything read from this calendar straight away.
        CalendarBusy.query.filter_by(user_id=user_id, provider=provider).delete(
            synchronize_session=False)
    db.session.commit()
    return jsonify(conn.to_dict())


@app.route('/api/calendar/meeting', methods=['PUT'])
@jwt_required()
@limiter.limit('30 per minute')
def calendar_edit_meeting():
    """Change one of the user's own meetings from the timebox, after they
    confirmed it in the app.

    Body: {provider, event_id, from: {date, start, end}, to: {date, start,
    end}, title (optional), notify_guests (bool), timezone}. `from` is what
    the app showed; if the meeting has changed in the calendar since, nothing
    is changed (409), so an edit never overwrites one made elsewhere.
    Google Calendar only."""
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium subscription required'}), 403
    data = request.json or {}
    provider = data.get('provider')
    if provider != 'google':
        return jsonify({'error': 'Meetings can only be edited in Google Calendar for now.'}), 400
    conn = CalendarConnection.query.filter_by(user_id=user_id, provider=provider).first()
    if not conn:
        return jsonify({'error': 'Google Calendar is not connected'}), 400
    if not conn.prefs_dict()['edit_meetings']:
        return jsonify({'error': 'Editing meetings is switched off. Turn on '
                                 '"Edit meetings from the timebox" under What syncs.'}), 403

    event_id = str(data.get('event_id') or '')
    before, after = data.get('from') or {}, data.get('to') or {}
    tz_name = data.get('timezone') or 'UTC'
    tz = calendar_sync.tz_of(tz_name)
    try:
        new_start = datetime.strptime(f"{after['date']} {after['start']}", '%Y-%m-%d %H:%M')
        if after['end'] == '24:00':
            new_end = datetime.strptime(after['date'], '%Y-%m-%d') + timedelta(days=1)
        else:
            new_end = datetime.strptime(f"{after['date']} {after['end']}", '%Y-%m-%d %H:%M')
    except (KeyError, TypeError, ValueError):
        return jsonify({'error': 'Give the new date, start and end as YYYY-MM-DD and HH:MM.'}), 400
    if new_end <= new_start:
        return jsonify({'error': 'The meeting has to end after it starts.'}), 400
    title = data.get('title')
    if title is not None:
        title = str(title).strip()[:300]
        if not title:
            return jsonify({'error': 'The meeting needs a name.'}), 400

    cached = CalendarBusy.query.filter_by(user_id=user_id, provider=provider,
                                          event_id=event_id).first()
    if not cached or not cached.editable:
        return jsonify({'error': 'That meeting can\'t be changed from here: only meetings '
                                 'you organise (or may edit) in Google Calendar can be.'}), 403

    # Check the meeting is still as the user saw it.
    try:
        get_fn = _CAL[provider][3]
        live = calendar_sync.google_busy(get_fn(conn, event_id), tz)
    except _EventGone:
        return jsonify({'error': 'That meeting no longer exists in Google Calendar.',
                        'stale': True}), 409
    except Exception as exc:
        _note_calendar_error(provider, str(exc))
        return jsonify({'error': f'Could not reach Google Calendar: {str(exc)[:200]}'}), 502
    if not live or not live.get('can_modify'):
        return jsonify({'error': 'That meeting can\'t be changed any more.', 'stale': True}), 409
    segs = calendar_sync.day_segments(live)
    if (len(segs) != 1 or segs[0]['date'] != before.get('date')
            or segs[0]['start'] != before.get('start') or segs[0]['end'] != before.get('end')):
        return jsonify({'error': 'This meeting was changed in Google Calendar since you '
                                 'loaded it. It has been refreshed: have another look.',
                        'stale': True}), 409

    body = {'start': {'dateTime': new_start.strftime('%Y-%m-%dT%H:%M:%S'), 'timeZone': tz_name},
            'end': {'dateTime': new_end.strftime('%Y-%m-%dT%H:%M:%S'), 'timeZone': tz_name}}
    if title is not None:
        body['summary'] = title
    try:
        _google_patch(conn, event_id, body, notify=bool(data.get('notify_guests')))
    except Exception as exc:
        _note_calendar_error(provider, str(exc))
        return jsonify({'error': f'Google Calendar refused the change: {str(exc)[:200]}'}), 502

    # Update what the app shows straight away; the next read confirms it.
    CalendarBusy.query.filter_by(user_id=user_id, provider=provider,
                                 event_id=event_id).delete(synchronize_session=False)
    end_label = '24:00' if new_end.date() > new_start.date() else new_end.strftime('%H:%M')
    row = CalendarBusy(user_id=user_id, provider=provider, event_id=event_id,
                       date=new_start.strftime('%Y-%m-%d'), start=new_start.strftime('%H:%M'),
                       end=end_label, title=title if title is not None else cached.title,
                       editable=True, has_guests=cached.has_guests, recurring=cached.recurring)
    db.session.add(row)
    db.session.commit()
    return jsonify({'event': row.to_dict()})


@app.route('/api/calendar/pull', methods=['POST'])
@jwt_required()
@limiter.limit('30 per minute')
def calendar_pull():
    """Read connected calendars for a window of days.

    Body: {start: 'YYYY-MM-DD', end: 'YYYY-MM-DD' (inclusive), timezone}.
    Returns the busy time found (meetings etc., not the app's own task
    events), plus any tasks whose event the user moved or deleted in their
    calendar, already updated here."""
    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.tier != 'premium':
        return jsonify({'error': 'Premium subscription required'}), 403
    if not CalendarConnection.query.filter_by(user_id=user_id).first():
        return jsonify({'error': 'No calendar connected', 'no_connection': True}), 400

    data = request.json or {}
    try:
        busy, changed, errors = _pull_calendars(
            user_id, data.get('start') or '', data.get('end') or '',
            data.get('timezone') or 'UTC')
    except ValueError as exc:
        return jsonify({'error': f'Bad date range: {exc}'}), 400
    return jsonify({'events': busy, 'tasks': [t.to_dict() for t in changed],
                    'errors': errors})


@app.route('/api/calendar/disconnect/<provider>', methods=['DELETE'])
@jwt_required()
def calendar_disconnect(provider):
    user_id = int(get_jwt_identity())
    conn = CalendarConnection.query.filter_by(user_id=user_id, provider=provider).first()
    if not conn:
        return jsonify({'error': 'Not connected'}), 404

    if provider == 'google':
        Task.query.filter_by(user_id=user_id).filter(
            Task.gcal_event_id.isnot(None)
        ).update({'gcal_event_id': None, 'gcal_synced_slot': None})
    elif provider == 'microsoft':
        Task.query.filter_by(user_id=user_id).filter(
            Task.ms_event_id.isnot(None)
        ).update({'ms_event_id': None, 'ms_synced_slot': None})
    # Forget what we read from that calendar, and events we can no longer reach.
    CalendarBusy.query.filter_by(user_id=user_id, provider=provider).delete(synchronize_session=False)
    CalendarOrphan.query.filter_by(user_id=user_id, provider=provider).delete(synchronize_session=False)

    db.session.delete(conn)
    db.session.commit()
    return jsonify({'message': f'Disconnected {provider}'})


@app.route('/api/calendar/event/<int:task_id>', methods=['DELETE'])
@jwt_required()
def calendar_delete_event(task_id):
    user_id = int(get_jwt_identity())
    task = Task.query.filter_by(id=task_id, user_id=user_id).first()
    if not task:
        return jsonify({'error': 'Task not found'}), 404

    connections = CalendarConnection.query.filter_by(user_id=user_id).all()
    for conn in connections:
        try:
            if conn.provider == 'google' and task.gcal_event_id:
                _google_delete(task, conn)
            elif conn.provider == 'microsoft' and task.ms_event_id:
                _ms_delete(task, conn)
        except Exception:
            pass

    db.session.commit()
    return jsonify({'task': task.to_dict()})


# === AI Chat Endpoints ===

def _chat_module():
    """The ai_chat module, imported the same guarded way as _chat_service.

    Defined here rather than inline so /api/health can read the key
    diagnostics without duplicating the import dance.
    """
    try:
        import ai_chat as _mod
    except ImportError:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            'ai_chat', os.path.join(BASE_DIR, 'ai_chat.py')
        )
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
    return _mod


def _chat_service():
    """Build a TaskChatService bound to this app's models/helpers, or None if the
    feature isn't configured (missing SDK or ANTHROPIC_API_KEY)."""
    try:
        from ai_chat import TaskChatService, chat_available
    except ImportError:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            'ai_chat', os.path.join(BASE_DIR, 'ai_chat.py')
        )
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        TaskChatService, chat_available = _mod.TaskChatService, _mod.chat_available
    if not chat_available():
        return None
    return TaskChatService(db, Task, Hat, ChatUndo, check_task_limit,
                           CoachMemory=CoachMemory, ChatThread=ChatThread,
                           Goal=Goal, GoalMilestone=GoalMilestone,
                           CalendarBusy=CalendarBusy,
                           complete_task=_complete_task_by_id,
                           uncomplete_task=_uncomplete_task)


def _ai_error_text(e):
    """What to tell someone when an AI turn fails. The details go to the log."""
    status = getattr(e, 'status_code', None)
    if status in (401, 403):
        return "The AI is switched off just now: the server's AI key was refused. Your tasks are safe."
    if status == 400 and 'credit balance' in str(e).lower():
        return 'The AI is switched off just now: its account is out of credit. Your tasks are safe.'
    if status in (408, 429) or (status or 0) >= 500 or 'timeout' in type(e).__name__.lower() \
            or type(e).__name__ == 'APIConnectionError':
        return 'The AI is very busy just now. Please try again in a minute.'
    return "The AI couldn't answer that just now. Please try again."


@app.route('/api/chat', methods=['POST'])
@jwt_required()
@limiter.limit('30 per minute')
def ai_chat():
    service = _chat_service()
    if service is None:
        return jsonify({'error': 'AI chat is not configured on this server.',
                        'unavailable': True}), 503

    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = _body()
    message = _text(data.get('message'))
    if not message:
        return jsonify({'error': 'Message is required'}), 400
    hat_id = _id(data.get('hat_id'))
    history = data.get('history') if isinstance(data.get('history'), list) else []

    try:
        # Strictly True, not truthy: the string "false" must not turn it on.
        incognito = data.get('incognito') is True
        result = service.run(user, hat_id, message, history,
                             tz_name=data.get('timezone'), incognito=incognito,
                             voice=data.get('voice') is True)
        # Incognito turns aren't saved, so they never resume and never appear
        # in another coach's view of the user's conversations.
        _record_usage(user_id, 'assistant', voice=data.get('voice') is True)
        if not incognito:
            append_chat_thread(user_id, 'assistant', [
                {'role': 'user', 'content': message},
                {'role': 'assistant', 'content': result['reply'],
                 'actions': result.get('actions') or [],
                 'undo_token': result.get('undo_token') if result.get('undo_available') else None},
            ])
        result['incognito'] = incognito
        return jsonify(result)
    except Exception as e:
        db.session.rollback()
        app.logger.exception('AI chat failed')
        return jsonify({'error': _ai_error_text(e)}), 500


@app.route('/api/chat/undo', methods=['POST'])
@jwt_required()
def ai_chat_undo():
    service = _chat_service()
    if service is None:
        return jsonify({'error': 'AI chat is not configured on this server.',
                        'unavailable': True}), 503

    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = request.json or {}
    undo_token = data.get('undo_token')
    try:
        result = service.undo(user, undo_token)
        return jsonify(result)
    except Exception:
        db.session.rollback()
        app.logger.exception('AI chat undo failed')
        return jsonify({'error': "Couldn't undo that. Please try again."}), 500


# === AI Coaching Hub Endpoints ===

def _coaching_module():
    """The coaching module, imported the same guarded way as _coaching_service."""
    try:
        import coaching as _mod
    except ImportError:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location('coaching', os.path.join(BASE_DIR, 'coaching.py'))
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
    return _mod


def _coaching_service():
    """Build a CoachingService bound to this app's models/helpers, or None if the
    feature isn't configured (missing SDK or ANTHROPIC_API_KEY)."""
    try:
        from coaching import CoachingService, coaching_available
    except ImportError:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            'coaching', os.path.join(BASE_DIR, 'coaching.py')
        )
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        CoachingService, coaching_available = _mod.CoachingService, _mod.coaching_available
    if not coaching_available():
        return None
    return CoachingService(db, Task, Hat, check_task_limit,
                           CoachMemory=CoachMemory, ChatUndo=ChatUndo,
                           Goal=Goal, GoalMilestone=GoalMilestone,
                           ChatThread=ChatThread, CalendarBusy=CalendarBusy,
                           complete_task=_complete_task_by_id,
                           uncomplete_task=_uncomplete_task)


@app.route('/api/coach', methods=['POST'])
@jwt_required()
@limiter.limit('30 per minute')
def ai_coach():
    service = _coaching_service()
    if service is None:
        return jsonify({'error': 'AI coaching is not configured on this server.',
                        'unavailable': True}), 503

    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = _body()
    coach_id = _text(data.get('coach_id'))
    message = _text(data.get('message'))
    if not coach_id:
        return jsonify({'error': 'coach_id is required'}), 400
    if not message:
        return jsonify({'error': 'Message is required'}), 400
    hat_id = _id(data.get('hat_id'))
    history = data.get('history') if isinstance(data.get('history'), list) else []

    try:
        # Strictly True, not truthy: the string "false" must not turn it on.
        incognito = data.get('incognito') is True
        result = service.run(user, coach_id, message, history, hat_id,
                             tz_name=data.get('timezone'), incognito=incognito,
                             voice=data.get('voice') is True,
                             routine=data.get('routine') if isinstance(data.get('routine'), str) else None)
        # Incognito turns aren't saved, so they never resume and never appear
        # in another coach's view of the user's conversations.
        _record_usage(user_id, f'coach:{coach_id}', voice=data.get('voice') is True)
        if not incognito:
            append_chat_thread(user_id, coach_id, [
                {'role': 'user', 'content': message},
                {'role': 'assistant', 'content': result['reply'],
                 'tasksAdded': result.get('tasks_added') or [],
                 'taskActions': result.get('task_actions') or [],
                 'moduleSuggestions': result.get('module_suggestions') or [],
                 'goalActions': result.get('goal_actions') or []},
            ])
        result['incognito'] = incognito
        return jsonify(result)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        db.session.rollback()
        app.logger.exception('AI coaching failed')
        return jsonify({'error': _ai_error_text(e)}), 500


# === Natural voice (ElevenLabs, Premium) ===

try:
    import natural_voice
    import voice_minutes
except ImportError:  # imported as backend.app (tests)
    from backend import natural_voice
    from backend import voice_minutes


def _voice_plan_row(user_id, create=False):
    row = VoicePlan.query.filter_by(user_id=user_id).first()
    if row is None and create:
        row = VoicePlan(user_id=user_id)
        db.session.add(row)
    return row


def _voice_plan(user):
    """What pays for this person's natural-voice minutes."""
    row = _voice_plan_row(user.id)
    return {
        'premium': user.tier == 'premium',
        'addon': row.addon_tier if row and row.addon_tier in voice_minutes.ADDONS else None,
        'trial_started': row.trial_started_at if row else None,
    }


def _voice_status(user):
    premium = bool(user and user.tier == 'premium')
    plan = _voice_plan(user)
    studio = voice_minutes.studio_remaining(VoiceMinutes, VoiceTopup, user.id, plan=plan)
    left = studio['left_seconds']
    trial = studio['trial']
    return {
        'premium': premium,
        'configured': natural_voice.configured(),
        # Can use it at all: Premium, an add-on, a trial or bought minutes.
        'entitled': studio['has_source'],
        'trial': {
            'can_start': not trial['started'] and natural_voice.configured(),
            'active': trial['active'],
            'minutes': trial['minutes'],
            'days': trial['days'],
            'left_minutes': trial['left_minutes'],
            'ends_at': trial['ends_at'],
            'needs_verified_email': not user.email_verified,
        },
        'addon': studio['addon'],
        'addons': voice_minutes.addons_offer() if stripe.api_key else [],
        'available': (studio['has_source'] and natural_voice.configured()
                      and left >= voice_minutes.MIN_SECONDS_TO_OFFER
                      and not natural_voice.account_paused()),
        'paused': natural_voice.account_paused(),
        'allowance_used_up': left < voice_minutes.MIN_SECONDS_TO_OFFER,
        'studio': studio,
        'topup': {
            'available': bool(voice_minutes.topup_price_id()) and bool(stripe.api_key),
            'minutes': voice_minutes.topup_minutes(),
            'price_label': voice_minutes.topup_price_label(),
        },
        'model': natural_voice.model_id(),
        'missing': [name for name, ok in (('ELEVENLABS_API_KEY', natural_voice.api_key()),
                                          ('ELEVENLABS_VOICES', natural_voice.voices())) if not ok],
        'voices': natural_voice.voices(),
        'last_error_hint': natural_voice.last_error['hint'],
    }


@app.route('/api/voice/status', methods=['GET'])
@jwt_required()
def voice_status():
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    return jsonify(_voice_status(user))


@app.route('/api/voice/speak', methods=['POST'])
@jwt_required()
@limiter.limit('20 per minute')
def voice_speak():
    """Speak one reply in the natural voice. Any refusal tells the app to use
    the device voice instead (`fallback: true`), so speech never just stops."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    plan = _voice_plan(user)
    studio = voice_minutes.studio_remaining(VoiceMinutes, VoiceTopup, user.id, plan=plan)
    if not studio['has_source']:
        return jsonify({'error': 'Natural voice needs a trial, a voice add-on or Premium',
                        'fallback': True}), 403
    if not natural_voice.configured():
        return jsonify({'error': 'Natural voice is not set up on this server', 'fallback': True}), 503

    body = request.json or {}
    text = natural_voice.clean_text(body.get('text') or '')
    chosen_voice = natural_voice.voice_id(body.get('voice'))
    if not text:
        return jsonify({'error': 'Nothing to say'}), 400
    if len(text) > natural_voice.MAX_CHARS_PER_REQUEST:
        return jsonify({'error': 'Too long to read aloud in one go', 'fallback': True}), 413

    if natural_voice.account_paused():
        return jsonify({'error': 'Natural voice is paused right now',
                        'fallback': True, 'reason': natural_voice.last_error['code'],
                        'hint': natural_voice.last_error['hint'], 'paused': True}), 503
    if studio['left_seconds'] < max(voice_minutes.MIN_SECONDS_TO_OFFER,
                                    voice_minutes.estimate_seconds(len(text)) * 0.5):
        return jsonify({'error': "You've used your natural voice minutes",
                        'fallback': True, 'allowance_used_up': True, 'studio': studio}), 402

    try:
        upstream = natural_voice.synthesize(text, voice=chosen_voice)
    except Exception as exc:
        app.logger.exception('Natural voice request failed')
        natural_voice.last_error.update(status=None, code='network', message=str(exc)[:200],
                                        hint="The server couldn't reach ElevenLabs.",
                                        at=datetime.utcnow().isoformat(timespec='seconds') + 'Z')
        return jsonify({'error': 'Natural voice is unavailable right now', 'fallback': True,
                        'reason': 'network'}), 502
    if upstream.status_code != 200:
        detail = ''
        try:
            detail = (upstream.text or '')[:2000]
        except Exception:
            pass
        app.logger.warning('ElevenLabs returned %s: %s', upstream.status_code, detail)
        upstream.close()
        err = natural_voice.note_error(upstream.status_code, detail)
        return jsonify({'error': 'Natural voice is unavailable right now', 'fallback': True,
                        'reason': err['code'], 'hint': err['hint'],
                        'paused': err['code'] in natural_voice.ACCOUNT_WIDE}), 502

    # Characters are what ElevenLabs bills, so record them now; minutes are
    # what the person heard, so record those once the audio has gone out.
    natural_voice.add_usage(db, VoiceUsage, user.id, len(text))
    user_id, chars = user.id, len(text)

    def generate():
        sent = 0
        try:
            for chunk in upstream.iter_content(chunk_size=8192):
                if chunk:
                    sent += len(chunk)
                    yield chunk
        finally:
            upstream.close()
            try:
                voice_minutes.record(db, VoiceMinutes, VoiceTopup, user_id, 'studio',
                                     voice_minutes.seconds_for_bytes(sent), chars, plan=plan)
            except Exception:
                app.logger.exception('Could not record voice minutes')

    # No buffering anywhere on the way: the app starts playing from the first
    # chunk, so holding them back would bring the delay straight back.
    return Response(stream_with_context(generate()), mimetype='audio/mpeg',
                    headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
                    direct_passthrough=True)


@app.route('/api/voice/topup/checkout', methods=['POST'])
@jwt_required()
def voice_topup_checkout():
    """Stripe checkout for a pack of extra studio-voice minutes."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    price_id = voice_minutes.topup_price_id()
    if not stripe.api_key or not price_id:
        return jsonify({'error': 'Voice top-ups are not set up yet'}), 503
    try:
        if not user.stripe_customer_id:
            customer = stripe.Customer.create(email=user.email, name=user.name)
            user.stripe_customer_id = customer.id
            db.session.commit()
        base = _frontend_url()
        minutes = voice_minutes.topup_minutes()
        session = stripe.checkout.Session.create(
            customer=user.stripe_customer_id,
            mode='payment',
            line_items=[{'price': price_id, 'quantity': 1}],
            success_url=f"{base}/app?voice_topup=success",
            cancel_url=f"{base}/app?voice_topup=cancelled",
            metadata={'user_id': str(user.id), 'kind': 'voice_topup', 'minutes': str(minutes)},
        )
        return jsonify({'url': session.url})
    except stripe.error.StripeError as e:
        app.logger.error('[voice-topup] %s', e)
        return jsonify({'error': "Couldn't start checkout just now. Please try again."}), 502


@app.route('/api/voice/trial', methods=['POST'])
@jwt_required()
@limiter.limit('5 per minute')
def voice_trial_start():
    """Start the one-off natural voice trial (VOICE_TRIAL_DAYS days, up to
    VOICE_TRIAL_MINUTES minutes). Needs a verified email, so one person
    can't collect trials with throwaway accounts."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    if not natural_voice.configured():
        return jsonify({'error': 'Natural voice is not set up on this server yet'}), 503
    if not user.email_verified:
        return jsonify({'error': 'Verify your email first, then start the free trial.',
                        'needs_verified_email': True}), 403
    row = _voice_plan_row(user.id, create=True)
    if row.trial_started_at:
        return jsonify({'error': 'Your free trial has already been used.',
                        'status': _voice_status(user)}), 409
    row.trial_started_at = datetime.utcnow()
    db.session.commit()
    return jsonify(_voice_status(user))


@app.route('/api/voice/addon/checkout', methods=['POST'])
@jwt_required()
def voice_addon_checkout():
    """Stripe checkout for a monthly voice add-on (Light / Regular / Daily).
    It's a separate subscription from the main plan."""
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    tier = _text(_body().get('tier'))
    if tier not in voice_minutes.ADDONS:
        return jsonify({'error': 'Unknown voice add-on'}), 400
    price_id = voice_minutes.addon_price_id(tier)
    if not stripe.api_key or not price_id:
        return jsonify({'error': 'Voice add-ons are not set up yet'}), 503
    row = _voice_plan_row(user.id)
    if row and row.addon_subscription_id and row.addon_tier:
        return jsonify({'error': 'You already have a voice add-on. Change or cancel it in Manage billing.',
                        'manage_billing': True}), 409
    try:
        if not user.stripe_customer_id:
            customer = stripe.Customer.create(email=user.email, name=user.name)
            user.stripe_customer_id = customer.id
            db.session.commit()
        base = _frontend_url()
        meta = {'user_id': str(user.id), 'kind': 'voice_addon', 'voice_tier': tier}
        session = stripe.checkout.Session.create(
            customer=user.stripe_customer_id,
            mode='subscription',
            line_items=[{'price': price_id, 'quantity': 1}],
            success_url=f"{base}/app?voice_topup=addon",
            cancel_url=f"{base}/app?voice_topup=cancelled",
            metadata=meta,
            subscription_data={'metadata': meta},
        )
        return jsonify({'url': session.url})
    except stripe.error.StripeError as e:
        app.logger.error('[voice-addon] %s', e)
        return jsonify({'error': "Couldn't start checkout just now. Please try again."}), 502


def _voice_addon_webhook(event_type, obj):
    """Handle Stripe events for voice add-ons. Returns True if it was one."""
    meta = obj.get('metadata') or {}
    if event_type == 'checkout.session.completed':
        if meta.get('kind') != 'voice_addon':
            return False
        tier = meta.get('voice_tier')
        if tier in voice_minutes.ADDONS and _checkout_user(obj):
            row = _voice_plan_row(int(meta['user_id']), create=True)
            row.addon_tier = tier
            row.addon_subscription_id = obj.get('subscription')
            db.session.commit()
        return True
    if event_type.startswith('customer.subscription.'):
        row = VoicePlan.query.filter_by(addon_subscription_id=obj.get('id')).first()
        if row is None:
            return meta.get('kind') == 'voice_addon'
        status = obj.get('status')
        if event_type in ('customer.subscription.deleted', 'customer.subscription.paused') \
                or status in ('canceled', 'unpaid', 'incomplete_expired', 'paused'):
            row.addon_tier = None
            row.addon_subscription_id = None
        else:
            # Switched tier in the billing portal: follow the new price.
            try:
                price = obj['items']['data'][0]['price']['id']
            except (KeyError, IndexError, TypeError):
                price = None
            row.addon_tier = voice_minutes.addon_for_price(price) or row.addon_tier
        db.session.commit()
        return True
    return False


@app.route('/api/admin/voice-report', methods=['GET', 'POST'])
@limiter.limit('20 per minute')
def admin_voice_report():
    """What the studio voice really costs: minutes heard, characters billed,
    estimated ElevenLabs credits, and credits per hour of audio. Needs
    ADMIN_SECRET_KEY (as ?key=... or JSON admin_key)."""
    admin_key = os.getenv('ADMIN_SECRET_KEY')
    if not admin_key:
        return jsonify({'error': 'Admin access not configured'}), 403
    given = request.args.get('key') or (request.get_json(silent=True) or {}).get('admin_key')
    if given != admin_key:
        return jsonify({'error': 'Invalid admin key'}), 403
    try:
        days = max(1, min(365, int(request.args.get('days') or 30)))
    except ValueError:
        days = 30
    return jsonify(voice_minutes.report(VoiceMinutes, natural_voice.model_id(), days=days))


# === Timebox pool dismissals (synced across devices) ===

@app.route('/api/timebox/dismissed/<string:date_str>', methods=['GET'])
@jwt_required()
def timebox_dismissed_get(date_str):
    user_id = int(get_jwt_identity())
    row = TimeboxDismissed.query.filter_by(user_id=user_id, date=date_str[:10]).first()
    try:
        ids = json.loads(row.task_ids) if row else []
    except Exception:
        ids = []
    return jsonify({'date': date_str, 'task_ids': ids if isinstance(ids, list) else []})


@app.route('/api/timebox/dismissed/<string:date_str>', methods=['PUT'])
@jwt_required()
def timebox_dismissed_put(date_str):
    user_id = int(get_jwt_identity())
    data = request.json or {}
    date_str = _day(date_str)
    if not date_str:
        return jsonify({'error': 'The date must be YYYY-MM-DD'}), 400
    sent = data.get('task_ids')
    ids = [i for i in map(_id, sent if isinstance(sent, list) else []) if i]
    row = TimeboxDismissed.query.filter_by(user_id=user_id, date=date_str).first()
    if row is None:
        row = TimeboxDismissed(user_id=user_id, date=date_str)
        db.session.add(row)
        try:
            db.session.flush()
        except IntegrityError:      # two quick dismissals: the other made the row
            db.session.rollback()
            row = TimeboxDismissed.query.filter_by(user_id=user_id, date=date_str).first()
    row.task_ids = json.dumps(ids)
    # Opportunistic prune of entries older than 30 days
    cutoff = (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%d')
    TimeboxDismissed.query.filter(TimeboxDismissed.user_id == user_id,
                                  TimeboxDismissed.date < cutoff).delete()
    db.session.commit()
    return jsonify({'saved': True, 'task_ids': ids})


# === Time blocks (named calendar time that isn't a task) ===

_RECURRENCES = ('none', 'daily', 'weekdays', 'weekly')


def _hhmm(value, fallback=None):
    """Accept HH:MM only; anything else falls back (or fails validation)."""
    text = _text(value)
    if len(text) == 5 and text[2] == ':':
        h, m = text[:2], text[3:]
        if h.isdigit() and m.isdigit() and 0 <= int(h) <= 24 and 0 <= int(m) < 60:
            return text
    return fallback


def _block_from_payload(block, data):
    """Apply a create/update payload onto a TimeBlock. Returns an error string."""
    # A supplied time must be valid — never silently fall back to the old value,
    # or a typo like "9am" would look like it saved.
    if 'start' in data:
        start = _hhmm(data.get('start'))
        if not start:
            return 'start must be HH:MM'
    else:
        start = block.start
    if 'end' in data:
        end = _hhmm(data.get('end'))
        if not end:
            return 'end must be HH:MM'
    else:
        end = block.end
    if not start or not end:
        return 'start and end are required as HH:MM'
    if end <= start:
        return 'end must be after start'

    recurrence = _text(data.get('recurrence')) or block.recurrence or 'none'
    if recurrence not in _RECURRENCES:
        return f'recurrence must be one of {", ".join(_RECURRENCES)}'

    days = data.get('recur_days')
    if isinstance(days, list):
        days = sorted({int(d) for d in days if str(d).lstrip('-').isdigit() and 0 <= int(d) <= 6})
        block.recur_days = json.dumps(days)
    if recurrence == 'weekly' and not json.loads(block.recur_days or '[]'):
        return 'weekly recurrence needs at least one weekday in recur_days'

    for field in ('date', 'recur_from', 'recur_until'):
        if data.get(field) and not _day(data[field]):
            return f'{field} must be a date as YYYY-MM-DD'
    block.label = (_text(data['label']) if data.get('label') is not None else block.label or '')[:120]
    block.start, block.end, block.recurrence = start, end, recurrence
    if 'date' in data:
        block.date = _day(data.get('date'))
    if 'recur_from' in data:
        block.recur_from = _day(data.get('recur_from'))
    if 'recur_until' in data:
        block.recur_until = _day(data.get('recur_until'))

    # A one-off needs a date; a series needs a start day to count from.
    if recurrence == 'none' and not block.date:
        return 'a one-off block needs a date'
    if recurrence != 'none' and not block.recur_from:
        block.recur_from = block.date or datetime.utcnow().strftime('%Y-%m-%d')
    return None


@app.route('/api/blocks', methods=['GET'])
@jwt_required()
def blocks_list():
    """All of the user's blocks as rules — the client expands occurrences for
    the days it's showing."""
    user_id = int(get_jwt_identity())
    rows = TimeBlock.query.filter_by(user_id=user_id).order_by(TimeBlock.start, TimeBlock.id).all()
    return jsonify([b.to_dict() for b in rows])


@app.route('/api/blocks', methods=['POST'])
@jwt_required()
def blocks_create():
    user_id = int(get_jwt_identity())
    block = TimeBlock(user_id=user_id)   # no defaults: create must supply times
    err = _block_from_payload(block, request.json or {})
    if err:
        return jsonify({'error': err}), 400
    db.session.add(block)
    db.session.commit()
    return jsonify(block.to_dict()), 201


@app.route('/api/blocks/<int:block_id>', methods=['PUT'])
@jwt_required()
def blocks_update(block_id):
    user_id = int(get_jwt_identity())
    block = TimeBlock.query.filter_by(id=block_id, user_id=user_id).first()
    if not block:
        return jsonify({'error': 'Block not found'}), 404
    err = _block_from_payload(block, request.json or {})
    if err:
        return jsonify({'error': err}), 400
    db.session.commit()
    return jsonify(block.to_dict())


@app.route('/api/blocks/<int:block_id>', methods=['DELETE'])
@jwt_required()
def blocks_delete(block_id):
    """Delete the whole block, or with ?date=YYYY-MM-DD just skip that one
    occurrence of a recurring series."""
    user_id = int(get_jwt_identity())
    block = TimeBlock.query.filter_by(id=block_id, user_id=user_id).first()
    if not block:
        return jsonify({'error': 'Block not found'}), 404

    skip = (request.args.get('date') or '')[:10]
    if skip and (block.recurrence or 'none') != 'none':
        try:
            ex = json.loads(block.exceptions or '[]')
        except Exception:
            ex = []
        if skip not in ex:
            ex.append(skip)
        block.exceptions = json.dumps(ex)
        db.session.commit()
        return jsonify(block.to_dict())

    db.session.delete(block)
    db.session.commit()
    return jsonify({'deleted': True})


# === Saved chats (auto-resume per tool) ===

@app.route('/api/chat/thread/<string:tool_id>', methods=['GET'])
@jwt_required()
def chat_thread_get(tool_id):
    user_id = int(get_jwt_identity())
    thread = ChatThread.query.filter_by(user_id=user_id, tool_id=tool_id[:20]).first()
    return jsonify({'tool_id': tool_id,
                    'messages': thread.messages_list() if thread else []})


@app.route('/api/chat/thread/<string:tool_id>', methods=['DELETE'])
@jwt_required()
def chat_thread_clear(tool_id):
    user_id = int(get_jwt_identity())
    ChatThread.query.filter_by(user_id=user_id, tool_id=tool_id[:20]).delete()
    db.session.commit()
    return jsonify({'cleared': True})


# === AI memory (user-visible, user-controlled) ===

@app.route('/api/coach/memory', methods=['GET'])
@jwt_required()
def coach_memory_list():
    user_id = int(get_jwt_identity())
    notes = (CoachMemory.query.filter_by(user_id=user_id)
             .order_by(CoachMemory.created_at.desc(), CoachMemory.id.desc()).all())
    return jsonify([n.to_dict() for n in notes])


@app.route('/api/coach/memory/<int:memory_id>', methods=['DELETE'])
@jwt_required()
def coach_memory_delete(memory_id):
    user_id = int(get_jwt_identity())
    note = CoachMemory.query.filter_by(id=memory_id, user_id=user_id).first()
    if not note:
        return jsonify({'error': 'Memory not found'}), 404
    db.session.delete(note)
    db.session.commit()
    return jsonify({'deleted': True})


@app.route('/api/coach/memory', methods=['DELETE'])
@jwt_required()
def coach_memory_clear():
    user_id = int(get_jwt_identity())
    count = CoachMemory.query.filter_by(user_id=user_id).delete()
    db.session.commit()
    return jsonify({'deleted': True, 'count': count})


# === Goals (goal-setting framework) ===

@app.route('/api/goals', methods=['GET'])
@jwt_required()
def goals_list():
    user_id = int(get_jwt_identity())
    q = Goal.query.filter_by(user_id=user_id)
    if request.args.get('include') != 'all':
        q = q.filter(Goal.status == 'active')
    return jsonify([g.to_dict() for g in
                    q.order_by(Goal.hat_id, Goal.id).all()])


@app.route('/api/goals', methods=['POST'])
@jwt_required()
def goals_create():
    user_id = int(get_jwt_identity())
    data = _body()
    title = _text(data.get('title'))
    if not title:
        return jsonify({'error': 'Title is required'}), 400
    hat_id = _my_hat_id(user_id, data.get('hat_id'))
    if (goals_mod.active_goal_count(Goal, user_id, hat_id)
            >= goals_mod.MAX_ACTIVE_GOALS_PER_HAT):
        return jsonify({
            'error': (f'This hat already has {goals_mod.MAX_ACTIVE_GOALS_PER_HAT} '
                      'active goals. Achieve or archive one first.'),
            'limit_reached': True,
        }), 400
    cadence = data.get('checkin_every_days')
    goal = Goal(
        user_id=user_id,
        hat_id=hat_id,
        title=title[:200],
        why=_text(data.get('why'), 500),
        target_date=_text(data.get('target_date'), 10) or None,
        checkin_every_days=(cadence if cadence in goals_mod.CHECKIN_CHOICES
                            else goals_mod.DEFAULT_CHECKIN_DAYS),
    )
    db.session.add(goal)
    db.session.flush()
    goals_mod.add_milestones(db, GoalMilestone, goal, data.get('milestones'))
    db.session.commit()
    return jsonify(goal.to_dict()), 201


@app.route('/api/goals/<int:goal_id>', methods=['PUT'])
@jwt_required()
def goals_update(goal_id):
    user = User.query.get(int(get_jwt_identity()))
    data = _body()
    data.update({k: _text(data[k]) for k in ('title', 'why', 'target_date', 'status') if k in data})
    if 'hat_id' in data:
        data['hat_id'] = _id(data['hat_id'])
    result = goals_mod.handle_goal_tool(
        db, Goal, Hat, user, 'update_goal',
        {**data, 'id': goal_id}, [], Milestone=GoalMilestone)
    if result.get('is_error'):
        status = 404 if 'not found' in str(result['content'].get('error', '')).lower() else 400
        return jsonify(result['content']), status
    return jsonify(result['content']['goal'])


@app.route('/api/goals/<int:goal_id>/milestones', methods=['POST'])
@jwt_required()
def goals_milestone_add(goal_id):
    user_id = int(get_jwt_identity())
    goal = Goal.query.filter_by(id=goal_id, user_id=user_id).first()
    if not goal:
        return jsonify({'error': 'Goal not found'}), 404
    title = _text(_body().get('title'))
    if not title:
        return jsonify({'error': 'Milestone title is required'}), 400
    added = goals_mod.add_milestones(db, GoalMilestone, goal, [title])
    db.session.commit()
    if not added:
        return jsonify({'error': (f'Goals hold at most '
                                  f'{goals_mod.MAX_MILESTONES_PER_GOAL} milestones.'),
                        'limit_reached': True}), 400
    return jsonify(goal.to_dict()), 201


@app.route('/api/goals/<int:goal_id>/milestones/<int:milestone_id>', methods=['PUT'])
@jwt_required()
def goals_milestone_update(goal_id, milestone_id):
    user_id = int(get_jwt_identity())
    m = GoalMilestone.query.filter_by(id=milestone_id, goal_id=goal_id,
                                      user_id=user_id).first()
    if not m:
        return jsonify({'error': 'Milestone not found'}), 404
    data = _body()
    m.title = _text(data.get('title'), 200) or m.title
    if 'done' in data:
        m.done = bool(data['done'])
        m.done_at = datetime.utcnow() if m.done else None
    if 'due' in data:
        # Optional target date on a milestone; '' or null clears it.
        m.due = _text(data['due'], 10) or None
    db.session.commit()
    return jsonify(m.goal.to_dict())


@app.route('/api/goals/<int:goal_id>/milestones/reorder', methods=['PUT'])
@jwt_required()
def goals_milestone_reorder(goal_id):
    """Persist a new milestone order: body {ids: [...]} in the desired order."""
    user_id = int(get_jwt_identity())
    goal = Goal.query.filter_by(id=goal_id, user_id=user_id).first()
    if not goal:
        return jsonify({'error': 'Goal not found'}), 404
    ids = _body().get('ids')
    ids = [i for i in map(_id, ids if isinstance(ids, list) else []) if i]
    by_id = {m.id: m for m in goal.milestones}
    pos = 0
    for mid in ids:
        m = by_id.get(mid)
        if m is not None:
            m.position = pos
            pos += 1
    # Anything the client didn't mention keeps its relative order at the end.
    for m in sorted(by_id.values(), key=lambda x: (x.position or 0, x.id)):
        if m.id not in ids:
            m.position = pos
            pos += 1
    db.session.commit()
    return jsonify(goal.to_dict())


@app.route('/api/goals/<int:goal_id>/milestones/<int:milestone_id>', methods=['DELETE'])
@jwt_required()
def goals_milestone_delete(goal_id, milestone_id):
    user_id = int(get_jwt_identity())
    m = GoalMilestone.query.filter_by(id=milestone_id, goal_id=goal_id,
                                      user_id=user_id).first()
    if not m:
        return jsonify({'error': 'Milestone not found'}), 404
    goal = m.goal
    db.session.delete(m)
    db.session.commit()
    return jsonify(goal.to_dict())


@app.route('/api/goals/<int:goal_id>/checkin', methods=['POST'])
@jwt_required()
def goals_checkin(goal_id):
    user = User.query.get(int(get_jwt_identity()))
    result = goals_mod.handle_goal_tool(
        db, Goal, Hat, user, 'checkin_goal',
        {'id': goal_id, 'note': _text(_body().get('note'))}, [],
        Milestone=GoalMilestone)
    if result.get('is_error'):
        return jsonify(result['content']), 404
    return jsonify(result['content']['goal'])


@app.route('/api/goals/<int:goal_id>', methods=['DELETE'])
@jwt_required()
def goals_delete(goal_id):
    user_id = int(get_jwt_identity())
    goal = Goal.query.filter_by(id=goal_id, user_id=user_id).first()
    if not goal:
        return jsonify({'error': 'Goal not found'}), 404
    db.session.delete(goal)
    db.session.commit()
    return jsonify({'deleted': True})


# Arbitrary but stable key identifying "ZTD schema migrations" to Postgres.
_MIGRATION_LOCK_ID = 0x7A7D0001


@contextmanager
def _schema_lock():
    """Serialize schema changes across processes.

    Every gunicorn worker runs migrate_db() as it boots, and they boot at the
    same instant. db.create_all() inspects the schema and then issues CREATE
    TABLE, which is not atomic — so on the deploy that first adds a table, two
    workers both find it missing, both create it, and the loser dies with

        UniqueViolation: duplicate key ... "pg_type_typname_nsp_index"

    gunicorn treats one worker failing to boot as fatal and shuts the master
    down, so the container crash-loops instead of serving.

    Postgres advisory locks are held per session and released automatically if
    the connection drops, so a worker killed mid-migration can't wedge the
    others. Backends without them (SQLite in dev and tests) get a no-op: there
    is only one process there.
    """
    if db.engine.dialect.name != 'postgresql':
        yield
        return
    conn = db.engine.connect()
    try:
        conn.execute(text('SELECT pg_advisory_lock(:key)'), {'key': _MIGRATION_LOCK_ID})
        conn.commit()
        yield
    finally:
        try:
            conn.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': _MIGRATION_LOCK_ID})
            conn.commit()
        except Exception:
            pass      # the lock dies with the session anyway
        conn.close()


def migrate_db():
    # Each statement runs in its own connection/transaction so a "column already
    # exists" failure on one doesn't abort and roll back the others (PostgreSQL
    # marks the whole transaction as aborted on any error).
    with app.app_context(), _schema_lock():
        try:
            db.create_all()   # creates any tables not yet in the DB
        except DatabaseError:
            # Lost a race with a process that wasn't holding our lock — a
            # one-off command, or an old container still winding down during a
            # rolling deploy. Either way the tables now exist, which is all
            # create_all was for; the ALTERs below are already idempotent.
            db.session.rollback()
            app.logger.info('create_all raced another process; tables already exist')
        for stmt in [
            'ALTER TABLE task ADD COLUMN duration INTEGER DEFAULT 30',
            'ALTER TABLE task ADD COLUMN scheduled_time VARCHAR(5)',
            'ALTER TABLE task ADD COLUMN scheduled_date VARCHAR(10)',
            'ALTER TABLE task ADD COLUMN locked BOOLEAN DEFAULT FALSE',
            'ALTER TABLE task ADD COLUMN notes TEXT',
            'ALTER TABLE done_task ADD COLUMN notes TEXT',
            'ALTER TABLE done_task ADD COLUMN added_at TIMESTAMP',
            'ALTER TABLE done_task ADD COLUMN restore TEXT',
            'ALTER TABLE task ADD COLUMN pomodoro_count INTEGER DEFAULT 0',
            'ALTER TABLE "user" ADD COLUMN email_verified BOOLEAN DEFAULT FALSE',
            'ALTER TABLE task ADD COLUMN gcal_event_id VARCHAR(200)',
            'ALTER TABLE task ADD COLUMN ms_event_id VARCHAR(200)',
            'ALTER TABLE task ADD COLUMN milestone_id INTEGER',
            'ALTER TABLE goal_milestone ADD COLUMN due VARCHAR(10)',
            'ALTER TABLE coach_memory ADD COLUMN updated_at TIMESTAMP',
            'ALTER TABLE task ADD COLUMN gcal_synced_slot VARCHAR(40)',
            'ALTER TABLE task ADD COLUMN ms_synced_slot VARCHAR(40)',
            'ALTER TABLE calendar_connection ADD COLUMN prefs TEXT',
            'ALTER TABLE calendar_busy ADD COLUMN editable BOOLEAN DEFAULT FALSE',
            'ALTER TABLE calendar_busy ADD COLUMN has_guests BOOLEAN DEFAULT FALSE',
            'ALTER TABLE calendar_busy ADD COLUMN recurring BOOLEAN DEFAULT FALSE',
            'ALTER TABLE "user" ADD COLUMN premium_until TIMESTAMP',
            'ALTER TABLE "user" ADD COLUMN pass_prev_tier VARCHAR(20)',
            'ALTER TABLE "user" ADD COLUMN trial_started_at TIMESTAMP',
            'ALTER TABLE "user" ADD COLUMN trial_step INTEGER',
            'ALTER TABLE "user" ADD COLUMN trial_last_sent VARCHAR(10)',
            'ALTER TABLE "user" ADD COLUMN trial_emails_off BOOLEAN DEFAULT FALSE',
            'ALTER TABLE "user" ADD COLUMN card_trial_at TIMESTAMP',
            'ALTER TABLE "user" ADD COLUMN card_trial_ends TIMESTAMP',
            'ALTER TABLE "user" ADD COLUMN card_trial_reminded BOOLEAN DEFAULT FALSE',
            'ALTER TABLE "user" ADD COLUMN signup_source VARCHAR(40)',
            'ALTER TABLE "user" ADD COLUMN exclude_from_stats BOOLEAN DEFAULT FALSE',
            # Encrypted notes are longer than the 500 characters the column allowed.
            'ALTER TABLE coach_memory ALTER COLUMN content TYPE TEXT',
            # Encrypted values are longer than the old column limits.
            'ALTER TABLE task ALTER COLUMN description TYPE TEXT',
            'ALTER TABLE done_task ALTER COLUMN description TYPE TEXT',
            'ALTER TABLE goal ALTER COLUMN title TYPE TEXT',
            'ALTER TABLE goal ALTER COLUMN why TYPE TEXT',
            'ALTER TABLE goal ALTER COLUMN last_checkin_note TYPE TEXT',
            'ALTER TABLE goal_milestone ALTER COLUMN title TYPE TEXT',
            'ALTER TABLE hat ALTER COLUMN name TYPE TEXT',
            'ALTER TABLE pending_plan ALTER COLUMN name TYPE TEXT',
            'ALTER TABLE plan_run ALTER COLUMN name TYPE TEXT',
        ]:
            try:
                with db.engine.connect() as conn:
                    conn.execute(text(stmt))
                    conn.commit()
            except Exception:
                pass  # column already exists
        try:
            _encrypt_existing_rows()
        except Exception:
            # Never stop the app starting: unconverted rows are still readable
            # and the next start tries again.
            app.logger.exception('[encryption] encrypting existing rows failed')


# Columns holding private data. Rows written before encryption existed are
# plain text; _encrypt_existing_rows() converts them (and re-encrypts rows
# under an old key after a key rotation).
_ENCRYPTED_COLUMNS = [
    ('chat_thread', 'messages'),
    ('coach_memory', 'content'),
    ('calendar_connection', 'access_token'),
    ('calendar_connection', 'refresh_token'),
    # What people write: tasks, notes, goals, hats and plans.
    ('task', 'description'),
    ('task', 'subtasks'),
    ('task', 'notes'),
    ('done_task', 'description'),
    ('done_task', 'subtasks'),
    ('done_task', 'notes'),
    ('goal', 'title'),
    ('goal', 'why'),
    ('goal', 'last_checkin_note'),
    ('goal_milestone', 'title'),
    ('hat', 'name'),
    ('year_plan', 'data'),
    ('pending_plan', 'name'),
    ('pending_plan', 'data'),
    ('plan_run', 'name'),
]


def _encrypt_existing_rows(batch=200):
    if not field_crypto.enabled():
        app.logger.warning('[encryption] DATA_ENCRYPTION_KEY is not set: chats, memory notes, '
                           'calendar tokens, tasks, goals and plans are stored unencrypted.')
        return
    done = 0
    for table, column in _ENCRYPTED_COLUMNS:
        last_id = 0
        while True:
            with db.engine.connect() as conn:
                rows = conn.execute(text(
                    f'SELECT id, {column} FROM {table} WHERE id > :last AND {column} IS NOT NULL '
                    f'ORDER BY id LIMIT :n'), {'last': last_id, 'n': batch}).fetchall()
                if not rows:
                    break
                for row_id, value in rows:
                    last_id = row_id
                    if field_crypto.is_encrypted(value) and not field_crypto.needs_rotation(value):
                        continue
                    try:
                        new = field_crypto.encrypt(field_crypto.decrypt(value))
                    except field_crypto.DecryptionError:
                        app.logger.error('[encryption] %s.%s row %s matches no key; left as is',
                                         table, column, row_id)
                        continue
                    try:
                        # Only if the row still holds what we read, so a chat
                        # saved in the meantime is never overwritten.
                        res = conn.execute(text(f'UPDATE {table} SET {column} = :v '
                                                f'WHERE id = :id AND {column} = :old'),
                                           {'v': new, 'id': row_id, 'old': value})
                        conn.commit()
                        done += res.rowcount or 0
                    except Exception as e:
                        conn.rollback()
                        app.logger.error('[encryption] %s.%s row %s not encrypted: %s',
                                         table, column, row_id, type(e).__name__)
    if done:
        app.logger.info('[encryption] encrypted %s existing value(s)', done)


# === Daily routine reminders ===

try:
    import routines
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import routines
try:
    import trial_emails
except ImportError:
    from backend import trial_emails

_UNSUB_SALT = 'routine-unsubscribe'


def _routine_unsub_token(user_id):
    return URLSafeTimedSerializer(app.config['JWT_SECRET_KEY']).dumps(
        {'u': user_id}, salt=_UNSUB_SALT)


def _routine_settings(user_id, create=False):
    row = RoutineReminder.query.filter_by(user_id=user_id).first()
    if row is None and create:
        row = RoutineReminder(user_id=user_id)
        db.session.add(row)
    return row


@app.route('/api/routine', methods=['GET'])
@jwt_required()
def get_routine():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    row = _routine_settings(user_id)
    # An unsaved row reports the defaults: both off, 08:00 and 20:30.
    data = (row or RoutineReminder()).to_dict()
    data['email_verified'] = bool(user and user.email_verified)
    data['email_configured'] = bool(os.getenv('RESEND_API_KEY', '').strip())
    return jsonify(data)


@app.route('/api/routine', methods=['PUT'])
@jwt_required()
def put_routine():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    data = request.json or {}
    row = _routine_settings(user_id, create=True)
    for kind in routines.KINDS:
        if f'{kind}_on' in data:
            row.__setattr__(f'{kind}_on', data[f'{kind}_on'] is True)
        if f'{kind}_time' in data:
            t = routines.valid_time(data[f'{kind}_time'])
            if not t:
                return jsonify({'error': 'Times must look like 08:00 (24-hour).'}), 400
            if t != getattr(row, f'{kind}_time'):
                # A new time today should still fire today.
                setattr(row, f'last_{kind}', None)
            setattr(row, f'{kind}_time', t)
    tz = routines.valid_tz(data.get('timezone'))
    if tz:
        row.tz = tz
    row.updated_at = datetime.utcnow()
    db.session.commit()
    out = row.to_dict()
    out['email_verified'] = bool(user.email_verified)
    out['email_configured'] = bool(os.getenv('RESEND_API_KEY', '').strip())
    return jsonify(out)


@app.route('/api/routine/unsubscribe', methods=['GET', 'POST'])
def routine_unsubscribe():
    """One-click "turn reminders off" from the email footer. No login: the
    signed token is the proof, and the only thing it can do is switch off."""
    token = request.args.get('token') or ''
    try:
        data = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY']).loads(
            token, salt=_UNSUB_SALT, max_age=60 * 60 * 24 * 365)
        user_id = int(data['u'])
    except Exception:
        return Response('<p style="font-family:sans-serif">This link is not valid. '
                        'You can turn reminders off in happen under Account.</p>',
                        status=400, mimetype='text/html')
    row = _routine_settings(user_id)
    if row:
        row.morning_on = False
        row.evening_on = False
        db.session.commit()
    return Response(
        '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<div style="font-family:-apple-system,Segoe UI,sans-serif;max-width:420px;margin:15vh auto;'
        'padding:0 16px;text-align:center"><h1 style="font-size:22px">Reminders are off</h1>'
        '<p style="color:#555">You won’t get morning or evening reminder emails from happen. '
        'You can turn them back on any time under Account.</p>'
        f'<p><a href="{_frontend_url()}/app" style="color:#f97316">Open happen</a></p></div>',
        mimetype='text/html')


def _reminder_backend_url():
    """This API's public address when there's no request to read it from (the
    reminder loop). Railway sets RAILWAY_PUBLIC_DOMAIN automatically."""
    if os.getenv('BACKEND_URL'):
        return os.getenv('BACKEND_URL').rstrip('/')
    base = _request_base_url()
    if base:
        return base
    dom = os.getenv('RAILWAY_PUBLIC_DOMAIN', '').strip()
    return f'https://{dom}' if dom else _frontend_url()


def _today_count(user_id, local_date):
    return Task.query.filter(
        Task.user_id == user_id,
        db.or_(Task.scheduled_date == local_date, Task.due == local_date,
               Task.priority == 'today', Task.priority == 'urgent'),
    ).count()


def send_due_reminders(now_utc=None):
    """Send every reminder that is due. Safe to run from several workers at
    once: each send is claimed by a conditional UPDATE first, so only one
    worker wins. Returns the number of emails attempted."""
    if not os.getenv('RESEND_API_KEY', '').strip():
        return 0
    sent = 0
    rows = RoutineReminder.query.filter(
        db.or_(RoutineReminder.morning_on.is_(True), RoutineReminder.evening_on.is_(True))).all()
    for row in rows:
        for kind, local_date in routines.due_kinds(row, now_utc):
            col = getattr(RoutineReminder, f'last_{kind}')
            claimed = (RoutineReminder.query
                       .filter(RoutineReminder.id == row.id,
                               db.or_(col.is_(None), col != local_date))
                       .update({col: local_date}, synchronize_session=False))
            db.session.commit()
            if claimed != 1:
                continue
            user = User.query.get(row.user_id)
            if not user or not user.email_verified:
                continue
            front = _frontend_url()
            unsub = f"{_reminder_backend_url()}/api/routine/unsubscribe?token={_routine_unsub_token(user.id)}"
            html = routine_html(kind, user.name, f'{front}/app?routine={kind}', unsub, front,
                                _today_count(user.id, local_date) if kind == 'morning' else 0)
            _send_email(user.email, routine_subject(kind), html)
            sent += 1
    return sent


# === Premium trial emails ===

_TRIAL_UNSUB_SALT = 'trial-unsubscribe'


def _trial_unsub_url(user_id):
    token = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY']).dumps(
        {'u': user_id}, salt=_TRIAL_UNSUB_SALT)
    return f"{_reminder_backend_url()}/api/trial-emails/unsubscribe?token={token}"


def _trial_tz(user_id):
    row = RoutineReminder.query.filter_by(user_id=user_id).first()
    return (row.tz if row and routines.valid_tz(row.tz) else None) or trial_emails.DEFAULT_TZ


def send_due_trial_emails(now_utc=None):
    """Send each person in a trial series the email that is due, if any.
    Safe to run from several workers at once: each step is claimed with a
    conditional UPDATE first, so only one worker sends it. Returns the number
    of emails attempted."""
    if not os.getenv('RESEND_API_KEY', '').strip():
        return 0
    now_utc = now_utc or datetime.utcnow()
    _last_pass_sweep[0] = 0
    _expire_premium_passes()          # so a pass that just ended reads as ended
    sent = 0
    users = User.query.filter(User.trial_started_at.isnot(None),
                              User.trial_step < trial_emails.ENDED,
                              db.or_(User.trial_emails_off.is_(None),
                                     User.trial_emails_off.is_(False))).all()
    for user in users:
        tz = _trial_tz(user.id)
        step = user.trial_step or 0
        n = trial_emails.next_email(
            started_at=user.trial_started_at, step=step, last_sent=user.trial_last_sent,
            off=bool(user.trial_emails_off), tier=user.tier, premium_until=user.premium_until,
            now_utc=now_utc, tz=tz)
        if n is None:
            continue
        new_step = trial_emails.ENDED if n == trial_emails.STOP else n
        claimed = (User.query.filter(User.id == user.id, User.trial_step == step)
                   .update({User.trial_step: new_step,
                            User.trial_last_sent: trial_emails.local_date(now_utc, tz)},
                           synchronize_session=False))
        db.session.commit()
        if claimed != 1 or n == trial_emails.STOP:
            continue
        unsub = _trial_unsub_url(user.id)
        subject, html, text_body = trial_emails.render(n, user.name, unsub)
        # From hello@ (a mailbox people can reply to), not the app's noreply sender.
        ok, _ = _send_email_result(user.email, subject, html, text_body,
                                   headers={'List-Unsubscribe': f'<{unsub}>'},
                                   from_addr=os.getenv('TRIAL_FROM_EMAIL') or 'happen <hello@madehappen.com>')
        app.logger.info('[trial] email %s to user %s: %s', n, user.id, 'sent' if ok else 'failed')
        sent += 1
    return sent


@app.route('/api/trial-emails/unsubscribe', methods=['GET', 'POST'])
def trial_emails_unsubscribe():
    """"Stop these tips" from the trial email footer. No login: the signed
    token is the proof, and the only thing it can do is switch the tips off."""
    token = request.args.get('token') or ''
    try:
        data = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY']).loads(
            token, salt=_TRIAL_UNSUB_SALT, max_age=60 * 60 * 24 * 365)
        user = User.query.get(int(data['u']))
    except Exception:
        user = None
    if user is None:
        return Response('<p style="font-family:sans-serif">This link is not valid. '
                        'Reply to any of our emails and we\'ll stop them for you.</p>',
                        status=400, mimetype='text/html')
    user.trial_emails_off = True
    db.session.commit()
    return Response(
        '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<div style="font-family:-apple-system,Segoe UI,sans-serif;max-width:420px;margin:15vh auto;'
        'padding:0 16px;text-align:center"><h1 style="font-size:22px">No more tips</h1>'
        '<p style="color:#555">We won’t send you any more Premium trial emails. '
        'Your Premium trial itself carries on as normal.</p>'
        f'<p><a href="{_frontend_url()}/app" style="color:#f97316">Open happen</a></p></div>',
        mimetype='text/html')


@app.route('/api/admin/exclude', methods=['POST'])
@limiter.limit('30 per minute')
def admin_exclude():
    """Leave someone out of the admin counts (or count them again):
    {email, exclude: true|false}."""
    if not _admin_ok():
        return jsonify({'error': 'Invalid admin key'}), 403
    data = request.get_json(silent=True) or {}
    user = User.query.filter(db.func.lower(User.email) == (data.get('email') or '').strip().lower()).first()
    if not user:
        return jsonify({'error': 'No account with that email'}), 404
    user.exclude_from_stats = bool(data.get('exclude', True))
    db.session.commit()
    return jsonify({'ok': True, 'email': user.email, 'not_counted': user.exclude_from_stats})


@app.route('/api/admin/trial-emails', methods=['POST'])
@limiter.limit('30 per minute')
def admin_trial_emails():
    """Turn someone's trial emails off or back on: {email, off: true|false}."""
    if not _admin_ok():
        return jsonify({'error': 'Invalid admin key'}), 403
    data = request.get_json(silent=True) or {}
    user = User.query.filter(db.func.lower(User.email) == (data.get('email') or '').strip().lower()).first()
    if not user:
        return jsonify({'error': 'No account with that email'}), 404
    user.trial_emails_off = bool(data.get('off', True))
    db.session.commit()
    return jsonify({'ok': True, 'email': user.email, 'trial_emails_off': user.trial_emails_off,
                    'trial_step': user.trial_step})


@app.route('/api/admin/send-reminders', methods=['POST'])
def admin_send_reminders():
    """Run the reminder check now (for an external cron, or to test).
    Requires ADMIN_SECRET_KEY as ?key=..."""
    admin_key = os.getenv('ADMIN_SECRET_KEY')
    if not admin_key or request.args.get('key') != admin_key:
        return jsonify({'error': 'Forbidden'}), 403
    return jsonify({'sent': send_due_reminders(), 'trial_sent': send_due_trial_emails()})


_reminder_thread = None


def start_reminder_loop(interval_seconds=300):
    """Check for due reminders every few minutes in a background thread.
    Called once per gunicorn worker; the claim in send_due_reminders keeps
    two workers from sending the same email. ROUTINE_REMINDERS=off disables."""
    global _reminder_thread
    if _reminder_thread is not None or os.getenv('ROUTINE_REMINDERS', '').lower() == 'off':
        return
    import threading
    import time

    def loop():
        time.sleep(30)
        while True:
            for job in (send_due_reminders, send_due_trial_emails, send_card_trial_reminders):
                try:
                    with app.app_context():
                        job()
                except Exception as exc:      # never let the loop die
                    app.logger.error('[reminders] %s failed: %s', job.__name__, exc)
                    try:
                        with app.app_context():
                            db.session.rollback()
                    except Exception:
                        pass
            time.sleep(interval_seconds)

    _reminder_thread = threading.Thread(target=loop, name='routine-reminders', daemon=True)
    _reminder_thread.start()


# === Plan your year (/plan) ===

try:
    import year_plan as year_plan_mod
except ImportError:  # imported as backend.app (tests, wsgi)
    from backend import year_plan as year_plan_mod


def _plan_ai_client():
    mod = _chat_module()
    if not mod.chat_available():
        return None
    import anthropic as _anthropic
    return _anthropic.Anthropic(api_key=mod.api_key())


def _optional_user_id():
    """The signed-in user's id, or None: /plan works without an account."""
    try:
        verify_jwt_in_request(optional=True)
        ident = get_jwt_identity()
        return int(ident) if ident else None
    except Exception:
        return None


@app.route('/api/plan', methods=['GET'])
def plan_get():
    """What the activity starts from: the person's hats, active goals per
    hat, their saved plan (if any) and sensible defaults. Signed out, just
    the defaults."""
    user_id = _optional_user_id()
    user = db.session.get(User, user_id) if user_id else None
    hats = Hat.query.filter_by(user_id=user.id).order_by(Hat.position, Hat.id).all() if user else []
    goals = Goal.query.filter_by(user_id=user.id, status='active').all() if user else []
    per_hat = {}
    for g in goals:
        per_hat.setdefault(g.hat_id, []).append(g.title)
    saved = YearPlan.query.filter_by(user_id=user.id).first() if user else None
    return jsonify({
        'signed_in': bool(user),
        'first_name': (user.name or '').split(' ')[0] if user else '',
        'year': year_plan_mod.plan_year(),
        'first_step_date': year_plan_mod.default_first_step_date(),
        'hats': [{'id': h.id, 'name': h.name, 'emoji': h.emoji,
                  'goals': per_hat.get(h.id, [])} for h in hats],
        'max_goals_per_hat': goals_mod.MAX_ACTIVE_GOALS_PER_HAT,
        'obstacles': {k: {'label': v[0], 'if_then': v[1]}
                      for k, v in year_plan_mod.OBSTACLES.items()},
        'ai': _plan_ai_client() is not None,
        'saved': json.loads(saved.data) if saved else None,
        'saved_at': (saved.updated_at.isoformat() + 'Z') if saved else None,
        'trial_offer': _trial_offer(user),
    })


@app.route('/api/plan/focus-ideas', methods=['POST'])
@limiter.limit('15 per minute')
@limiter.limit('60 per hour')
def plan_focus_ideas():
    client = _plan_ai_client()
    if client is None:
        return jsonify({'ideas': [], 'unavailable': True})
    d = request.json or {}
    try:
        ideas = year_plan_mod.focus_ideas(client, d.get('area') or '', d.get('aspiration') or '',
                                          d.get('why') or '', year_plan_mod.plan_year())
    except Exception as exc:
        app.logger.error('[plan] focus ideas failed: %s', exc)
        return jsonify({'ideas': [], 'error': "Couldn't get ideas just now. Write your own, or try again."}), 502
    return jsonify({'ideas': ideas})


@app.route('/api/plan/habit-help', methods=['POST'])
@limiter.limit('15 per minute')
@limiter.limit('60 per hour')
def plan_habit_help():
    client = _plan_ai_client()
    if client is None:
        return jsonify({'too_big': False, 'note': '', 'ideas': [], 'unavailable': True})
    d = request.json or {}
    try:
        out = year_plan_mod.habit_help(client, d.get('focus') or '', d.get('aspiration') or '',
                                       d.get('habit') or '')
    except Exception as exc:
        app.logger.error('[plan] habit help failed: %s', exc)
        return jsonify({'too_big': False, 'note': '', 'ideas': [],
                        'error': "Couldn't get ideas just now."}), 502
    return jsonify(out)


@app.route('/api/plan', methods=['POST'])
@jwt_required()
def plan_save():
    user = db.session.get(User, int(get_jwt_identity()))
    if not user:
        return jsonify({'error': 'User not found'}), 404
    body = request.json or {}
    plan = year_plan_mod.clean_plan(body)
    if not plan['focuses']:
        return jsonify({'error': 'Add at least one focus first.'}), 400
    return jsonify(_apply_plan(user, plan, body.get('morning_reminder') is True, body.get('timezone')))


def _apply_plan(user, plan, morning_reminder=False, tz_name=None):
    """Turn the plan into real things in happen: hats, a goal (with
    milestones and the person's why) per focus, the habit as a repeating
    task, and the first step on its day. Saves the plan to reopen later."""
    user_id = user.id
    notes = []

    # Hats: reuse by name (any case), create the rest.
    hats = {h.name.lower(): h for h in Hat.query.filter_by(user_id=user_id).all()}
    pos = (db.session.query(db.func.max(Hat.position)).filter_by(user_id=user_id).scalar() or 0)
    created_hats = []
    for name in plan['areas']:
        if name.lower() not in hats:
            pos += 1
            h = Hat(user_id=user_id, name=name, emoji=year_plan_mod.emoji_for(name), position=pos)
            db.session.add(h)
            db.session.flush()
            hats[name.lower()] = h
            created_hats.append(name)

    year = year_plan_mod.plan_year()
    created = {'hats': created_hats, 'goals': [], 'tasks': []}
    for f in plan['focuses']:
        hat = hats[f['area'].lower()]
        why = ' '.join(x for x in (f['aspiration'], ('Why: ' + f['why']) if f['why'] else '') if x)
        active = Goal.query.filter_by(user_id=user_id, hat_id=hat.id, status='active').count()
        goal = None
        if active >= goals_mod.MAX_ACTIVE_GOALS_PER_HAT:
            notes.append(f'"{hat.name}" already has {active} active goals, so "{f["focus"]}" '
                         'was saved as tasks only. Archive one in Goals to add it.')
        else:
            goal = Goal(user_id=user_id, hat_id=hat.id, title=f['focus'][:200], why=why[:500],
                        target_date=f'{year}-12-31' if f['kind'] == 'goal' else None,
                        checkin_every_days=7)
            db.session.add(goal)
            db.session.flush()
            for i, m in enumerate(f['milestones']):
                db.session.add(GoalMilestone(goal_id=goal.id, user_id=user_id, title=m, position=i))
            created['goals'].append(goal.title)
        db.session.flush()
        first_ms = (GoalMilestone.query.filter_by(goal_id=goal.id).order_by(GoalMilestone.position).first()
                    if goal else None)

        max_pos = db.session.query(db.func.max(Task.position)).filter_by(user_id=user_id).scalar() or 0
        if f['habit']:
            if check_task_limit(user):
                notes.append(f'Task limit reached, so the habit "{f["habit"]}" wasn\'t added.')
            else:
                bits = []
                if f['small']:
                    bits.append(f"Bad-day version: {f['small']}")
                if f['if_then']:
                    bits.append(f"Plan for hard days: {f['if_then']}")
                if goal:
                    bits.append(f"Part of your goal: {goal.title}")
                max_pos += 1
                db.session.add(Task(user_id=user_id, hat_id=hat.id, description=f['habit'],
                                    recurring=f['frequency'], position=max_pos,
                                    due=f['first_step']['date'] or None,
                                    notes='\n'.join(bits)))
                created['tasks'].append(f['habit'])
        step = f['first_step']
        if step['text']:
            if check_task_limit(user):
                notes.append(f'Task limit reached, so the first step "{step["text"]}" wasn\'t added.')
            else:
                max_pos += 1
                db.session.add(Task(user_id=user_id, hat_id=hat.id, description=step['text'],
                                    position=max_pos, scheduled_date=step['date'] or None,
                                    scheduled_time=step['time'] or None,
                                    due=step['date'] or None,
                                    milestone_id=first_ms.id if first_ms else None))
                created['tasks'].append(step['text'])

    if morning_reminder:
        row = _routine_settings(user_id, create=True)
        row.morning_on = True
        tz = routines.valid_tz(tz_name)
        if tz:
            row.tz = tz

    saved = YearPlan.query.filter_by(user_id=user_id).first()
    if saved is None:
        saved = YearPlan(user_id=user_id, year=year)
        db.session.add(saved)
    saved.year = year
    saved.data = json.dumps({**plan, 'year': year})
    saved.updated_at = datetime.utcnow()
    db.session.commit()
    return {'saved': True, 'year': year, 'created': created, 'notes': notes, 'plan': plan}


# === 30-day Premium trial (card required) from /plan ===

CARD_TRIAL_DAYS = 30
_price_text_cache = {}


def _premium_price_text():
    """'A$19 a month' from Stripe, cached; falls back to the plan table."""
    price_id = os.getenv('STRIPE_PREMIUM_PRICE_ID')
    if price_id in _price_text_cache:
        return _price_text_cache[price_id]
    text_ = f"${TIERS['premium']['price']} a month"
    try:
        if stripe.api_key and price_id:
            pr = stripe.Price.retrieve(price_id)
            amount = (pr.get('unit_amount') or 0) / 100
            cur = (pr.get('currency') or '').upper()
            symbol = {'AUD': 'A$', 'USD': 'US$', 'GBP': '£', 'EUR': '€', 'NZD': 'NZ$'}.get(cur, cur + ' ')
            per = (pr.get('recurring') or {}).get('interval') or 'month'
            amt = f'{amount:.0f}' if amount == int(amount) else f'{amount:.2f}'
            text_ = f'{symbol}{amt} a {per}'
    except Exception as exc:
        app.logger.warning('[trial] price lookup failed: %s', exc)
        return text_
    _price_text_cache[price_id] = text_
    return text_


def _trial_ineligible(user):
    """Why this person can't start the card trial, or None if they can.
    Everyone who isn't paying now can, once."""
    if user is None:
        return None
    if user.card_trial_at:
        return 'You’ve already had your free Premium month.'
    if user.stripe_subscription_id and user.tier in ('pro', 'premium'):
        return 'You’re already on a paid plan.'
    if user.tier == 'premium' and not user.premium_until:
        return 'You already have Premium.'
    return None


def _trial_offer(user):
    ready = bool(stripe.api_key and os.getenv('STRIPE_PREMIUM_PRICE_ID'))
    if not ready or _trial_ineligible(user):
        return {'available': False}
    return {'available': True, 'days': CARD_TRIAL_DAYS, 'price': _premium_price_text(),
            'features': TIER_FEATURES['premium'][1:]}


def _new_plan_account(email, name):
    import secrets
    user = User(email=email, name=(name or email.split('@')[0])[:100],
                password_hash=generate_password_hash(secrets.token_urlsafe(32)),
                signup_source='plan')
    db.session.add(user)
    db.session.flush()
    db.session.add(Hat(user_id=user.id, name='Main Hat', emoji='🎩', color='#667eea', position=0))
    db.session.commit()
    return user


@app.route('/api/plan/trial', methods=['POST'])
@limiter.limit('5 per minute; 20 per hour')
def plan_trial():
    """Start the 30-day Premium trial from /plan: make the account if
    needed (signed out), set the plan up in it, and open Stripe Checkout
    with a 30-day trial. Returns the Checkout URL and a sign-in token."""
    if not (stripe.api_key and os.getenv('STRIPE_PREMIUM_PRICE_ID')):
        return jsonify({'error': 'The free month isn’t available just now.'}), 503
    body = request.json or {}
    user_id = _optional_user_id()
    user = db.session.get(User, user_id) if user_id else None
    new_account = False
    if user is None:
        email = _text(body.get('email')).lower()
        if not _EMAIL_RE.fullmatch(email) or len(email) > 120:
            return jsonify({'error': 'Please enter a valid email address.'}), 400
        if User.query.filter_by(email=email).first():
            return jsonify({'error': 'You already have a happen account with that email. '
                                     'Sign in to start your free month.', 'sign_in': True}), 409
    why_not = _trial_ineligible(user)
    if why_not:
        return jsonify({'error': why_not}), 409
    if user is None:
        user = _new_plan_account(email, (body.get('name') or '').strip())
        new_account = True
        # Their plan goes into the new account now, card or not.
        token = (body.get('claim_token') or '').strip()
        row = PendingPlan.query.filter_by(token=token, claimed_by=None).first() if token else None
        plan = year_plan_mod.clean_plan(json.loads(row.data) if row else body)
        if plan['focuses']:
            _apply_plan(user, plan, body.get('morning_reminder') is True, body.get('timezone'))
            if row:
                row.claimed_by = user.id
                db.session.commit()
    try:
        if not user.stripe_customer_id:
            customer = stripe.Customer.create(email=user.email, name=user.name)
            user.stripe_customer_id = customer.id
            db.session.commit()
        front = _frontend_url()
        meta = {'user_id': str(user.id), 'tier': 'premium', 'kind': 'plan_trial',
                'new_account': '1' if new_account else '0'}
        session = stripe.checkout.Session.create(
            customer=user.stripe_customer_id,
            mode='subscription',
            line_items=[{'price': os.getenv('STRIPE_PREMIUM_PRICE_ID'), 'quantity': 1}],
            payment_method_collection='always',
            subscription_data={'trial_period_days': CARD_TRIAL_DAYS, 'metadata': meta},
            success_url=f'{front}/plan?trial=success',
            cancel_url=f'{front}/plan?trial=cancel',
            metadata=meta,
        )
    except stripe.error.StripeError as e:
        app.logger.error('[trial] checkout failed: %s', e)
        return jsonify({'error': 'Couldn’t open checkout just now. Please try again.',
                        'token': create_access_token(identity=str(user.id))}), 502
    return jsonify({'url': session.url, 'token': create_access_token(identity=str(user.id)),
                    'user': user.to_dict(), 'new_account': new_account})


def _start_card_trial(user, subscription_id, new_account):
    """Checkout done: note the trial, and email the pass (with a set-password
    link if we made the account for them)."""
    if user.card_trial_at:
        return
    now = datetime.utcnow()
    ends = now + timedelta(days=CARD_TRIAL_DAYS)
    try:
        sub = stripe.Subscription.retrieve(subscription_id) if subscription_id else None
        if sub and sub.get('trial_end'):
            ends = datetime.utcfromtimestamp(sub['trial_end'])
    except Exception:
        pass
    user.card_trial_at, user.card_trial_ends, user.card_trial_reminded = now, ends, False
    db.session.commit()
    front = _frontend_url()
    set_url = None
    if new_account:
        tok = URLSafeTimedSerializer(app.config['JWT_SECRET_KEY']).dumps(user.email, salt='pw-set')
        set_url = f'{front}/app#reset-password?token={tok}'
    ok = _send_email(user.email, emails_mod.TRIAL_PASS_SUBJECT,
                     emails_mod.trial_pass_html(user.name, ends, _premium_price_text(),
                                                set_url, f'{front}/app', front))
    app.logger.info('[trial] pass email to user %s: %s', user.id, 'sent' if ok else 'failed')


def send_card_trial_reminders(now_utc=None):
    """Three days before the first charge, remind people it's coming and how
    to cancel. Once each."""
    now_utc = now_utc or datetime.utcnow()
    sent = 0
    users = User.query.filter(User.card_trial_ends.isnot(None),
                              User.card_trial_ends > now_utc,
                              User.card_trial_ends <= now_utc + timedelta(days=3),
                              User.stripe_subscription_id.isnot(None),
                              db.or_(User.card_trial_reminded.is_(None),
                                     User.card_trial_reminded.is_(False))).all()
    front = _frontend_url()
    for user in users:
        claimed = (User.query.filter(User.id == user.id,
                                     db.or_(User.card_trial_reminded.is_(None),
                                            User.card_trial_reminded.is_(False)))
                   .update({User.card_trial_reminded: True}, synchronize_session=False))
        db.session.commit()
        if claimed != 1:
            continue
        _send_email(user.email, emails_mod.TRIAL_REMINDER_SUBJECT,
                    emails_mod.trial_reminder_html(user.name, user.card_trial_ends, _premium_price_text(),
                                                   f'{front}/app', front))
        sent += 1
    return sent


@app.route('/api/plan/email', methods=['POST'])
@limiter.limit('5 per hour')
def plan_email():
    """Email someone their plan, with or without an account. Signed out,
    the plan is kept (60 days) so the email's link can set it up in happen
    after they sign up. The address is used only to send this email."""
    body = _body()
    email = _text(body.get('email')).lower()
    if not _EMAIL_RE.fullmatch(email) or len(email) > 120:
        return jsonify({'error': 'Please enter a valid email address.'}), 400
    plan = year_plan_mod.clean_plan(body)
    if not plan['focuses']:
        return jsonify({'error': 'Add at least one focus first.'}), 400
    name = (body.get('name') or '').strip()[:40]
    day_ago = datetime.utcnow() - timedelta(days=1)
    if PendingPlan.query.filter(PendingPlan.email == email, PendingPlan.created_at >= day_ago).count() >= 3:
        return jsonify({'error': "We've already sent a few plans to that address today."}), 429
    # Tidy up old unclaimed plans while we're here.
    PendingPlan.query.filter(PendingPlan.created_at < datetime.utcnow() - timedelta(days=60)).delete()
    import secrets
    token = secrets.token_urlsafe(24)
    year = year_plan_mod.plan_year()
    db.session.add(PendingPlan(token=token, email=email, name=name,
                               data=json.dumps({**plan, 'year': year,
                                                'morning_reminder': body.get('morning_reminder') is True,
                                                'timezone': body.get('timezone')})))
    db.session.commit()
    front = _frontend_url()
    ok, reason = _send_email_result(
        email, f"Your {year} plan",
        plan_email_html(name, plan, year, f'{front}/plan?claim={token}', front))
    if not ok:
        return jsonify({'error': "We couldn't send the email just now. Please try again in a moment.",
                        'reason': 'not_configured' if reason == 'not_configured' else 'send_failed'}), 502
    return jsonify({'sent': True, 'claim_token': token})


@app.route('/api/plan/claim', methods=['POST'])
@jwt_required()
def plan_claim():
    """Set up an emailed plan in the signed-in account (once)."""
    user = db.session.get(User, int(get_jwt_identity()))
    token = _text(_body().get('token'))
    row = PendingPlan.query.filter_by(token=token).first() if token else None
    if not user or row is None or row.created_at < datetime.utcnow() - timedelta(days=60):
        return jsonify({'error': 'That plan link has expired. You can make a new plan any time.'}), 404
    if row.claimed_by:
        return jsonify({'error': 'That plan is already set up in happen.',
                        'already': row.claimed_by == user.id}), 409
    data = json.loads(row.data or '{}')
    plan = year_plan_mod.clean_plan(data)
    result = _apply_plan(user, plan, data.get('morning_reminder') is True, data.get('timezone'))
    row.claimed_by = user.id
    db.session.commit()
    return jsonify(result)


_FRONTEND_BUILD = os.path.join(BASE_DIR, '..', 'frontend', 'build')
_HOMEPAGE_DIR   = os.path.join(BASE_DIR, '..', 'homepage')

@app.route('/robots.txt')
def robots_txt():
    return Response(
        'User-agent: *\nAllow: /\nDisallow: /api/\n',
        mimetype='text/plain',
    )

@app.route('/.well-known/security.txt')
def security_txt():
    contact = os.getenv('SECURITY_CONTACT', 'security@madehappen.com')
    canonical = os.getenv('FRONTEND_URL', 'https://www.madehappen.com')
    body = (
        f'Contact: mailto:{contact}\n'
        f'Canonical: {canonical}/.well-known/security.txt\n'
        'Preferred-Languages: en\n'
    )
    return Response(body, mimetype='text/plain')

@app.route('/')
def serve_homepage():
    return send_from_directory(_HOMEPAGE_DIR, 'index.html')

@app.route('/<path:path>')
def serve_frontend(path):
    # Never serve HTML for API paths — an /api/* URL landing here means the
    # route doesn't exist on this build (e.g. frontend newer than backend).
    if path == 'api' or path.startswith('api/'):
        return jsonify({
            'error': 'Unknown API endpoint. The server may be running an '
                     'older version — check the backend deployment.',
        }), 404
    full = os.path.join(_FRONTEND_BUILD, path)
    if os.path.isfile(full):
        return send_from_directory(_FRONTEND_BUILD, path)
    return send_from_directory(_FRONTEND_BUILD, 'app.html')


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    migrate_db()
    app.run(debug=True, port=5001)
