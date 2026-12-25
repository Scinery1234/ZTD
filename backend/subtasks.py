"""
A task's checklist, stored as JSON in Task.subtasks: [{id, text, done}].

The app finds a subtask by its id, so two rows sharing one id behave as one:
ticking either ticks both, and deleting one removes or redraws the other. That
happened because the AI tools numbered their subtasks from 1 again after every
restart, in each worker. New ids are now random, and normalize() gives any
repeated id already saved its own, so older lists come right by themselves.

Everything that reads or writes a checklist goes through normalize().
"""
from __future__ import annotations

import json
import uuid


def new_id() -> str:
    """A subtask id that no other row, worker or restart will produce."""
    return f"st-{uuid.uuid4().hex[:16]}"


def normalize(raw) -> list:
    """Any stored or submitted checklist as [{id, text, done}], ids unique.

    Rows with no text are dropped (an empty line left in the editor). Missing
    and repeated ids are filled in from the row's place in the list rather than
    at random, so reading the same saved list twice gives the same ids: the app
    can tick a row it was shown before the repaired list has been saved.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            return []
    if isinstance(raw, dict):            # very old rows: {"0": {...}, "1": {...}}
        raw = list(raw.values())
    if not isinstance(raw, list):
        return []
    items, seen = [], set()
    for position, row in enumerate(raw):
        if row is None:
            continue
        if not isinstance(row, dict):
            row = {"text": row}
        text = row.get("text")
        text = str(text).strip() if text is not None else ""
        if not text:
            continue
        sid = base = str(row.get("id") or f"st-row-{position}")
        n = 1
        while sid in seen:
            n += 1
            sid = f"{base}-{n}"
        seen.add(sid)
        items.append({"id": sid, "text": text, "done": bool(row.get("done"))})
    return items


def progress(items) -> tuple:
    """(done, total) for a normalized checklist."""
    return sum(1 for s in items if s["done"]), len(items)
