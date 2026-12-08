"""
Natural voice (ElevenLabs) for reading coach replies aloud — Premium only.

The browser's built-in voice stays the default and the fallback. This adds an
optional, more natural voice from ElevenLabs, called from the server so the
API key never reaches a browser. Spending is capped by a per-user monthly
character allowance, counted only for audio that was actually produced.

Configuration (environment variables; nothing here is a secret except the key):
  ELEVENLABS_API_KEY        required to switch the feature on
  ELEVENLABS_VOICES         several voices people can choose between, as
                            "Name: voice_id, Name: voice_id" (commas or new lines)
  ELEVENLABS_VOICE_ID       or just one voice (used when ELEVENLABS_VOICES is unset)
  ELEVENLABS_MODEL          default "eleven_multilingual_v2"
  VOICE_MONTHLY_CHAR_LIMIT  per-user allowance, default 50000
"""
from __future__ import annotations

import os
import re
from datetime import datetime

API_BASE = "https://api.elevenlabs.io/v1"
DEFAULT_MODEL = "eleven_multilingual_v2"
DEFAULT_MONTHLY_LIMIT = 50_000
MAX_CHARS_PER_REQUEST = 2_500      # one coach reply; longer text is refused
OUTPUT_FORMAT = "mp3_44100_64"     # speech, not music: half the size of 128k


def api_key() -> str:
    return (os.getenv("ELEVENLABS_API_KEY") or "").strip()


def voices() -> list:
    """The voices on offer, in order; the first is the default. Each is
    {"id", "name"}. Voice ids aren't secret — they only work with our key."""
    out, seen = [], set()
    raw = os.getenv("ELEVENLABS_VOICES") or ""
    for n, item in enumerate(re.split(r"[,\n;]+", raw), 1):
        item = item.strip().strip('"\'')
        if not item:
            continue
        m = re.match(r"^(.*?)\s*[:=]\s*([A-Za-z0-9]{10,})$", item)
        name, vid = (m.group(1).strip(), m.group(2)) if m else ("", item)
        if not re.fullmatch(r"[A-Za-z0-9]{10,}", vid) or vid in seen:
            continue
        seen.add(vid)
        out.append({"id": vid, "name": name or f"Voice {n}"})
    if not out:
        single = (os.getenv("ELEVENLABS_VOICE_ID") or "").strip().strip('"\'')
        if single:
            out.append({"id": single, "name": "Default"})
    return out


def voices_diagnostics() -> dict:
    """For /api/health: where the voice list came from and what couldn't be
    read — names only, never anything secret."""
    raw = os.getenv("ELEVENLABS_VOICES")
    entries = [e.strip() for e in re.split(r"[,\n;]+", raw or "") if e.strip()]
    parsed = [v for v in voices()] if raw else []
    skipped = []
    for e in entries:
        tail = e.strip().strip('"\'')
        if not re.search(r"[A-Za-z0-9]{10,}$", tail):
            skipped.append(tail[:40])
    single = bool((os.getenv("ELEVENLABS_VOICE_ID") or "").strip())
    from_list = bool(raw and any(v["name"] != "Default" or raw for v in parsed) and
                     len(entries) > len(skipped))
    return {
        "voices_setting_found": raw is not None,
        "voices_entries_read": len(entries) - len(skipped) if raw else 0,
        "voices_entries_skipped": skipped[:5],
        "voice_id_setting_found": single,
        "voice_source": ("ELEVENLABS_VOICES" if from_list
                         else "ELEVENLABS_VOICE_ID" if single else None),
    }


def voice_id(choice: str | None = None) -> str:
    """The voice to use: `choice` if it's one of ours, else the default."""
    vs = voices()
    if not vs:
        return ""
    for v in vs:
        if choice and v["id"] == choice:
            return v["id"]
    return vs[0]["id"]


# The last refusal from ElevenLabs, for /api/health and the voice menu.
last_error = {"status": None, "code": None, "message": None, "hint": None, "at": None}

_HINTS = {
    "invalid_api_key": "The ElevenLabs key is wrong or was revoked — check ELEVENLABS_API_KEY.",
    "missing_permissions": "The ElevenLabs key doesn't allow Text to Speech — edit the key and enable it.",
    "voice_not_found": "A voice id is wrong, or the voice isn't in your ElevenLabs 'My Voices'.",
    "paid_plan_required": "That voice needs a paid ElevenLabs plan (library voices can't be used through the API on the free plan).",
    "quota_exceeded": "Your ElevenLabs credits are used up for this period (or the key's credit limit was reached).",
    "detected_unusual_activity": "ElevenLabs paused free-tier API use on this account — a paid plan lifts it.",
}


def note_error(status: int, body_text: str):
    """Remember why ElevenLabs refused, in a form safe to show anyone."""
    import json
    code, message = None, None
    try:
        detail = json.loads(body_text or "{}").get("detail")
        if isinstance(detail, dict):
            code, message = detail.get("status"), detail.get("message")
        elif isinstance(detail, str):
            message = detail
    except Exception:
        message = (body_text or "")[:200] or None
    if not code:
        code = {401: "invalid_api_key", 402: "paid_plan_required", 404: "voice_not_found",
                429: "rate_limited"}.get(status)
    hint = _HINTS.get(code or "") or (
        "ElevenLabs is busy — try again in a moment." if status in (429, 500, 502, 503) else None)
    last_error.update(status=status, code=code, message=(message or "")[:300] or None,
                      hint=hint, at=datetime.utcnow().isoformat(timespec="seconds") + "Z")
    return last_error


# Below this many characters left, the natural voice counts as used up for
# the month: roughly one reply, so nobody gets a voice that fails every time.
MIN_REMAINING = 600

# ElevenLabs refusals that mean the whole account can't speak right now (not
# just one voice). While one of these is recent, stop offering the natural
# voice instead of failing — and falling back — on every single reply.
ACCOUNT_WIDE = {"quota_exceeded", "invalid_api_key", "missing_permissions",
                "detected_unusual_activity"}
ACCOUNT_PAUSE_SECONDS = 15 * 60


def account_paused(now: datetime | None = None) -> bool:
    if last_error.get("code") not in ACCOUNT_WIDE or not last_error.get("at"):
        return False
    try:
        at = datetime.fromisoformat(last_error["at"].rstrip("Z"))
    except ValueError:
        return False
    return ((now or datetime.utcnow()) - at).total_seconds() < ACCOUNT_PAUSE_SECONDS


def model_id() -> str:
    return (os.getenv("ELEVENLABS_MODEL") or DEFAULT_MODEL).strip()


def monthly_limit() -> int:
    try:
        n = int(os.getenv("VOICE_MONTHLY_CHAR_LIMIT") or DEFAULT_MONTHLY_LIMIT)
    except ValueError:
        n = DEFAULT_MONTHLY_LIMIT
    return max(0, n)


def configured() -> bool:
    return bool(api_key() and voices())


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.utcnow()).strftime("%Y-%m")


def used_this_month(VoiceUsage, user_id: int, now: datetime | None = None) -> int:
    row = VoiceUsage.query.filter_by(user_id=user_id, month=month_key(now)).first()
    return int(row.characters or 0) if row else 0


def add_usage(db, VoiceUsage, user_id: int, chars: int, now: datetime | None = None) -> int:
    """Record characters spent this month; returns the new total."""
    month = month_key(now)
    row = VoiceUsage.query.filter_by(user_id=user_id, month=month).first()
    if row is None:
        row = VoiceUsage(user_id=user_id, month=month, characters=0)
        db.session.add(row)
    row.characters = int(row.characters or 0) + int(chars)
    try:
        db.session.commit()
    except Exception:
        # Two requests created this month's row at once: add to the winner's.
        db.session.rollback()
        row = VoiceUsage.query.filter_by(user_id=user_id, month=month).first()
        row.characters = int(row.characters or 0) + int(chars)
        db.session.commit()
    return int(row.characters)


def clean_text(text: str) -> str:
    """Plain words only: no markdown emphasis, no runs of whitespace."""
    t = (text or "").replace("**", "").replace("__", "")
    return " ".join(t.split())


def synthesize(text: str, session=None, timeout=(5, 60), voice: str | None = None):
    """Ask ElevenLabs for speech. Returns the open streaming response; the
    caller checks .status_code and streams .iter_content(). `session` lets
    tests pass a fake."""
    if session is None:
        import requests as session  # noqa: N813 — module used like a session
    return session.post(
        f"{API_BASE}/text-to-speech/{voice_id(voice)}/stream",
        params={"output_format": OUTPUT_FORMAT},
        headers={"xi-api-key": api_key(), "accept": "audio/mpeg",
                 "content-type": "application/json"},
        json={
            "text": text,
            "model_id": model_id(),
            # Calm and steady suits coaching; a touch of style keeps it warm.
            "voice_settings": {"stability": 0.55, "similarity_boost": 0.75,
                               "style": 0.15, "use_speaker_boost": True},
        },
        stream=True,
        timeout=timeout,
    )
