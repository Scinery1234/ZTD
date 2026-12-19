"""
"Plan your year": a short guided goal-setting activity at /plan.

Areas of life (hats) -> aspiration and why -> one focus (a goal with
milestones, or an intention) -> a habit the person writes themselves ->
a plan for hard days -> a first step on a real day.

The AI only drafts: focus ideas, and habit ideas or a gentle "that's big"
note when asked. Everything is the person's to edit. app.py owns the routes
and saving; this module holds the prompts, schemas and pure helpers.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

MODEL = "claude-sonnet-5-5"
EFFORT = "low"                      # short, structured drafts: fast matters
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_FOCUSES = 6

OBSTACLES = {
    "start": ("I can't get started",
              "If I can't get started, I'll do just the first two minutes."),
    "forget": ("I forget",
               "If I forget, I'll do the bad-day version as soon as I remember."),
    "dropoff": ("I start strong, then drop off",
                "If I miss two days, I'll restart with the bad-day version the next morning."),
    "allornothing": ("All or nothing",
                     "If I can't do it properly, I'll do the bad-day version. That still counts."),
    "energy": ("No energy",
               "If I'm running on empty, I'll rest first and do the bad-day version."),
    "hardonme": ("I'm hard on myself",
                 "If I tell myself I've failed, I'll remember a missed day isn't failing, and start small again."),
    "dread": ("Dread or avoidance",
              "If I'm dreading it, I'll take three slow breaths and just begin the first step."),
}


def plan_year(today: date | None = None) -> int:
    """From October on, people are planning next year."""
    today = today or date.today()
    return today.year + 1 if today.month >= 10 else today.year


def default_first_step_date(today: date | None = None) -> str:
    """The first Monday of the plan year if it's still ahead, else tomorrow."""
    today = today or date.today()
    year = plan_year(today)
    if year > today.year:
        d = date(year, 1, 1)
        while d.weekday() != 0:
            d += timedelta(days=1)
        return d.isoformat()
    return (today + timedelta(days=1)).isoformat()


# ── AI drafts ────────────────────────────────────────────────────────────────
_STYLE = (
    "You help people set goals they'll actually keep, building on what "
    "they're already good at and what gives them energy. Never mention "
    "diagnoses or labels. Write in "
    "plain, warm, everyday words, using their own words where you can. Be "
    "specific to what they wrote, never generic advice. Phrase things as "
    "something to DO, not something to avoid."
)

_FOCUS_SCHEMA = {
    "type": "object",
    "properties": {
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "focus": {"type": "string"},
                    "kind": {"type": "string", "enum": ["goal", "intention"]},
                    "milestones": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["focus", "kind", "milestones"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["ideas"],
    "additionalProperties": False,
}

_HABIT_SCHEMA = {
    "type": "object",
    "properties": {
        "too_big": {"type": "boolean"},
        "note": {"type": "string"},
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "habit": {"type": "string"},
                    "small": {"type": "string"},
                },
                "required": ["habit", "small"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["too_big", "note", "ideas"],
    "additionalProperties": False,
}


def _ask(client, prompt: str, schema: dict) -> dict:
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=4000,
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
        betas=[FALLBACK_BETA],
        fallbacks="default",
        system=_STYLE,
        messages=[{"role": "user", "content": prompt}],
    )
    if response.stop_reason == "refusal":
        return {}
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


def _clip(value, n=300) -> str:
    return (value or "").strip()[:n] if isinstance(value, str) else ""


def focus_ideas(client, area: str, aspiration: str, why: str, year: int) -> list:
    prompt = (
        f"Area of life: {_clip(area, 60)}\n"
        f"A year from now they'd love this to be true: {_clip(aspiration)}\n"
        f"Why it matters to them: {_clip(why)}\n\n"
        f"Suggest 3 different focuses for {year} that would move them towards "
        "that. Each is one short line (under 70 characters), something they "
        "will do. Mark it 'goal' if it has a clear finish line, with 2 or 3 "
        "milestones spread across the year (short lines); or 'intention' if "
        "it's an ongoing direction, with no milestones. Make the three "
        "genuinely different: e.g. one small, one stretching, one a different angle."
    )
    data = _ask(client, prompt, _FOCUS_SCHEMA)
    ideas = []
    for i in (data.get("ideas") or [])[:3]:
        focus = _clip(i.get("focus"), 120)
        if not focus:
            continue
        kind = i.get("kind") if i.get("kind") in ("goal", "intention") else "goal"
        ms = [_clip(m, 120) for m in (i.get("milestones") or []) if _clip(m, 120)][:4]
        ideas.append({"focus": focus, "kind": kind, "milestones": ms if kind == "goal" else []})
    return ideas


def habit_help(client, focus: str, aspiration: str, habit: str = "") -> dict:
    if habit.strip():
        prompt = (
            f"Their focus: {_clip(focus)}\nTheir bigger aspiration: {_clip(aspiration)}\n"
            f"The habit they wrote: {_clip(habit)}\n\n"
            "Is this habit small enough to keep on an ordinary, low-energy day? "
            "Set too_big true only if it clearly isn't (e.g. 'gym every day for "
            "an hour'). If too_big, write a kind one-sentence note (no lecture) "
            "and offer 2 smaller versions; otherwise leave note empty and ideas "
            "empty. Each idea: 'habit' is tied to something they already do "
            "('after breakfast, …'), and 'small' is a two-minute version for bad days."
        )
    else:
        prompt = (
            f"Their focus: {_clip(focus)}\nTheir bigger aspiration: {_clip(aspiration)}\n\n"
            "Suggest 3 small habits that would move them towards this focus. "
            "Each 'habit' is tied to something they already do ('after "
            "breakfast, …') and takes under 15 minutes; 'small' is a two-minute "
            "version for bad days. Set too_big false and note empty."
        )
    data = _ask(client, prompt, _HABIT_SCHEMA)
    ideas = [{"habit": _clip(i.get("habit"), 160), "small": _clip(i.get("small"), 160)}
             for i in (data.get("ideas") or [])[:3] if _clip(i.get("habit"), 160)]
    return {"too_big": bool(data.get("too_big")) and bool(habit.strip()),
            "note": _clip(data.get("note"), 300), "ideas": ideas}


# ── Saving ───────────────────────────────────────────────────────────────────
def clean_plan(payload: dict) -> dict:
    """Validate and trim what the browser sends before anything is saved."""
    areas = []
    for a in (payload.get("areas") or [])[:8]:
        name = _clip(a, 40)
        if name and name.lower() not in {x.lower() for x in areas}:
            areas.append(name)
    focuses = []
    for f in (payload.get("focuses") or [])[:10]:
        if len(focuses) >= MAX_FOCUSES:
            break
        if not isinstance(f, dict):
            continue
        focus = _clip(f.get("focus"), 200)
        area = _clip(f.get("area"), 40)
        if not focus or not area:
            continue
        kind = f.get("kind") if f.get("kind") in ("goal", "intention") else "goal"
        step = f.get("first_step") or {}
        sdate = _clip(step.get("date"), 10)
        stime = _clip(step.get("time"), 5)
        focuses.append({
            "area": area,
            "aspiration": _clip(f.get("aspiration"), 300),
            "why": _clip(f.get("why"), 300),
            "focus": focus,
            "kind": kind,
            "milestones": [_clip(m, 200) for m in (f.get("milestones") or []) if _clip(m, 200)][:5]
                          if kind == "goal" else [],
            "habit": _clip(f.get("habit"), 200),
            "frequency": "weekly" if f.get("frequency") == "weekly" else "daily",
            "small": _clip(f.get("small"), 200),
            "obstacle": f.get("obstacle") if f.get("obstacle") in OBSTACLES else "",
            "if_then": _clip(f.get("if_then"), 300),
            "first_step": {
                "text": _clip(step.get("text"), 200),
                "date": sdate if len(sdate) == 10 else "",
                "time": stime if len(stime) == 5 and stime[2] == ":" else "",
            },
        })
    for f in focuses:
        if f["area"].lower() not in {a.lower() for a in areas}:
            areas.append(f["area"])
    return {"areas": areas, "focuses": focuses}


AREA_EMOJI = {
    "work": "💼", "career": "💼", "study": "📚", "studies": "📚", "health": "💪", "home": "🏡",
    "people": "🤝", "friends": "🤝", "relationships": "❤️", "family": "👪", "money": "💰",
    "finances": "💰", "finance": "💰", "creativity": "🎨", "rest": "🌙", "fun": "🎉",
    "growth": "🌱", "personal": "🌱",
}


def emoji_for(area: str) -> str:
    return AREA_EMOJI.get(area.strip().lower().split()[0] if area.strip() else "", "🎩")
