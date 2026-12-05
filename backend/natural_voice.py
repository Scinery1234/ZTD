"""
Natural voice (ElevenLabs) for reading coach replies aloud — Premium only.

The browser's built-in voice stays the default and the fallback. This adds an
optional, more natural voice from ElevenLabs, called from the server so the
API key never reaches a browser. Spending is capped by a per-user monthly
character allowance, counted only for audio that was actually produced.

Configuration (environment variables; nothing here is a secret except the key):
  ELEVENLABS_API_KEY        required to switch the feature on
  ELEVENLABS_VOICE_ID       which voice to use (from the ElevenLabs voice library)
  ELEVENLABS_MODEL          default "eleven_multilingual_v2"
  VOICE_MONTHLY_CHAR_LIMIT  per-user allowance, default 50000
"""
from __future__ import annotations

import os
from datetime import datetime

API_BASE = "https://api.elevenlabs.io/v1"
DEFAULT_MODEL = "eleven_multilingual_v2"
DEFAULT_MONTHLY_LIMIT = 50_000
MAX_CHARS_PER_REQUEST = 2_500      # one coach reply; longer text is refused
OUTPUT_FORMAT = "mp3_44100_64"     # speech, not music: half the size of 128k


def api_key() -> str:
    return (os.getenv("ELEVENLABS_API_KEY") or "").strip()


def voice_id() -> str:
    return (os.getenv("ELEVENLABS_VOICE_ID") or "").strip()


def model_id() -> str:
    return (os.getenv("ELEVENLABS_MODEL") or DEFAULT_MODEL).strip()


def monthly_limit() -> int:
    try:
        n = int(os.getenv("VOICE_MONTHLY_CHAR_LIMIT") or DEFAULT_MONTHLY_LIMIT)
    except ValueError:
        n = DEFAULT_MONTHLY_LIMIT
    return max(0, n)


def configured() -> bool:
    return bool(api_key() and voice_id())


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


def synthesize(text: str, session=None, timeout=(5, 60)):
    """Ask ElevenLabs for speech. Returns the open streaming response; the
    caller checks .status_code and streams .iter_content(). `session` lets
    tests pass a fake."""
    if session is None:
        import requests as session  # noqa: N813 — module used like a session
    return session.post(
        f"{API_BASE}/text-to-speech/{voice_id()}/stream",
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
