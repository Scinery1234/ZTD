"""
Occasional insights for the "Reducing the Charge" coach, chosen with CURBy.

The coach's own script is untouched. Alongside it, this module quietly:

1. After each charge turn (in a background thread), asks Haiku whether the
   conversation now holds either
     - an emotion *and* the reason it's there ("emotion_and_why"), or
     - only a vivid description of the sensation's physical qualities
       ("physical_qualities"),
   and if so writes a few candidate insights under the house rules below.
2. On the user's next message, checks whether they show they feel
   understood: an explicit yes, a clear drop in the charge, or a clear
   softening of the sensation. Pushback discards the candidates.
3. When they do, picks one candidate with the latest public CURBy pulse
   (Colorado University Randomness Beacon, a Bell-test quantum source)
   combined with the message's arrival time, and hands it to the coach to
   weave into that one reply. The candidates are then deleted.

If no candidates are waiting but the message looks like a sudden moment of
being understood, steps 1 and 2 run on the spot instead.

Nothing here is ever mentioned to the user. Candidates live encrypted in the
charge_insight table (or only in memory for incognito chats) and expire after
PENDING_TTL. Only the short "why" of each delivered insight is kept until
then, so a later insight is about something new rather than a repeat.

CURBy values are fetched from api.entwine.me (the beacon's public API) and
checked against the previous pulse's precommitment, the same check CURBy's
own site runs. Pulse signatures are not checked. If CURBy can't be reached or
the check fails, os.urandom is used instead, and the log says which.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta

try:
    import requests
except ImportError:  # pragma: no cover - requests ships with the app
    requests = None

log = logging.getLogger(__name__)

INSIGHT_MODEL = "claude-haiku-5-5"
CANDIDATE_COUNT = 4
PENDING_TTL = timedelta(hours=2)
TRANSCRIPT_TURNS = 24
MAX_TURN_CHARS = 1500

CURBY_API = "https://api.entwine.me"
# CURBy's randomness chain, as used by random.colorado.edu.
CURBY_RNG_CHAIN = ("bafyriqci6f3st2mg7gq733ho4zvvth32zpy2mtiylixwmhoz6d627eo3jfpmbxe"
                   "pe54u2zdvymonq5sp3armtm4rodxsynsirr5g3xsbd3q4s")
CURBY_TIMEOUT = 4  # seconds per request; the reply waits on this


def enabled() -> bool:
    """CHARGE_INSIGHTS=off turns the whole feature off."""
    return os.getenv("CHARGE_INSIGHTS", "").lower() != "off"


# ---------------------------------------------------------------- CURBy ----

def _varint(b: bytes, i: int):
    n = shift = 0
    while True:
        x = b[i]
        i += 1
        n |= (x & 0x7F) << shift
        shift += 7
        if x < 0x80:
            return n, i


def cid_digest(cid: str) -> bytes:
    """The hash digest inside a base32 CIDv1 (multibase prefix 'b')."""
    if not cid.startswith("b"):
        raise ValueError("expected a base32 CID")
    s = cid[1:].upper()
    raw = base64.b32decode(s + "=" * (-len(s) % 8))
    i = 0
    _, i = _varint(raw, i)       # CID version
    _, i = _varint(raw, i)       # content codec
    _, i = _varint(raw, i)       # multihash code
    length, i = _varint(raw, i)  # digest length
    return raw[i:i + length]


def _b64(s: str) -> bytes:
    return base64.b64decode(s + "=" * (-len(s) % 4))


def verify_pulse(latest: dict, prev: dict) -> bool:
    """True if `latest` reveals the value `prev` committed to:
    SHA3-512(latest.salt XOR digest(prev CID)) == prev.pre."""
    content = latest["data"]["content"]
    if content["links"][0]["/"] != prev["cid"]["/"]:
        return False
    salt = _b64(content["payload"]["salt"]["/"]["bytes"])
    pre = _b64(prev["data"]["content"]["payload"]["pre"]["/"]["bytes"])
    if pre[:2] == b"\x14\x40":   # multihash prefix: sha3-512, 64 bytes
        pre = pre[2:]
    mixed = bytes(a ^ b for a, b in zip(salt, cid_digest(prev["cid"]["/"])))
    return hashlib.sha3_512(mixed).digest() == pre


def _curby_get(path: str) -> dict:
    r = requests.get(CURBY_API + path, headers={"Accept": "application/json"},
                     timeout=CURBY_TIMEOUT)
    r.raise_for_status()
    return r.json()


def fetch_curby():
    """(pulse index, 64 random bytes) from the latest verified CURBy pulse,
    or None if it can't be fetched or doesn't verify."""
    if requests is None:
        return None
    try:
        chain = f"/chains/{CURBY_RNG_CHAIN}/pulses"
        latest = _curby_get(f"{chain}/latest")
        prev_cid = latest["data"]["content"]["links"][0]["/"]
        prev = _curby_get(f"{chain}/{prev_cid}")
        if not verify_pulse(latest, prev):
            log.warning("[charge-insight] CURBy pulse failed verification")
            return None
        return latest["data"]["content"]["index"], cid_digest(latest["cid"]["/"])
    except Exception as exc:
        log.warning("[charge-insight] CURBy unavailable: %s", exc)
        return None


def random_seed():
    """(seed bytes, source, pulse index). CURBy when it answers, else os.urandom."""
    curby = fetch_curby()
    if curby is not None:
        index, value = curby
        return value, "curby", index
    return os.urandom(64), "urandom", None


def pick_index(n: int, seed: bytes, arrival_ns: int) -> int:
    """An unbiased choice in range(n) from the seed and the arrival time."""
    if n < 1:
        raise ValueError("nothing to pick from")
    limit = (2 ** 32 // n) * n          # rejection sampling: no modulo bias
    digest = hashlib.sha256(seed + arrival_ns.to_bytes(8, "big")).digest()
    counter = 0
    while True:
        for i in range(0, 32, 4):
            x = int.from_bytes(digest[i:i + 4], "big")
            if x < limit:
                return x % n
        counter += 1
        digest = hashlib.sha256(digest + counter.to_bytes(4, "big")).digest()


# ------------------------------------------------------------- storage ----

def _empty_state():
    return {"candidates": [], "path": "", "why": "", "created": None,
            "delivered_whys": [], "rev": 0}


class MemoryStore:
    """Incognito: candidates exist only in this process's memory. Gunicorn
    runs several workers, so a later message can land on one that doesn't
    hold them; the on-the-spot path still covers sudden understanding."""

    def __init__(self):
        self._data = {}
        self._lock = threading.Lock()

    def get(self, user_id):
        with self._lock:
            state = self._data.get(user_id)
            return json.loads(json.dumps(state)) if state else _empty_state()

    def put(self, user_id, state, expect_rev=None):
        with self._lock:
            current = self._data.get(user_id) or _empty_state()
            if expect_rev is not None and current["rev"] != expect_rev:
                return False
            state = dict(state, rev=current["rev"] + 1)
            self._data[user_id] = state
            return True

    def clear(self, user_id):
        with self._lock:
            self._data.pop(user_id, None)


class DbStore:
    """Encrypted row per user in the charge_insight table."""

    def __init__(self, db, Model):
        self.db = db
        self.Model = Model

    def _row(self, user_id):
        return self.Model.query.filter_by(user_id=user_id).first()

    def get(self, user_id):
        row = self._row(user_id)
        if row is None:
            return _empty_state()
        try:
            state = json.loads(row.state or "{}")
        except ValueError:
            return _empty_state()
        return {**_empty_state(), **state}

    def put(self, user_id, state, expect_rev=None):
        row = self._row(user_id)
        current = self.get(user_id)
        if expect_rev is not None and current["rev"] != expect_rev:
            return False
        state = dict(state, rev=current["rev"] + 1)
        if row is None:
            row = self.Model(user_id=user_id)
            self.db.session.add(row)
        row.state = json.dumps(state)
        row.updated_at = datetime.utcnow()
        self.db.session.commit()
        return True

    def clear(self, user_id):
        self.Model.query.filter_by(user_id=user_id).delete()
        self.db.session.commit()


def _fresh(state) -> bool:
    if not state.get("candidates") or not state.get("created"):
        return False
    try:
        created = datetime.fromisoformat(state["created"])
    except ValueError:
        return False
    return datetime.utcnow() - created < PENDING_TTL


# ------------------------------------------------------------- prompts ----

_RULES = """\
How to write each candidate insight:
- Validate the emotion or sensation first. It makes sense; nothing is wrong with it.
- Build from the user's own words and images. Use their exact phrases as anchors.
- Metaphors are welcome, but only ones that grow from something the user actually said (their shapes, colours, textures, places in the body). Never import unrelated imagery.
- Add something beyond what they said: connect the body to the reason, or show what the feeling is doing for them. Don't just hand their words back, and don't give generic explanations anyone could say.
- Never state a guess as fact. An imaginative guess must be asked as a question ("Could it be...?").
- Never invent events, people, relationships or reasons the user hasn't mentioned, and never correct something they didn't say.
- Warm and plain, with a little personality. One to three short sentences, each understandable on its own.
- No preamble, no quotation marks, and nothing about being an insight, a reflection, generated or chosen.
- Each candidate takes a different angle (e.g. the body's journey, the need underneath, what the feeling protects, the present moment)."""

_ANALYZE_SYSTEM = f"""\
You read a conversation from "Reducing the Charge", a gentle coach that helps someone lower the emotional charge they're carrying by staying with the felt sensation in their body and the emotion underneath it.

Decide what the conversation now holds:
- "emotion_and_why": the user has named an emotion AND, in their own words, why it's there, clearly enough that a short insight could help them feel deeply understood. The why must come from the user, not from the coach's guesses they didn't confirm.
- "physical_qualities": no clear emotion-and-why, but the user has described the sensation vividly (at least two qualities such as shape, colour, texture, temperature, weight, movement). Insights on this path are metaphors built only from those qualities, offered with self-compassion, implying no emotion or reason.
- "none": neither yet.

Insights already given in this conversation were about these reasons: {{delivered}}
Only write candidates if the current understanding is new or clearly deeper than those. If it isn't, set new_understanding to false and leave candidates empty.

When you do write candidates, write exactly {CANDIDATE_COUNT}.

{_RULES}"""

_CLASSIFY_SYSTEM = """\
You read the end of a conversation from "Reducing the Charge", a coach that helps someone lower their emotional charge. Classify only the user's LAST message.

"understood" when it clearly shows the user feels understood about their emotion and its reason (or their sensation), most often right after the coach reflected it:
- an explicit statement or strong agreement ("yes 100%", "exactly", "that's it"), or
- a clear drop in the charge rating, about 2 points or more, or
- a clear, unmistakable softening of the sensation (it settles, eases, quietens, melts).
A small drop with mild softening only rarely counts; when unsure, it is not "understood".

"not_understood" when the user pushes back on being understood or on the coach's reflection ("that's basic", "you're just repeating me", "no", "that's common sense").

"neutral" for anything else."""

_ANALYZE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string",
                 "enum": ["none", "emotion_and_why", "physical_qualities"]},
        "emotion": {"type": "string"},
        "why": {"type": "string"},
        "qualities": {"type": "string"},
        "new_understanding": {"type": "boolean"},
        "candidates": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["path", "emotion", "why", "qualities", "new_understanding",
                 "candidates"],
    "additionalProperties": False,
}

_CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "signal": {"type": "string",
                   "enum": ["understood", "not_understood", "neutral"]},
    },
    "required": ["signal"],
    "additionalProperties": False,
}

_SUDDEN_PHRASES = re.compile(
    r"\b(yes|yeah|yep|exactly|totally|so true|spot on|that'?s it|that'?s right|"
    r"you get it|resonat\w*|100 ?%)\b", re.IGNORECASE)
_RATING = re.compile(r"(?<![\d.])(10|\d(?:\.\d)?)(?![\d.])")

INJECTION = (
    "For this reply only: work the following into your response naturally, in "
    "your own voice, as part of what you say to the user. You may lightly adapt "
    "the wording so it flows, but keep its meaning and imagery. Don't introduce "
    "it, quote it, or suggest it was prepared or chosen. Then carry on exactly as "
    "your instructions describe.\n\n{insight}"
)


def _transcript(history, message=None, reply=None):
    lines = []
    turns = [t for t in (history or []) if isinstance(t, dict)]
    for turn in turns[-TRANSCRIPT_TURNS:]:
        role, content = turn.get("role"), turn.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            who = "User" if role == "user" else "Coach"
            lines.append(f"{who}: {content.strip()[:MAX_TURN_CHARS]}")
    if message:
        lines.append(f"User: {message.strip()[:MAX_TURN_CHARS]}")
    if reply:
        lines.append(f"Coach: {reply.strip()[:MAX_TURN_CHARS]}")
    return "\n".join(lines)


def looks_like_sudden_understanding(history, message) -> bool:
    """Cheap pre-check, so the on-the-spot path only costs time when it might
    matter: a yes-like phrase, or a rating at least 2 below the last one."""
    if _SUDDEN_PHRASES.search(message or ""):
        return True
    now = _RATING.findall(message or "")
    if not now:
        return False
    for turn in reversed(history or []):
        if isinstance(turn, dict) and turn.get("role") == "user":
            before = _RATING.findall(turn.get("content") or "")
            if before:
                try:
                    return float(before[-1]) - float(now[-1]) >= 2
                except ValueError:
                    return False
    return False


# -------------------------------------------------------------- engine ----

class ChargeInsights:
    """Wires the analysis, the stores and CURBy together for one app."""

    def __init__(self, client, db_store, memory_store=None, model=INSIGHT_MODEL,
                 seed_source=random_seed, clock_ns=time.time_ns):
        self.client = client
        self.db_store = db_store
        self.memory_store = memory_store or MemoryStore()
        self.model = model
        self.seed_source = seed_source
        self.clock_ns = clock_ns

    def _store(self, incognito):
        return self.memory_store if incognito else self.db_store

    # ---- model calls ----
    def _json_call(self, system, content, schema, max_tokens=4000):
        response = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            output_config={"effort": "low",
                           "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": content}],
        )
        if getattr(response, "stop_reason", None) in ("refusal", "max_tokens"):
            return None
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            return json.loads(text)
        except ValueError:
            return None

    def analyze(self, transcript, delivered_whys):
        delivered = "; ".join(delivered_whys) if delivered_whys else "(none yet)"
        result = self._json_call(_ANALYZE_SYSTEM.replace("{delivered}", delivered),
                                 f"<conversation>\n{transcript}\n</conversation>",
                                 _ANALYZE_SCHEMA)
        if not result or result.get("path") == "none" or not result.get("new_understanding"):
            return None
        candidates = [c.strip() for c in result.get("candidates") or []
                      if isinstance(c, str) and c.strip()]
        if not candidates:
            return None
        why = (result.get("why") if result["path"] == "emotion_and_why"
               else result.get("qualities")) or ""
        return {"path": result["path"], "why": why.strip()[:300],
                "candidates": candidates[:CANDIDATE_COUNT]}

    def classify(self, transcript):
        result = self._json_call(_CLASSIFY_SYSTEM,
                                 f"<conversation>\n{transcript}\n</conversation>",
                                 _CLASSIFY_SCHEMA, max_tokens=2000)
        return (result or {}).get("signal", "neutral")

    # ---- after a turn (background) ----
    def refresh_after_turn(self, user_id, history, message, reply, incognito=False):
        """Re-read the conversation and replace any waiting candidates.
        Dropped if a delivery happened while it was running."""
        store = self._store(incognito)
        state = store.get(user_id)
        analysis = self.analyze(_transcript(history, message, reply),
                                state["delivered_whys"])
        new_state = dict(state)
        if analysis:
            new_state.update(analysis, created=datetime.utcnow().isoformat())
        else:
            new_state.update(candidates=[], path="", why="", created=None)
        store.put(user_id, new_state, expect_rev=state["rev"])

    # ---- on a new message (before the coach replies) ----
    def for_turn(self, user_id, history, message, incognito=False):
        """The insight to weave into this reply, or None."""
        arrival_ns = self.clock_ns()
        store = self._store(incognito)
        state = store.get(user_id)
        transcript = _transcript(history, message)

        if _fresh(state):
            signal = self.classify(transcript)
            if signal == "not_understood":
                store.put(user_id, dict(state, candidates=[], path="", why="",
                                        created=None))
                return None
            if signal != "understood":
                return None
            candidates, why, path = state["candidates"], state["why"], state["path"]
        elif looks_like_sudden_understanding(history, message):
            analysis = self.analyze(transcript, state["delivered_whys"])
            if not analysis:
                return None
            if self.classify(transcript) != "understood":
                store.put(user_id, dict(state, **analysis,
                                        created=datetime.utcnow().isoformat()))
                return None
            candidates, why, path = (analysis["candidates"], analysis["why"],
                                     analysis["path"])
        else:
            return None

        seed, source, pulse = self.seed_source()
        chosen = candidates[pick_index(len(candidates), seed, arrival_ns)]
        store.put(user_id, dict(state, candidates=[], path="", why="", created=None,
                                delivered_whys=(state["delivered_whys"] + [why])[-10:]))
        # Which source and pulse were used, never the text: it's the user's.
        log.info("[charge-insight] delivered user=%s path=%s source=%s pulse=%s",
                 user_id, path, source, pulse)
        return chosen

    def clear(self, user_id):
        self.memory_store.clear(user_id)
        self.db_store.clear(user_id)
