"""
AI Chat for task management.

Exposes a Claude tool-use loop that lets a user add, delete, and bulk-modify
their tasks in natural language, plus a per-turn undo stack.

Design notes:
- The model only *proposes* tool calls. Every mutation is executed by the
  handlers in this module against SQLAlchemy, scoped to the authenticated user.
  The model never touches the database directly, so it is the security boundary,
  not the model.
- Each chat turn records the inverse of every mutation it makes (a snapshot)
  into the ChatUndo table, so a single Undo reliably reverts the whole turn.
- This module avoids importing app.py at module load time (no circular import):
  the route in app.py constructs TaskChatService with the model classes and
  helpers it needs.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

try:
    import anthropic
except ImportError:  # SDK optional — feature self-disables when absent
    anthropic = None


try:
    from memory_notes import (MEMORY_TOOLS, MEMORY_TOOL_NAMES, INCOGNITO_NOTE,
                              memory_prompt_block, handle_memory_tool)
except ImportError:  # loaded standalone (no backend/ on sys.path)
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        'memory_notes', os.path.join(os.path.dirname(__file__), 'memory_notes.py')
    )
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    MEMORY_TOOLS = _mod.MEMORY_TOOLS
    MEMORY_TOOL_NAMES = _mod.MEMORY_TOOL_NAMES
    INCOGNITO_NOTE = _mod.INCOGNITO_NOTE
    memory_prompt_block = _mod.memory_prompt_block
    handle_memory_tool = _mod.handle_memory_tool

try:
    import goals as goals_mod
except ImportError:  # loaded standalone (no backend/ on sys.path)
    import importlib.util as _ilu_g
    _spec_g = _ilu_g.spec_from_file_location(
        'goals', os.path.join(os.path.dirname(__file__), 'goals.py'))
    goals_mod = _ilu_g.module_from_spec(_spec_g)
    _spec_g.loader.exec_module(goals_mod)

try:
    import scheduling
except ImportError:  # loaded standalone (no backend/ on sys.path)
    import importlib.util as _ilu2
    _spec2 = _ilu2.spec_from_file_location(
        'scheduling', os.path.join(os.path.dirname(__file__), 'scheduling.py')
    )
    scheduling = _ilu2.module_from_spec(_spec2)
    _spec2.loader.exec_module(scheduling)

try:
    from thread_context import thread_context_block
except ImportError:  # loaded standalone (no backend/ on sys.path)
    import importlib.util as _ilu3
    _spec3 = _ilu3.spec_from_file_location(
        'thread_context', os.path.join(os.path.dirname(__file__), 'thread_context.py')
    )
    _tc = _ilu3.module_from_spec(_spec3)
    _spec3.loader.exec_module(_tc)
    thread_context_block = _tc.thread_context_block

try:
    import subtasks as subtasks_mod
except ImportError:  # loaded standalone (no backend/ on sys.path)
    import importlib.util as _ilu4
    _spec4 = _ilu4.spec_from_file_location(
        'subtasks', os.path.join(os.path.dirname(__file__), 'subtasks.py')
    )
    subtasks_mod = _ilu4.module_from_spec(_spec4)
    _spec4.loader.exec_module(subtasks_mod)

MODEL = "claude-opus-4-8"
MAX_MESSAGE_CHARS = 2000
MAX_HISTORY_TURNS = 12        # client-supplied prior turns to carry into context
MAX_TOOL_ITERATIONS = 8       # safety cap on the agentic loop
MAX_UNDO_ENTRIES = 10         # per-user undo-stack depth
DUP_WINDOW = timedelta(minutes=2)   # re-adding the same title within this window
                                    # is treated as an accidental duplicate

# Fields the model is allowed to set/change on a task (also what undo restores).
_EDITABLE_FIELDS = ("description", "category", "priority", "recurring", "due",
                    "hat_id", "scheduled_time", "scheduled_date", "duration")


def api_key() -> str | None:
    """The Anthropic key, cleaned of what pasting into a dashboard adds.

    The SDK sends the environment value verbatim as the x-api-key header, so a
    trailing newline, a stray space, or the quotes someone copied along with
    the key all reach the API as part of the key and come back as

        401 authentication_error: invalid x-api-key

    which reads like a bad key rather than a bad paste, and survives being
    "changed" because the next paste carries the same whitespace. Strip it
    here so the common mistake simply works.
    """
    raw = os.getenv("ANTHROPIC_API_KEY")
    if raw is None:
        return None
    cleaned = raw.strip()
    # Only a matched surrounding pair — a quote inside a key would be real.
    for q in ('"', "'"):
        if len(cleaned) >= 2 and cleaned.startswith(q) and cleaned.endswith(q):
            cleaned = cleaned[1:-1].strip()
            break
    return cleaned or None


def key_diagnostics() -> dict:
    """What's wrong with the configured key, without revealing it.

    Booleans and a length only: enough to tell a truncated paste from a quoted
    one from a missing variable, with no key material. /api/health is public.
    """
    raw = os.getenv("ANTHROPIC_API_KEY")
    cleaned = api_key()
    return {
        "api_key_set": cleaned is not None,
        "api_key_len": len(cleaned) if cleaned else 0,
        "api_key_prefix_ok": bool(cleaned and cleaned.startswith("sk-ant-")),
        "api_key_had_whitespace": bool(raw and raw != raw.strip()),
        "api_key_had_quotes": bool(cleaned and raw and raw.strip() != cleaned),
    }


def chat_available() -> bool:
    """True when the feature can run (SDK importable + API key configured)."""
    return anthropic is not None and bool(api_key())


def _parse_due(value, now=None):
    """Normalize a natural-language due date to YYYY-MM-DD (same as the REST route).

    `now` is the user's local time. Without it "tomorrow" is relative to the
    server's UTC clock, which is a day out for anyone far enough east or west.
    """
    return scheduling.parse_due(value, now)


def _parse_iso(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


# How the AI should use a task's age. Shared with the coaches (coaching.py).
TASK_AGE_GUIDANCE = (
    "\n\nTASK AGE: every task shows when it was added, so you always know how "
    "long it has been on the list; if they ask when something was added, tell "
    "them.\n"
    "- Use it to judge whether a task still matters. A one-off task with no "
    "date that was added weeks or months ago may be finished, overtaken by "
    "events or no longer wanted; one added this week almost certainly still "
    "matters. A repeating task is meant to be old.\n"
    "- When an old task would change your answer (planning a day, prioritising, "
    "tidying the list), say how long it's been there and ask whether it's "
    "still relevant: one or two at a time, never a long list. Leave it alone "
    "when they're upset or talking about something else.\n"
    "- Age alone never settles it: don't complete, delete or reschedule a task "
    "for being old unless they say so."
)


def added_when(task, tz_name=None):
    """When a task was created, in words the model can weigh."""
    return scheduling.stamp(getattr(task, "created_at", None), tz_name)


def subtask_note(task):
    """'2/5 subtasks done', or None when the task has no checklist."""
    done, total = subtasks_mod.progress(task.subtasks_list())
    return f"{done}/{total} subtasks done" if total else None


# ---- Tool schemas (strict so inputs validate exactly) ----
TOOLS = [
    {
        "name": "list_tasks",
        "description": (
            "List the user's current active tasks. Call this first whenever the "
            "request refers to existing tasks (e.g. 'delete my shopping tasks', "
            "'make everything due tomorrow urgent') so you can resolve them to "
            "real task ids before modifying or deleting. Returns id, description, "
            "category, priority, recurring, due, hat_id, the calendar slot "
            "(scheduled_time, scheduled_date, duration), when the task was added "
            "and its subtasks for each match."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional case-insensitive substring to match in the description.",
                },
                "category": {"type": "string", "description": "Optional exact category filter."},
                "hat_id": {
                    "type": "integer",
                    "description": "Optional: only tasks in this hat (an id from the user's hats list). Use it to see every task in a hat.",
                },
                "priority": {
                    "type": "string",
                    "description": "Optional priority filter.",
                    "enum": ["urgent", "today", "tomorrow", "later", ""],
                },
            },
            "required": ["query", "category", "priority"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_tasks",
        "description": (
            "Create one or more new tasks for the user. Use structured fields; do "
            "not embed @category/!priority/~recurring markers in the description. "
            "If the user named a time of day, keep it OUT of the description and "
            "pass scheduled_time / scheduled_date so the task lands on their "
            "calendar."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "description": "Tasks to create.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "description": {
                                "type": "string",
                                "description": "Clean task name with no time-of-day phrases.",
                            },
                            "category": {"type": "string"},
                            "priority": {
                                "type": "string",
                                "enum": ["urgent", "today", "tomorrow", "later", ""],
                            },
                            "recurring": {
                                "type": "string",
                                "enum": ["daily", "weekly", "monthly", ""],
                            },
                            "due": {
                                "type": "string",
                                "description": "Natural-language or YYYY-MM-DD due date, or empty.",
                            },
                            "scheduled_time": {
                                "type": "string",
                                "description": "24h HH:MM calendar start time, or empty.",
                            },
                            "scheduled_date": {
                                "type": "string",
                                "description": "Date for the scheduled time (natural language ok); empty = next upcoming occurrence.",
                            },
                            "duration": {
                                "type": "integer",
                                "description": "Length in minutes (default 30).",
                            },
                            "hat_id": {
                                "type": "integer",
                                "description": "Which hat (workspace) the task goes in — an id from the user's hats list. Leave out for the default hat.",
                            },
                            "allow_clash": {
                                "type": "boolean",
                                "description": "Set true ONLY after the user confirms overlapping an existing scheduled task.",
                            },
                        },
                        "required": ["description", "category", "priority", "recurring", "due"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["tasks"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_tasks",
        "description": (
            "Bulk-edit existing tasks. Each update targets a task by id and sets "
            "one or more fields. Only include the fields you want to change; omit "
            "the rest. Get ids from list_tasks first."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "updates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "description": {"type": "string"},
                            "category": {"type": "string"},
                            "priority": {
                                "type": "string",
                                "enum": ["urgent", "today", "tomorrow", "later", ""],
                            },
                            "recurring": {
                                "type": "string",
                                "enum": ["daily", "weekly", "monthly", ""],
                            },
                            "due": {"type": "string"},
                            "scheduled_time": {
                                "type": "string",
                                "description": "24h HH:MM calendar start time; empty string unschedules.",
                            },
                            "scheduled_date": {
                                "type": "string",
                                "description": "Date for the scheduled time (natural language ok).",
                            },
                            "duration": {
                                "type": "integer",
                                "description": "Length in minutes.",
                            },
                            "hat_id": {
                                "type": "integer",
                                "description": "Move the task to this hat — an id from the user's hats list.",
                            },
                            "allow_clash": {
                                "type": "boolean",
                                "description": "Set true ONLY after the user confirms overlapping an existing scheduled task.",
                            },
                        },
                        "required": ["id"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["updates"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_tasks",
        "description": "Permanently delete tasks by id. Get ids from list_tasks first.",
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
    {
        "name": "complete_tasks",
        "description": (
            "Mark tasks as done (moves them to Done, like ticking them off in the "
            "app; repeating tasks come back with their next due date). Use this "
            "straight away, without asking, when the user says they have done, "
            "finished or completed a task. Never delete a task the user says is "
            "done. Get ids from the task list or list_tasks first."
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
    {
        "name": "manage_subtasks",
        "description": (
            "Add, rename, check off / uncheck, or remove the subtasks (checklist "
            "items) of a single task. Call list_tasks first to get the task's id "
            "and its current subtasks — each is returned with a 1-based `index`. "
            "Reference existing subtasks by that index for update/remove. The "
            "app hides checked-off subtasks in an archive, so when the user "
            "says 'the second subtask' they mean the second one not yet done. "
            "Use empty arrays for the operations you don't need."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "Parent task id (from list_tasks)."},
                "add": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "New subtask texts to append.",
                },
                "update": {
                    "type": "array",
                    "description": "Edits to existing subtasks, targeted by 1-based index.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "index": {"type": "integer", "description": "1-based index from list_tasks."},
                            "text": {"type": "string", "description": "New text (omit to keep)."},
                            "done": {"type": "boolean", "description": "Completed state (omit to keep)."},
                        },
                        "required": ["index"],
                        "additionalProperties": False,
                    },
                },
                "remove": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "1-based indices of subtasks to remove.",
                },
            },
            "required": ["task_id", "add", "update", "remove"],
            "additionalProperties": False,
        },
    },
    {
        "name": "combine_tasks",
        "description": (
            "Merge several tasks into one. The kept task absorbs the others: each "
            "merged task becomes a subtask of the kept task (its own subtasks are "
            "carried across too), and the merged tasks are then deleted. Use when "
            "the user wants to combine, merge, or roll up duplicate or related "
            "tasks. Get ids from list_tasks first, and confirm with the user "
            "before combining."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "keep_id": {
                    "type": "integer",
                    "description": "Id of the task to keep; the others fold into it.",
                },
                "merge_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Ids of the tasks to fold into keep_id and then delete.",
                },
                "new_description": {
                    "type": "string",
                    "description": "Optional new title for the kept task (empty = keep its current title).",
                },
            },
            "required": ["keep_id", "merge_ids", "new_description"],
            "additionalProperties": False,
        },
    },
]


# The assistant is for tasks, but feelings still come up ("I'm so useless, I
# never get anything done"). Point to the right place rather than ignore it.
FEELINGS_NOTE = (
    "\n\nWHEN FEELINGS COME UP: you're the task assistant, but if the user "
    "voices a low feeling or a harsh thought about themselves, acknowledge it "
    "kindly in a sentence before carrying on, and mention that the CBT Coach "
    "in the hub is there to work through thoughts like that. If it "
    "sounds serious or long-lasting, suggest a GP or psychologist. If they "
    "mention self-harm, suicide or crisis, respond warmly and share: Lifeline "
    "13 11 14, Beyond Blue 1300 22 4636, Emergency 000."
)

class TaskChatService:
    """Runs the chat loop and executes task mutations for one request."""

    def __init__(self, db, Task, Hat, ChatUndo, check_task_limit, CoachMemory=None,
                 ChatThread=None, Goal=None, GoalMilestone=None, CalendarBusy=None, complete_task=None, uncomplete_task=None):
        self.db = db
        self.Task = Task
        self.Hat = Hat
        self.ChatUndo = ChatUndo
        self.check_task_limit = check_task_limit
        self.CoachMemory = CoachMemory   # persistent cross-conversation memory
        self.ChatThread = ChatThread     # cross-conversation awareness
        self.Goal = Goal                 # goals: set/update from chat too
        self.GoalMilestone = GoalMilestone
        self.CalendarBusy = CalendarBusy  # meetings read from the user's calendars
        self.complete_task = complete_task      # app's "mark done" (fn(user_id, id))
        self.uncomplete_task = uncomplete_task  # and its undo
        self.client = anthropic.Anthropic(api_key=api_key()) if anthropic is not None else None
        # (description, hat_id) pairs created during the current run — guards
        # against the model re-issuing an identical add later in the tool loop.
        self._run_created = set()
        # The user's local "now", reset at the start of every turn.
        self._now, self._tz = scheduling.local_now(None)
        self._incognito = False

    # ---- public entry point ----
    def run(self, user, hat_id, message, history, tz_name=None, incognito=False, voice=False):
        """Execute one chat turn. Returns a JSON-serializable dict.

        `tz_name` is the browser's IANA timezone; it sets what "now" means for
        this turn (the prompt, relative dates, and today-vs-tomorrow scheduling).
        """
        self._run_created = set()   # fresh duplicate-guard scope for this turn
        self._now, self._tz = scheduling.local_now(tz_name)
        # Incognito: this turn writes nothing to memory (the route also
        # skips saving the conversation).
        self._incognito = bool(incognito)
        self._voice = bool(voice)
        hats = self.Hat.query.filter_by(user_id=user.id).order_by(self.Hat.position, self.Hat.id).all()
        default_hat_id = self._resolve_default_hat(user.id, hat_id, hats)

        system = self._system_prompt(user, hats, default_hat_id)
        messages = self._build_messages(history, message)

        # Accumulators across the agentic loop.
        undo_ops = []      # inverse operations, applied in reverse to undo this turn
        actions = []       # human-facing summary of what changed (for the UI)

        reply_text = ""
        goal_actions = []  # goal changes this turn (for the UI receipt)
        tools = (TOOLS + MEMORY_TOOLS
                 if self.CoachMemory is not None and not self._incognito else TOOLS)
        if self.Goal is not None:
            tools = tools + goals_mod.GOAL_TOOLS
        for _ in range(MAX_TOOL_ITERATIONS):
            response = self.client.messages.create(
                model=MODEL,
                max_tokens=4096,
                system=system,
                tools=tools,
                messages=messages,
            )

            text_parts = [b.text for b in response.content if b.type == "text"]
            if text_parts:
                reply_text = "\n".join(text_parts).strip()

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                break

            # Preserve the assistant turn (including tool_use blocks) verbatim.
            messages.append({"role": "assistant", "content": response.content})

            tool_results = []
            for block in tool_uses:
                result = self._dispatch(user, default_hat_id, block.name, block.input,
                                        undo_ops, actions, goal_actions)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result.get("content", {})),
                    "is_error": result.get("is_error", False),
                })
            messages.append({"role": "user", "content": tool_results})

        undo_token = None
        if undo_ops:
            undo_token = self._save_undo(user.id, undo_ops, actions)

        if not reply_text:
            reply_text = "Done." if (actions or goal_actions) else "I didn't make any changes."

        return {
            "reply": reply_text,
            "actions": actions,
            "goal_actions": goal_actions,
            "undo_token": undo_token,
            "undo_available": undo_token is not None,
        }

    # ---- undo ----
    def undo(self, user, undo_token=None):
        """Revert the most recent chat turn (or a specific one by id)."""
        q = self.ChatUndo.query.filter_by(user_id=user.id)
        if undo_token is not None:
            entry = q.filter_by(id=undo_token).first()
        else:
            entry = q.order_by(self.ChatUndo.id.desc()).first()
        if not entry:
            return {"undone": False, "message": "Nothing to undo."}

        try:
            ops = json.loads(entry.payload or "[]")
        except Exception:
            ops = []

        # Apply inverses in reverse order so dependent ops unwind cleanly.
        for op in reversed(ops):
            self._apply_inverse(user.id, op)

        summary = entry.summary or "the last change"
        self.db.session.delete(entry)
        self.db.session.commit()
        return {"undone": True, "message": f"Undid {summary}."}

    # ---- internals ----
    def _resolve_default_hat(self, user_id, hat_id, hats):
        if hat_id:
            hat = next((h for h in hats if h.id == hat_id), None)
            if hat:
                return hat.id
        main = next((h for h in hats if h.name == "Main Hat"), None)
        return main.id if main else None

    def _task_snapshot(self, user_id, limit=150):
        """Compact current-task view (with ids) so the assistant starts every
        conversation already aware of the list; list_tasks stays available for
        fresh or filtered reads."""
        q = (self.Task.query.filter_by(user_id=user_id)
             .order_by(self.Task.position, self.Task.id))
        tasks = q.limit(limit + 1).all()
        truncated = len(tasks) > limit
        tasks = tasks[:limit]
        if not tasks:
            return "  (no tasks yet)"
        hat_names = {h.id: h.name for h in self.Hat.query.filter_by(user_id=user_id).all()}
        lines = []
        for t in tasks:
            bits = [f"[#{t.id}] {t.description or ''}"]
            if t.hat_id and t.hat_id in hat_names:
                bits.append(f"hat: {hat_names[t.hat_id]}")
            if t.category:
                bits.append(f"@{t.category}")
            if t.priority:
                bits.append(f"!{t.priority}")
            if t.due:
                bits.append(f"due {t.due}")
            if t.scheduled_time:
                when = f"⏰ {t.scheduled_time}"
                if t.scheduled_date:
                    when += f" on {t.scheduled_date}"
                if t.duration:
                    when += f" ({t.duration}min)"
                bits.append(when)
            if t.recurring:
                bits.append(f"repeats {t.recurring}")
            checklist = subtask_note(t)
            if checklist:
                bits.append(checklist)
            bits.append(f"added {added_when(t, self._tz)}")
            lines.append("  " + " · ".join(bits))
        if truncated:
            lines.append("  … (more tasks exist — use list_tasks, with hat_id for a "
                         "whole hat, before saying a task or hat is missing)")
        return "\n".join(lines)

    def _system_prompt(self, user, hats, default_hat_id):
        clock = scheduling.clock_line(self._now, self._tz)
        hat_lines = "\n".join(f"  - id {h.id}: {h.name}" for h in hats) or "  (none)"
        snapshot = self._task_snapshot(user.id)
        memory = (memory_prompt_block(self.CoachMemory, user.id, self._tz)
                  if self.CoachMemory is not None else "")
        if self._incognito:
            memory += INCOGNITO_NOTE
        threads = (thread_context_block(self.ChatThread, user.id, "assistant", self._tz)
                   if self.ChatThread is not None else "")
        goals = (goals_mod.goals_prompt_block(self.Goal, self.Hat, user.id, goals_mod.GOAL_ACCESS)
                 if self.Goal is not None else "")
        return (
            "You are the task assistant for happen, a planner app. You are a full "
            "task manager: you can add, edit, reschedule, change due dates, move "
            "between hats/categories, reprioritise, combine, delete, and manage "
            "subtasks (checklists) — one task or many at once — through the "
            "provided tools.\n\n"
            f"{clock}{scheduling.HISTORY_TIME_NOTE}\n"
            "The user's workspaces ('hats') are:\n"
            f"{hat_lines}\n"
            f"New tasks default to hat id {default_hat_id} unless the user clearly "
            "means another hat.\n\n"
            "Your toolkit:\n"
            "- add_tasks — create new tasks.\n"
            "- update_tasks — change any field on one or many tasks at once: "
            "description, priority, due date, recurring, hat, category, or "
            "schedule (bulk edits go in a single call). A task's tag IS its "
            "category, so tagging or categorising means setting `category`, and "
            "untagging / uncategorising means setting `category` to an empty "
            "string.\n"
            "- manage_subtasks — see, add, rename, check off / uncheck, or remove a "
            "task's checklist items (1-based indices from list_tasks).\n"
            "- combine_tasks — merge related or duplicate tasks into one; the "
            "others become subtasks of the kept task and are then removed.\n"
            "- delete_tasks — remove tasks for good.\n"
            "- list_tasks — read the current tasks (with ids and subtasks).\n"
            "- set_goal, update_milestones, update_goal, checkin_goal — set and "
            "manage the user's goals (see GOALS below).\n\n"
            "Guidelines:\n"
            "- When the request refers to existing tasks ('my groceries', "
            "'everything urgent'), call list_tasks first to resolve real ids, then "
            "act. Never guess ids.\n"
            "- Prefer a single bulk tool call over many small ones.\n"
            "- Priority must be one of: urgent, today, tomorrow, later. Recurring "
            "must be one of: daily, weekly, monthly.\n"
            "- Finding duplicates: if the user asks (or you notice tasks that "
            "clearly overlap), review the list, point out the likely duplicates, "
            "and offer to combine them (combine_tasks) or delete the extras. Flag "
            "only genuine overlaps, and confirm before merging or deleting.\n"
            "- DONE MEANS DONE. When the user says they've done, finished or "
            "completed a task, mark it done with complete_tasks straight away — "
            "don't ask first, and never offer to delete or 'clear' it instead. "
            "Only ask if it's unclear which task they mean.\n"
            "- CONFIRM BEFORE CHANGING EXISTING TASKS. Adding brand-new tasks can "
            "go straight through, but before you edit, reschedule, change a due "
            "date, move, reprioritise, combine, delete, or alter subtasks on tasks "
            "that already exist, first tell the user plainly what you're about to "
            "do (name the tasks and the change) and ask them to confirm — then act "
            "only once they say yes. If their latest message is already a clear "
            "go-ahead ('yes', 'do it', 'delete them'), that counts as the "
            "confirmation; proceed without asking twice. A single unambiguous "
            "edit still gets a quick confirm; never batch-change or delete without "
            "one.\n"
            "- After acting, reply with one short, friendly sentence summarizing "
            "what you changed.\n\n"
            "The user's current tasks (may be truncated — ids are real; ⏰ marks "
            "a planned slot on their calendar):\n"
            f"{snapshot}"
            f"{TASK_AGE_GUIDANCE}"
            f"{scheduling.SCHEDULING_GUIDANCE}"
            f"{memory}"
            f"{threads}"
            f"{goals}"
            f"{FEELINGS_NOTE}"
            + ("\n\nVOICE: your replies are read aloud — keep them to one or two "
               "short sentences, no lists." if getattr(self, '_voice', False) else "")
        )

    def _build_messages(self, history, message):
        messages = []
        if isinstance(history, list):
            for turn in history[-MAX_HISTORY_TURNS:]:
                role = turn.get("role")
                content = turn.get("content")
                if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                    messages.append({"role": role, "content": content[:MAX_MESSAGE_CHARS],
                                     "ts": turn.get("ts")})
        messages = scheduling.stamp_history(messages, message[:MAX_MESSAGE_CHARS],
                                            self._now, self._tz)
        # The API requires the first message to be from the user. Don't drop
        # the opening question to satisfy that: the person's first reply
        # answers it ("coding" means nothing without "what are you glad you
        # did this year?"). Put a stand-in first turn in front instead.
        if messages and messages[0]["role"] != "user":
            messages = [{"role": "user", "content": "(I've opened this chat.)"}] + messages
        return messages

    def _dispatch(self, user, default_hat_id, name, args, undo_ops, actions,
                  goal_actions=None):
        try:
            if self.Goal is not None:
                handled = goals_mod.handle_goal_tool(
                    self.db, self.Goal, self.Hat, user, name, args,
                    goal_actions if goal_actions is not None else [],
                    Milestone=self.GoalMilestone)
                if handled is not None:
                    return handled
            if name == "list_tasks":
                return self._list_tasks(user.id, args)
            if name == "add_tasks":
                return self._add_tasks(user, default_hat_id, args, undo_ops, actions)
            if name == "update_tasks":
                return self._update_tasks(user.id, args, undo_ops, actions)
            if name == "delete_tasks":
                return self._delete_tasks(user.id, args, undo_ops, actions)
            if name == "complete_tasks":
                return self._complete_tasks(user.id, args, undo_ops, actions)
            if name == "manage_subtasks":
                return self._manage_subtasks(user.id, args, undo_ops, actions)
            if name == "combine_tasks":
                return self._combine_tasks(user.id, args, undo_ops, actions)
            if self._incognito and name in MEMORY_TOOL_NAMES:
                return {"content": {"error": "This conversation is incognito; "
                                              "nothing can be saved to memory."},
                        "is_error": True}
            if self.CoachMemory is not None:
                handled = handle_memory_tool(self.db, self.CoachMemory, user,
                                             "assistant", name, args)
                if handled is not None:
                    return handled
            return {"content": {"error": f"Unknown tool: {name}"}, "is_error": True}
        except Exception as e:  # never 500 the loop — let the model recover
            self.db.session.rollback()
            return {"content": {"error": str(e)}, "is_error": True}

    def _valid_hat_id(self, user_id, hat_id, default_hat_id):
        if hat_id:
            hat = self.Hat.query.filter_by(id=hat_id, user_id=user_id).first()
            if hat:
                return hat.id
        return default_hat_id

    def _list_tasks(self, user_id, args):
        q = self.Task.query.filter_by(user_id=user_id)
        category = (args.get("category") or "").strip()
        priority = (args.get("priority") or "").strip()
        if category:
            q = q.filter(self.Task.category == category)
        if priority:
            q = q.filter(self.Task.priority == priority)
        if isinstance(args.get("hat_id"), int):
            q = q.filter(self.Task.hat_id == args["hat_id"])
        tasks = q.order_by(self.Task.position, self.Task.id).all()
        query = (args.get("query") or "").strip().lower()
        rows = []
        for t in tasks:
            if query and query not in (t.description or "").lower():
                continue
            rows.append({
                "id": t.id,
                "description": t.description,
                "category": t.category or "",
                "priority": t.priority or "",
                "recurring": t.recurring or "",
                "due": t.due,
                "hat_id": t.hat_id,
                "scheduled_time": t.scheduled_time,
                "scheduled_date": t.scheduled_date,
                "duration": t.duration,
                "added": added_when(t, getattr(self, "_tz", None)),
                # 1-based indices so manage_subtasks can target them directly.
                "subtasks": [
                    {"index": i + 1, "text": s.get("text", ""), "done": bool(s.get("done"))}
                    for i, s in enumerate(subtasks_mod.normalize(t.subtasks_list()))
                ],
            })
        return {"content": {"tasks": rows, "count": len(rows)}}

    def _add_tasks(self, user, default_hat_id, args, undo_ops, actions):
        items = args.get("tasks") or []
        created_ids = []
        clashes = []
        skipped_limit = 0
        skipped_duplicate = 0
        for item in items:
            desc = (item.get("description") or "").strip()
            if not desc:
                continue
            if self.check_task_limit(user) is not None:
                skipped_limit += 1
                continue

            # Duplicate guard. The task snapshot in the system prompt is built
            # once per run, so after adding a task the model still sees a list
            # without it — which used to tempt a second, identical add_tasks call
            # later in the agentic loop. Skip a repeat of anything this run
            # already created, or of an identical task created moments ago (a
            # double-submitted request), while still allowing a genuine re-add
            # of the same title later on.
            hid = self._valid_hat_id(user.id, item.get("hat_id"), default_hat_id)

            # Natural-language scheduling: clean name + a real calendar slot.
            sched_time = scheduling.parse_hhmm(item.get("scheduled_time"))
            sched_date = None
            duration = scheduling.parse_duration(item.get("duration"))
            if sched_time:
                sched_date = scheduling.resolve_date(item.get("scheduled_date"), sched_time, self._now)
                if not item.get("allow_clash"):
                    clash = scheduling.find_clash(
                        self.Task, user.id, sched_date, sched_time,
                        duration or scheduling.DEFAULT_DURATION,
                        busy_model=self.CalendarBusy)
                    if clash is not None:
                        clashes.append({
                            "description": desc,
                            "requested_time": sched_time,
                            "requested_date": sched_date,
                            **scheduling.clash_info(clash),
                        })
                        continue

            # Duplicate guard, run once the slot is known. The same name on a
            # different day, time or hat is a different task (a weekly
            # "Coding" block, say); only a true repeat — this turn, or the same
            # thing created moments ago by a double-submit — is skipped.
            due_val = _parse_due(item.get("due"), self._now)
            key = (desc.lower(), hid, sched_date, sched_time, due_val)
            if key in self._run_created:
                skipped_duplicate += 1
                continue
            # Names are encrypted in the database, so compare them here: the same
            # words never encrypt to the same text twice.
            recent = any(t.description == desc for t in
                         self.Task.query
                         .filter_by(user_id=user.id, hat_id=hid,
                                    scheduled_date=sched_date, scheduled_time=sched_time,
                                    due=due_val)
                         .filter(self.Task.created_at >= datetime.utcnow() - DUP_WINDOW))
            if recent:
                self._run_created.add(key)
                skipped_duplicate += 1
                continue

            max_pos = (self.db.session.query(self.db.func.max(self.Task.position))
                       .filter_by(user_id=user.id).scalar() or 0)
            task = self.Task(
                user_id=user.id,
                hat_id=hid,
                description=desc,
                category=(item.get("category") or "").strip(),
                priority=(item.get("priority") or "").strip(),
                recurring=(item.get("recurring") or "").strip(),
                due=due_val,
                position=max_pos + 1,
                scheduled_time=sched_time,
                scheduled_date=sched_date,
                duration=duration or scheduling.DEFAULT_DURATION,
            )
            self.db.session.add(task)
            self.db.session.flush()  # assign id
            created_ids.append(task.id)
            self._run_created.add(key)
        self.db.session.commit()

        if created_ids:
            undo_ops.append({"type": "created", "ids": created_ids})
            actions.append({"action": "added", "count": len(created_ids)})
        result = {"added_ids": created_ids, "added_count": len(created_ids)}
        if clashes:
            result["clashes"] = clashes
            result["note"] = ("Some tasks were NOT added because they overlap "
                              "existing scheduled tasks. Ask the user how to "
                              "proceed: a different time, keep both "
                              "(allow_clash true), or add without a time.")
        if skipped_limit:
            result["skipped_due_to_task_limit"] = skipped_limit
            result["note"] = "Free tier task limit reached; some tasks were not added."
        if skipped_duplicate:
            result["skipped_as_duplicate"] = skipped_duplicate
            result["note"] = ("Already on the list — these were added moments ago, "
                              "so they were not added again. Do not retry: treat "
                              "them as saved and tell the user they're on the list.")
        return {"content": result}

    def _update_tasks(self, user_id, args, undo_ops, actions):
        updates = args.get("updates") or []
        before = []
        changed_ids = []
        clashes = []
        for upd in updates:
            tid = upd.get("id")
            task = self.Task.query.filter_by(id=tid, user_id=user_id).first()
            if not task:
                continue

            # Rescheduling: validate the new slot before touching the task.
            new_time = None
            if "scheduled_time" in upd:
                new_time = scheduling.parse_hhmm(upd.get("scheduled_time"))
                if new_time:
                    duration = (scheduling.parse_duration(upd.get("duration"))
                                or task.duration or scheduling.DEFAULT_DURATION)
                    new_date = scheduling.resolve_date(upd.get("scheduled_date"), new_time, self._now)
                    if not upd.get("allow_clash"):
                        clash = scheduling.find_clash(
                            self.Task, user_id, new_date, new_time, duration,
                            exclude_id=task.id, busy_model=self.CalendarBusy)
                        if clash is not None:
                            clashes.append({
                                "description": task.description,
                                "requested_time": new_time,
                                "requested_date": new_date,
                                **scheduling.clash_info(clash),
                            })
                            continue

            before.append(task.to_dict())
            for field in _EDITABLE_FIELDS:
                if field not in upd:
                    continue
                if field == "due":
                    due = _parse_due(upd.get("due"), self._now)
                    # Not a date: leave the one it has rather than wipe it.
                    if due or not str(upd.get("due") or "").strip():
                        task.due = due
                elif field == "hat_id":
                    hid = upd.get("hat_id")
                    if hid:
                        hat = self.Hat.query.filter_by(id=hid, user_id=user_id).first()
                        task.hat_id = hat.id if hat else task.hat_id
                    else:
                        task.hat_id = None
                elif field == "scheduled_time":
                    task.scheduled_time = new_time
                    task.scheduled_date = (
                        scheduling.resolve_date(upd.get("scheduled_date"), new_time, self._now)
                        if new_time else None)
                elif field == "scheduled_date":
                    pass  # handled with scheduled_time
                elif field == "duration":
                    dur = scheduling.parse_duration(upd.get("duration"))
                    if dur:
                        task.duration = dur
                else:
                    setattr(task, field, (upd.get(field) or "").strip()
                            if field != "description" else (upd.get(field) or task.description))
            changed_ids.append(tid)
        self.db.session.commit()

        if before:
            undo_ops.append({"type": "updated", "before": before})
            actions.append({"action": "updated", "count": len(before)})
        result = {"updated_ids": changed_ids, "updated_count": len(changed_ids)}
        if clashes:
            result["clashes"] = clashes
            result["note"] = ("Some updates were NOT applied because the new "
                              "time overlaps existing scheduled tasks. Ask the "
                              "user how to proceed (different time, keep both "
                              "with allow_clash true, or leave as is).")
        return {"content": result}

    def _delete_tasks(self, user_id, args, undo_ops, actions):
        ids = args.get("ids") or []
        removed = []
        for tid in ids:
            task = self.Task.query.filter_by(id=tid, user_id=user_id).first()
            if not task:
                continue
            removed.append(task.to_dict())
            self.db.session.delete(task)
        self.db.session.commit()

        if removed:
            undo_ops.append({"type": "deleted", "tasks": removed})
            actions.append({"action": "deleted", "count": len(removed)})
        return {"content": {"deleted_count": len(removed)}}

    def _complete_tasks(self, user_id, args, undo_ops, actions):
        if self.complete_task is None:
            return {"content": {"error": "Marking tasks done isn't available here."},
                    "is_error": True}
        finished = []
        for tid in args.get("ids") or []:
            res = self.complete_task(user_id, tid)
            if res:
                finished.append(res)
        if finished:
            undo_ops.append({"type": "completed", "items": finished})
            actions.append({"action": "completed", "count": len(finished)})
        return {"content": {"completed_count": len(finished),
                            "completed": [f["task"].get("description") for f in finished]}}

    def _manage_subtasks(self, user_id, args, undo_ops, actions):
        task = self.Task.query.filter_by(id=args.get("task_id"), user_id=user_id).first()
        if not task:
            return {"content": {"error": "Task not found."}, "is_error": True}

        before = task.to_dict()  # full snapshot (includes subtasks) for undo
        items = subtasks_mod.normalize(task.subtasks_list())
        n = len(items)

        # Apply edits first (no length change), then removals high→low, then adds,
        # so every 1-based index still refers to the original list.
        for upd in (args.get("update") or []):
            idx = upd.get("index")
            if not isinstance(idx, int) or not (1 <= idx <= n):
                continue
            if upd.get("text") is not None and str(upd["text"]).strip():
                items[idx - 1]["text"] = str(upd["text"]).strip()
            if upd.get("done") is not None:
                items[idx - 1]["done"] = bool(upd["done"])

        remove = sorted({i for i in (args.get("remove") or [])
                         if isinstance(i, int) and 1 <= i <= n}, reverse=True)
        for i in remove:
            items.pop(i - 1)

        for txt in (args.get("add") or []):
            text = (str(txt) if txt is not None else "").strip()
            if text:
                items.append({"id": subtasks_mod.new_id(), "text": text, "done": False})

        task.subtasks = json.dumps(items)
        self.db.session.commit()

        undo_ops.append({"type": "updated", "before": [before]})
        actions.append({"action": "updated", "count": 1})
        return {"content": {
            "task_id": task.id,
            "subtask_count": len(items),
            "subtasks": [{"index": i + 1, "text": s["text"], "done": s["done"]}
                         for i, s in enumerate(items)],
        }}

    def _combine_tasks(self, user_id, args, undo_ops, actions):
        keep = self.Task.query.filter_by(id=args.get("keep_id"), user_id=user_id).first()
        if not keep:
            return {"content": {"error": "Task to keep not found."}, "is_error": True}

        # Resolve the tasks to fold in: real, user-owned, and not the kept task.
        seen = {keep.id}
        merge_tasks = []
        for mid in (args.get("merge_ids") or []):
            if mid in seen:
                continue
            seen.add(mid)
            m = self.Task.query.filter_by(id=mid, user_id=user_id).first()
            if m:
                merge_tasks.append(m)
        if not merge_tasks:
            return {"content": {"error": "No other tasks to combine."}, "is_error": True}

        before_keep = keep.to_dict()          # for the update inverse
        items = subtasks_mod.normalize(keep.subtasks_list())
        removed = []
        for m in merge_tasks:
            # The merged task becomes a subtask; its own subtasks carry across.
            items.append({"id": subtasks_mod.new_id(),
                          "text": (m.description or "").strip(),
                          "done": False})
            for s in subtasks_mod.normalize(m.subtasks_list()):
                items.append({"id": subtasks_mod.new_id(), "text": s["text"], "done": s["done"]})
            removed.append(m.to_dict())
            self.db.session.delete(m)

        new_desc = (args.get("new_description") or "").strip()
        if new_desc:
            keep.description = new_desc
        keep.subtasks = json.dumps(items)
        self.db.session.commit()

        # Two inverses: restore the kept task's title/subtasks, and bring the
        # merged tasks back (undo() applies them in reverse, order-independent here).
        undo_ops.append({"type": "updated", "before": [before_keep]})
        undo_ops.append({"type": "deleted", "tasks": removed})
        actions.append({"action": "combined", "count": len(removed) + 1})
        return {"content": {
            "kept_id": keep.id,
            "description": keep.description,
            "merged_count": len(removed),
            "subtask_count": len(items),
        }}

    # ---- undo application ----
    def _apply_inverse(self, user_id, op):
        kind = op.get("type")
        if kind == "created":
            # Undo an add → delete the created tasks.
            for tid in op.get("ids", []):
                task = self.Task.query.filter_by(id=tid, user_id=user_id).first()
                if task:
                    self.db.session.delete(task)
        elif kind == "deleted":
            # Undo a delete → recreate the tasks (new ids).
            for d in op.get("tasks", []):
                self.db.session.add(self._task_from_dict(user_id, d))
        elif kind == "completed":
            # Undo "mark done" → bring the task back, drop its Done entry and
            # any repeat that was created for next time.
            for item in op.get("items", []):
                if self.uncomplete_task is not None:
                    self.uncomplete_task(user_id, item.get("done_id"), item.get("respawn_id"))
                self.db.session.add(self._task_from_dict(user_id, item.get("task") or {}))
        elif kind == "updated":
            # Undo an edit → restore prior field values (recreate if since deleted).
            for d in op.get("before", []):
                task = self.Task.query.filter_by(id=d.get("id"), user_id=user_id).first()
                if task:
                    for field in _EDITABLE_FIELDS:
                        if field in d:
                            setattr(task, field, d[field])
                    # Subtasks live outside _EDITABLE_FIELDS; restore when snapshotted.
                    if "subtasks" in d:
                        task.subtasks = json.dumps(d.get("subtasks") or [])
                else:
                    self.db.session.add(self._task_from_dict(user_id, d))

    def _task_from_dict(self, user_id, d):
        max_pos = (self.db.session.query(self.db.func.max(self.Task.position))
                   .filter_by(user_id=user_id).scalar() or 0)
        # The hat may have been deleted since the task was.
        hat = (self.Hat.query.filter_by(id=d.get("hat_id"), user_id=user_id).first()
               if d.get("hat_id") else None)
        return self.Task(
            user_id=user_id,
            hat_id=hat.id if hat else None,
            description=d.get("description", ""),
            category=d.get("category", "") or "",
            priority=d.get("priority", "") or "",
            recurring=d.get("recurring", "") or "",
            due=d.get("due"),
            position=d.get("position") or (max_pos + 1),
            subtasks=json.dumps(d.get("subtasks", [])) if d.get("subtasks") else "[]",
            duration=d.get("duration") or 30,
            scheduled_time=d.get("scheduled_time"),
            scheduled_date=d.get("scheduled_date"),
            notes=d.get("notes") or None,
            # An undone delete is the same task, so it keeps its age.
            created_at=_parse_iso(d.get("created_at")) or datetime.utcnow(),
        )

    def _save_undo(self, user_id, undo_ops, actions):
        summary = self._summarize(actions)
        entry = self.ChatUndo(user_id=user_id, summary=summary, payload=json.dumps(undo_ops))
        self.db.session.add(entry)
        self.db.session.commit()

        # Trim to the most recent MAX_UNDO_ENTRIES per user.
        stale = (self.ChatUndo.query.filter_by(user_id=user_id)
                 .order_by(self.ChatUndo.id.desc())
                 .offset(MAX_UNDO_ENTRIES).all())
        for s in stale:
            self.db.session.delete(s)
        if stale:
            self.db.session.commit()
        return entry.id

    def _summarize(self, actions):
        parts = []
        for a in actions:
            n = a.get("count", 0)
            verb = a.get("action")
            parts.append(f"{verb} {n} task{'s' if n != 1 else ''}")
        return ", ".join(parts) or "no changes"
