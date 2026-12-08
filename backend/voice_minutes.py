"""
Voice minutes: what each person can use, measured in real audio time.

Two kinds of voice:
  - "studio"   = ElevenLabs. Premium includes STUDIO_MINUTES_PER_WEEK
                 (default 60, resets Monday 00:00 UTC). Bought top-up minutes
                 are used after that and never expire.
  - "standard" = a cheaper provider, when one is added. STANDARD_MINUTES_PER_DAY
                 (default 120) is already tracked so the limit is ready.
                 Until then "standard" is the device's own voice: free, no limit.

Minutes are measured from the audio actually sent (the MP3 is a fixed
64 kbit/s, so bytes -> seconds exactly), so people are charged for what they
heard. Characters are recorded too, because that is what ElevenLabs bills —
the pair gives real credits-per-minute figures for pricing.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

MP3_KBPS = 64                    # matches natural_voice.OUTPUT_FORMAT (mp3_44100_64)
CHARS_PER_SECOND = 15.0          # ~900 characters a minute at normal speed
MIN_SECONDS_TO_OFFER = 40        # below this, the studio voice counts as used up


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name) or default))
    except ValueError:
        return default


def studio_minutes_per_week() -> int:
    return _int_env("STUDIO_MINUTES_PER_WEEK", 60)


def standard_minutes_per_day() -> int:
    return _int_env("STANDARD_MINUTES_PER_DAY", 120)


def topup_minutes() -> int:
    return _int_env("VOICE_TOPUP_MINUTES", 60)


def topup_price_id() -> str:
    return (os.getenv("STRIPE_VOICE_TOPUP_PRICE_ID") or "").strip()


def topup_price_label() -> str:
    return (os.getenv("VOICE_TOPUP_PRICE_LABEL") or "").strip()


# ── Periods ──
def week_key(now: datetime | None = None) -> str:
    y, w, _ = (now or datetime.utcnow()).isocalendar()
    return f"{y}-W{w:02d}"


def day_key(now: datetime | None = None) -> str:
    return (now or datetime.utcnow()).strftime("%Y-%m-%d")


def next_week_start(now: datetime | None = None) -> datetime:
    now = now or datetime.utcnow()
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday + timedelta(days=7)


def period_key(kind: str, now: datetime | None = None) -> str:
    return week_key(now) if kind == "studio" else day_key(now)


def seconds_for_bytes(n: int) -> float:
    return (n * 8) / (MP3_KBPS * 1000)


def estimate_seconds(chars: int) -> float:
    return chars / CHARS_PER_SECOND


# ── Reading balances ──
def used_seconds(VoiceMinutes, user_id: int, kind: str, now: datetime | None = None) -> float:
    row = VoiceMinutes.query.filter_by(user_id=user_id, kind=kind,
                                       period=period_key(kind, now)).first()
    return float(row.seconds or 0) if row else 0.0


def topup_seconds(VoiceTopup, user_id: int) -> float:
    row = VoiceTopup.query.filter_by(user_id=user_id).first()
    return float(row.seconds or 0) if row else 0.0


def studio_remaining(VoiceMinutes, VoiceTopup, user_id: int, now=None) -> dict:
    allowance = studio_minutes_per_week() * 60
    used = used_seconds(VoiceMinutes, user_id, "studio", now)
    weekly_left = max(0.0, allowance - used)
    bought = topup_seconds(VoiceTopup, user_id)
    return {
        "weekly_minutes": studio_minutes_per_week(),
        "used_minutes": round(used / 60, 1),
        "weekly_left_minutes": round(weekly_left / 60, 1),
        "topup_minutes": round(bought / 60, 1),
        "left_seconds": weekly_left + bought,
        "resets_at": next_week_start(now).isoformat() + "Z",
    }


# ── Recording use ──
def _row(db, Model, **keys):
    row = Model.query.filter_by(**keys).first()
    if row is None:
        row = Model(**keys)
        for k in ("seconds", "characters"):
            if hasattr(row, k) and getattr(row, k) is None:
                setattr(row, k, 0)
        db.session.add(row)
    return row


def record(db, VoiceMinutes, VoiceTopup, user_id: int, kind: str,
           seconds: float, chars: int, now: datetime | None = None) -> None:
    """Add what was just played. For studio voices, anything past the weekly
    allowance comes out of bought top-up minutes."""
    def apply():
        row = _row(db, VoiceMinutes, user_id=user_id, kind=kind, period=period_key(kind, now))
        before = float(row.seconds or 0)
        row.seconds = before + float(seconds)
        row.characters = int(row.characters or 0) + int(chars)
        if kind == "studio":
            allowance = studio_minutes_per_week() * 60
            over = max(0.0, row.seconds - max(allowance, before))
            if over > 0:
                top = VoiceTopup.query.filter_by(user_id=user_id).first()
                if top is not None:
                    top.seconds = max(0.0, float(top.seconds or 0) - over)
        db.session.commit()
    try:
        apply()
    except Exception:
        # Two replies finished at once and both created this period's row.
        db.session.rollback()
        apply()


def add_topup(db, VoiceTopup, VoiceTopupPurchase, user_id: int, minutes: int, ref: str) -> bool:
    """Credit bought minutes once per payment (Stripe may resend webhooks)."""
    if VoiceTopupPurchase.query.filter_by(ref=ref).first():
        return False
    db.session.add(VoiceTopupPurchase(ref=ref, user_id=user_id, minutes=minutes,
                                      created_at=datetime.utcnow()))
    top = _row(db, VoiceTopup, user_id=user_id)
    top.seconds = float(top.seconds or 0) + minutes * 60
    db.session.commit()
    return True


# ── Owner's report: what voice actually costs ──
def credits_per_char(model: str) -> float:
    override = os.getenv("ELEVENLABS_CREDITS_PER_CHAR")
    if override:
        try:
            return float(override)
        except ValueError:
            pass
    m = (model or "").lower()
    return 0.5 if ("flash" in m or "turbo" in m) else 1.0


def report(VoiceMinutes, model: str, days: int = 30, now: datetime | None = None) -> dict:
    now = now or datetime.utcnow()
    since_week = week_key(now - timedelta(days=days))
    rows = VoiceMinutes.query.filter_by(kind="studio").all()
    rows = [r for r in rows if r.period >= since_week]
    seconds = sum(float(r.seconds or 0) for r in rows)
    chars = sum(int(r.characters or 0) for r in rows)
    cpc = credits_per_char(model)
    per_user = {}
    for r in rows:
        u = per_user.setdefault(r.user_id, {"user_id": r.user_id, "minutes": 0.0})
        u["minutes"] += float(r.seconds or 0) / 60
    top = sorted(per_user.values(), key=lambda u: -u["minutes"])[:20]
    for u in top:
        u["minutes"] = round(u["minutes"], 1)
    minutes = seconds / 60
    return {
        "period_days": days,
        "since_week": since_week,
        "studio_minutes": round(minutes, 1),
        "characters": chars,
        "characters_per_minute": round(chars / minutes) if minutes else None,
        "credits_per_character": cpc,
        "estimated_credits": round(chars * cpc),
        "estimated_credits_per_audio_hour": round(chars / minutes * 60 * cpc) if minutes else None,
        "users": len(per_user),
        "top_users": top,
    }
