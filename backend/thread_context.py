"""
Cross-conversation awareness for the AI hub.

Every tool (the guide, the task assistant, and each coach) keeps its own
saved thread — but they should feel like one team that talks to each other.
This module builds a compact digest of the user's OTHER recent threads that
gets injected into whichever tool is currently speaking, so the CBT coach
knows what was agreed with the guide, the assistant knows what the action
coach is working on, and so on.

Excerpts are trimmed hard (few messages, few hundred chars each) so the
block stays a small fraction of the prompt.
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

TOOL_LABELS = {
    "assistant": "Task Assistant",
    "guide": "happen Coach (main chat)",
    "cbt": "CBT Coach",
    "action": "Action Coach",
    "exec": "Executive Function Coach",
    "charge": "Reducing the Charge",
    "clarity": "Clarity Compass",
    "recovery": "Recovery Coach",
}

MAX_THREADS = 7          # newest-first cap on other conversations included
MAX_MSGS_PER_THREAD = 4  # tail messages per conversation
MAX_CHARS_PER_MSG = 240


def _parse_ts(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def thread_context_block(ChatThread, user_id, exclude_tool_id, tz_name=None, now_utc=None,
                         max_threads=MAX_THREADS, max_msgs=MAX_MSGS_PER_THREAD):
    """Digest of the user's other conversations for a tool's system prompt.
    Returns "" when there is nothing to share.

    Every conversation is labelled with when it was last active, and every
    message with when it was said where that was recorded, in words on the
    user's calendar. Without that, a twelve-day-old "I've got the flu" from
    the Recovery Coach sat beside "today is ..." and read as current — and
    because that old transcript was re-sent to every other coach on every turn,
    telling one coach you'd recovered never stuck.
    """
    threads = (ChatThread.query.filter_by(user_id=user_id)
               .order_by(ChatThread.updated_at.desc())
               .limit(max_threads + 1).all())
    sections = []
    for t in threads:
        if t.tool_id == exclude_tool_id or len(sections) >= max_threads:
            continue
        msgs = t.messages_list()[-max_msgs:]
        lines = []
        last_said = None
        for m in msgs:
            content = (m.get("content") or "").strip().replace("\n", " ")
            if not content:
                continue
            role = "User" if m.get("role") == "user" else "AI"
            said = _parse_ts(m.get("ts"))
            # Only mark a message's own age when it differs from the
            # conversation's, so a same-day exchange doesn't repeat it.
            tag = ""
            if said is not None:
                phrase = _sched.age_phrase(said, tz_name, now_utc)
                if phrase != last_said:
                    tag = f"({phrase}) "
                    last_said = phrase
            lines.append(f"    {tag}{role}: {content[:MAX_CHARS_PER_MSG]}")
        if lines:
            label = TOOL_LABELS.get(t.tool_id, t.tool_id)
            when = _sched.stamp(t.updated_at, tz_name, now_utc)
            sections.append(f"  [{label} — last active {when}]\n" + "\n".join(lines))
    if not sections:
        return ""
    return (
        "\n\nOTHER CONVERSATIONS: The user also talks with the hub's other "
        "spaces — you are one team. Excerpts below, newest conversation "
        "first, each marked with when it happened. Draw on them naturally "
        "when relevant; don't recap them unprompted or claim those words as "
        "your own.\n"
        "These are the PAST, not the present. Check how long ago each one was "
        "before you lean on it: an illness, a low-energy day, a deadline or a "
        "mood from days or weeks back has probably passed, so don't treat it "
        "as how the user is today — ask if it matters. Anything the user says "
        "in this conversation overrides these excerpts.\n" + "\n".join(sections)
    )
