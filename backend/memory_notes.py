"""
Persistent memory notes for the AI hub, modeled on how ChatGPT ("saved
memories" / the bio tool) and Claude (the memory tool) handle memory:

- The MODEL writes memory, mid-conversation, through explicit tools
  (memory_save / memory_update / memory_delete) — mirroring OpenAI's bio tool
  and Claude's create/str_replace/delete memory commands.
- Notes are short, dated, third-person facts ("User is preparing for ...").
- EVERY conversation (any coach, the task assistant, any session) gets the
  full note list injected into the system prompt — the equivalent of
  ChatGPT's "Model Set Context" block — so continuity works across and
  between conversations without retrieval infrastructure.
- The model curates: guidance tells it to update or delete notes that have
  become stale, exactly like Claude's memory-tool prompting.
- The user stays in control: notes are listed and deletable via
  /api/coach/memory and the hub's Memory panel.

This module is shared by coaching.py and ai_chat.py. It holds no Flask/DB
imports of its own — callers pass in `db` and the CoachMemory model class.
"""
from __future__ import annotations

import os
from datetime import datetime

try:
    import scheduling as _sched
except ImportError:  # loaded standalone (no backend/ on sys.path)
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        'scheduling', os.path.join(os.path.dirname(__file__), 'scheduling.py'))
    _sched = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_sched)

MAX_MEMORY_NOTES = 40      # per user; oldest are trimmed when exceeded
NOTE_MAX_CHARS = 500

# Human labels for note provenance shown to the model and in the UI.
SOURCE_LABELS = {
    "": "Task Assistant",
    "assistant": "Task Assistant",
    "guide": "Main Coach",
    "recovery": "Recovery Coach",
    "cbt": "CBT Coach",
    "action": "Action Coach",
    "exec": "Executive Function Coach",
    "charge": "Reducing the Charge",
    "clarity": "Clarity Compass",
    "newyear": "Fresh Start (New Year)",
}

MEMORY_TOOLS = [
    {
        "name": "memory_save",
        "description": (
            "Save one or more short, durable notes to your persistent memory "
            "about this user. Memory is shared across every coach and the task "
            "assistant, and across all future conversations. Write each note in "
            "third person, one self-contained fact per note (e.g. \"User is "
            "preparing for a job interview at the end of July.\"). Always save "
            "when the user explicitly asks you to remember something."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "notes": {
                    "type": "array",
                    "description": "Notes to remember.",
                    "items": {"type": "string"},
                }
            },
            "required": ["notes"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_update",
        "description": (
            "Rewrite an existing memory note that has become outdated or "
            "imprecise. Reference the note's id from the memory list in your "
            "context."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "The note id to rewrite."},
                "content": {"type": "string", "description": "The new note text."},
            },
            "required": ["id", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_delete",
        "description": (
            "Delete memory notes that are wrong, stale, or that the user asks "
            "you to forget. Reference note ids from the memory list in your "
            "context."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "ids": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["ids"],
            "additionalProperties": False,
        },
    },
]

MEMORY_GUIDANCE = (
    "\n\nMEMORY: You have persistent memory that carries across all "
    "conversations with this user — every coach and the task assistant share "
    "it. Your saved notes appear below; consult them before responding and "
    "use them naturally for continuity (reference what you know when it "
    "helps; never recite the list or announce that you are using memory).\n"
    "- Save (memory_save): durable, useful facts — ongoing goals and "
    "projects, preferences, life context, recurring themes, approaches that "
    "helped, commitments made. Third person, one fact per note. Always save "
    "when the user says something like 'remember that...'.\n"
    "- Curate (memory_update / memory_delete): when a note is outdated, "
    "rewrite it; when it is wrong or the user asks you to forget something, "
    "delete it and confirm briefly.\n"
    "- Do NOT save: passing moods, one-off details, anything the user asks "
    "you not to keep, or sensitive disclosures (health, crisis content) "
    "unless the user explicitly asks you to remember them.\n"
    "\nTIME AND RELEVANCE: every note says how long ago it was saved (and "
    "updated). Weigh it by its age and kind before you rely on it:\n"
    "- Some things last: jobs, family, long-running goals, preferences, "
    "diagnoses, values. Older notes like these usually still hold.\n"
    "- Some things pass: illness and injuries, a bad week, energy and mood, "
    "deadlines that have gone by, plans for a specific day. Don't assume one "
    "of these still applies once days or weeks have passed — if it matters, "
    "ask lightly ('Are you over that flu now?') rather than presuming.\n"
    "- What the user tells you now beats anything older, in memory or in "
    "another conversation. If they correct something ('I don't have the flu "
    "any more'), update or delete the note that said otherwise straight "
    "away; if the outdated fact came from another conversation rather than a "
    "note, save a short dated note recording the change ('User has recovered "
    "from the flu') so every other coach stops relying on the old version. "
    "This is the one time saving something health-related is right without "
    "being asked: it replaces a stale fact rather than adding a new one.\n"
    "- Never tell the user something is happening now just because a note "
    "or an old conversation said so."
)


MEMORY_TOOL_NAMES = frozenset(t["name"] for t in MEMORY_TOOLS)

INCOGNITO_NOTE = (
    "\n\nINCOGNITO: The user has made this conversation private. Nothing "
    "from it will be saved — not the conversation itself, and not to memory "
    "(you have no memory tools here). You can still use what you already "
    "know about them below. Don't promise to remember anything from this "
    "chat; if they ask you to, say gently that it's private and they can "
    "turn incognito off if they want it kept. Task changes they ask for "
    "still happen as normal."
)


def memory_snapshot(CoachMemory, user_id, tz_name=None, now_utc=None):
    """The 'Model Set Context'-style block injected into the system prompt.

    Each note carries how long ago it was saved, and when it was last
    rewritten, in words on the user's calendar ("saved 12 days ago, Mon 23
    Nov"). Bare dates left the model to do the arithmetic, which it does
    badly — a three-week-old note about having the flu read as current.
    """
    notes = (CoachMemory.query.filter_by(user_id=user_id)
             .order_by(CoachMemory.created_at, CoachMemory.id).all())
    if not notes:
        return "  (no saved memories yet)"
    lines = []
    for n in notes:
        when = f"saved {_sched.stamp(n.created_at, tz_name, now_utc)}"
        updated = getattr(n, "updated_at", None)
        if updated:
            when += f"; updated {_sched.stamp(updated, tz_name, now_utc)}"
        src = SOURCE_LABELS.get(n.coach_id or "", n.coach_id or "")
        lines.append(f"  [#{n.id} · {when} · {src}] {n.content}")
    return "\n".join(lines)


def memory_prompt_block(CoachMemory, user_id, tz_name=None, now_utc=None):
    return (
        f"{MEMORY_GUIDANCE}\n\nSaved memories (oldest first):\n"
        f"{memory_snapshot(CoachMemory, user_id, tz_name, now_utc)}"
    )


def handle_memory_tool(db, CoachMemory, user, source_id, name, args):
    """Execute a memory tool call. Returns a result dict, or None if `name`
    isn't a memory tool (so callers can fall through to their own tools)."""
    if name == "memory_save":
        return _save(db, CoachMemory, user, source_id, args)
    if name == "memory_update":
        return _update(db, CoachMemory, user, args)
    if name == "memory_delete":
        return _delete(db, CoachMemory, user, args)
    return None


def _save(db, CoachMemory, user, source_id, args):
    notes = [(_n or "").strip()[:NOTE_MAX_CHARS] for _n in (args.get("notes") or [])]
    notes = [n for n in notes if n]
    saved_ids = []
    for content in notes:
        row = CoachMemory(user_id=user.id, coach_id=(source_id or ""),
                          content=content, created_at=datetime.utcnow())
        db.session.add(row)
        db.session.flush()
        saved_ids.append(row.id)

    # Keep the store bounded: trim the oldest notes beyond the cap.
    trimmed = []
    overflow = (CoachMemory.query.filter_by(user_id=user.id)
                .order_by(CoachMemory.created_at.desc(), CoachMemory.id.desc())
                .offset(MAX_MEMORY_NOTES).all())
    for old in overflow:
        trimmed.append(old.id)
        db.session.delete(old)
    db.session.commit()

    result = {"saved_ids": saved_ids, "saved_count": len(saved_ids)}
    if trimmed:
        result["trimmed_oldest_ids"] = trimmed
        result["note"] = ("Memory is at capacity; the oldest notes were removed. "
                          "Prefer memory_update / memory_delete to keep it current.")
    return {"content": result}


def _update(db, CoachMemory, user, args):
    row = CoachMemory.query.filter_by(id=args.get("id"), user_id=user.id).first()
    if not row:
        return {"content": {"error": "No such memory note."}, "is_error": True}
    content = (args.get("content") or "").strip()[:NOTE_MAX_CHARS]
    if not content:
        return {"content": {"error": "New content is empty."}, "is_error": True}
    row.content = content
    if hasattr(row, "updated_at"):
        row.updated_at = datetime.utcnow()
    db.session.commit()
    return {"content": {"updated_id": row.id}}


def _delete(db, CoachMemory, user, args):
    deleted = []
    for mid in (args.get("ids") or []):
        row = CoachMemory.query.filter_by(id=mid, user_id=user.id).first()
        if row:
            deleted.append(row.id)
            db.session.delete(row)
    db.session.commit()
    return {"content": {"deleted_ids": deleted, "deleted_count": len(deleted)}}
