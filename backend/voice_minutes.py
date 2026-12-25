"""
Voice minutes: what each person can use, measured in real audio time.

Two kinds of voice:
  - "studio"   = ElevenLabs. Minutes come from, in this order:
                   1. the free trial: VOICE_TRIAL_MINUTES (default 30) within
                      VOICE_TRIAL_DAYS (default 7) of starting it, once;
                   2. Premium's STUDIO_MINUTES_PER_WEEK (default 60, resets
                      Monday 00:00 UTC);
                   3. a monthly voice add-on (Light / Regular / Daily), reset
                      on the 1st of each month (UTC);
                   4. bought top-up minutes, which never expire.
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


def trial_minutes() -> int:
    return _int_env("VOICE_TRIAL_MINUTES", 30)


def trial_days() -> int:
    return _int_env("VOICE_TRIAL_DAYS", 7)


# Monthly voice add-ons, priced by use. Each needs a recurring Stripe price,
# set in its own environment variable.
ADDONS = {
    "light":   {"name": "Voice Light",   "minutes": 120, "price_label": "A$15 a month",
                "price_env": "STRIPE_VOICE_LIGHT_PRICE_ID"},
    "regular": {"name": "Voice Regular", "minutes": 300, "price_label": "A$35 a month",
                "price_env": "STRIPE_VOICE_REGULAR_PRICE_ID"},
    "daily":   {"name": "Voice Daily",   "minutes": 540, "price_label": "A$59 a month",
                "price_env": "STRIPE_VOICE_DAILY_PRICE_ID"},
}


def addon_price_id(tier: str) -> str:
    a = ADDONS.get(tier)
    return (os.getenv(a["price_env"]) or "").strip() if a else ""


def addon_for_price(price_id: str):
    for tier in ADDONS:
        if price_id and addon_price_id(tier) == price_id:
            return tier
    return None


def addon_minutes(tier: str) -> int:
    a = ADDONS.get(tier)
    if not a:
        return 0
    return _int_env(f"VOICE_{tier.upper()}_MINUTES", a["minutes"])


def addons_offer() -> list:
    return [{"tier": t, "name": a["name"], "minutes": addon_minutes(t),
             "hours": round(addon_minutes(t) / 60, 1), "price_label": a["price_label"],
             "available": bool(addon_price_id(t))} for t, a in ADDONS.items()]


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


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.utcnow()).strftime("%Y-%m")


def next_month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.utcnow()
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (first + timedelta(days=32)).replace(day=1)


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


def _counter(VoiceMinutes, user_id, kind, period) -> float:
    row = VoiceMinutes.query.filter_by(user_id=user_id, kind=kind, period=period).first()
    return float(row.seconds or 0) if row else 0.0


def _plan(plan):
    """Who pays for this person's minutes. Without a plan (older callers and
    tests) it means Premium with nothing else."""
    p = {"premium": True, "addon": None, "trial_started": None}
    if plan:
        p.update(plan)
    return p


def trial_info(trial_started, VoiceMinutes=None, user_id=None, now=None) -> dict:
    now = now or datetime.utcnow()
    total = trial_minutes() * 60
    if not trial_started:
        return {"started": False, "active": False, "minutes": trial_minutes(),
                "days": trial_days(), "left_seconds": 0.0, "ends_at": None}
    ends = trial_started + timedelta(days=trial_days())
    used = _counter(VoiceMinutes, user_id, "b_trial", "all") if VoiceMinutes else 0.0
    active = now < ends and used < total
    return {"started": True, "active": active, "minutes": trial_minutes(),
            "days": trial_days(), "left_seconds": max(0.0, total - used) if now < ends else 0.0,
            "ends_at": ends.isoformat() + "Z"}


def buckets(VoiceMinutes, VoiceTopup, user_id, plan=None, now=None) -> list:
    """[(name, kind, period, seconds_left)] in the order minutes are used.
    Top-ups have no counter: their balance goes down instead."""
    p = _plan(plan)
    out = []
    if p["trial_started"]:
        t = trial_info(p["trial_started"], VoiceMinutes, user_id, now)
        if t["left_seconds"] > 0:
            out.append(("trial", "b_trial", "all", t["left_seconds"]))
    if p["premium"]:
        left = studio_minutes_per_week() * 60 - _counter(VoiceMinutes, user_id, "b_week", week_key(now))
        out.append(("weekly", "b_week", week_key(now), max(0.0, left)))
    if p["addon"] in ADDONS:
        left = addon_minutes(p["addon"]) * 60 - _counter(VoiceMinutes, user_id, "b_addon", month_key(now))
        out.append(("addon", "b_addon", month_key(now), max(0.0, left)))
    out.append(("topup", None, None, topup_seconds(VoiceTopup, user_id)))
    return out


def studio_remaining(VoiceMinutes, VoiceTopup, user_id: int, now=None, plan=None) -> dict:
    p = _plan(plan)
    bl = {name: left for name, _k, _p, left in buckets(VoiceMinutes, VoiceTopup, user_id, p, now)}
    used = used_seconds(VoiceMinutes, user_id, "studio", now)
    trial = trial_info(p["trial_started"], VoiceMinutes, user_id, now)
    addon = None
    if p["addon"] in ADDONS:
        addon = {"tier": p["addon"], "name": ADDONS[p["addon"]]["name"],
                 "minutes": addon_minutes(p["addon"]),
                 "left_minutes": round(bl.get("addon", 0) / 60, 1),
                 "resets_at": next_month_start(now).isoformat() + "Z"}
    # When minutes next come back by themselves. Trial and bought minutes never
    # do, so someone with only those has no date to be told.
    refills = []
    if p["premium"] and studio_minutes_per_week() > 0:
        refills.append(next_week_start(now))
    if addon and addon["minutes"] > 0:
        refills.append(next_month_start(now))
    return {
        "weekly_minutes": studio_minutes_per_week() if p["premium"] else 0,
        "used_minutes": round(used / 60, 1),
        "weekly_left_minutes": round(bl.get("weekly", 0) / 60, 1),
        "topup_minutes": round(bl.get("topup", 0) / 60, 1),
        "trial": {**trial, "left_minutes": round(trial["left_seconds"] / 60, 1)},
        "addon": addon,
        "left_seconds": sum(bl.values()),
        "has_source": bool(p["premium"] or addon or trial["active"] or bl.get("topup", 0) > 0),
        "resets_at": next_week_start(now).isoformat() + "Z",
        "refills_at": min(refills).isoformat() + "Z" if refills else None,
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
           seconds: float, chars: int, now: datetime | None = None, plan=None) -> None:
    """Add what was just played. For studio voices the time is taken from the
    trial, then Premium's weekly minutes, then the add-on, then top-ups."""
    def apply():
        row = _row(db, VoiceMinutes, user_id=user_id, kind=kind, period=period_key(kind, now))
        row.seconds = float(row.seconds or 0) + float(seconds)
        row.characters = int(row.characters or 0) + int(chars)
        if kind == "studio":
            remaining = float(seconds)
            for name, bkind, period, left in buckets(VoiceMinutes, VoiceTopup, user_id, plan, now):
                if remaining <= 0:
                    break
                take = min(left, remaining)
                if take <= 0:
                    continue
                remaining -= take
                if name == "topup":
                    top = VoiceTopup.query.filter_by(user_id=user_id).first()
                    if top is not None:
                        top.seconds = max(0.0, float(top.seconds or 0) - take)
                else:
                    c = _row(db, VoiceMinutes, user_id=user_id, kind=bkind, period=period)
                    c.seconds = float(c.seconds or 0) + take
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
