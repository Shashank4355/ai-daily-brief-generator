"""Deterministic pre-scoring.

The LLM makes the final call on priority, but it should not have to wade
through 60 headlines. This stage:
  1. gives every item a transparent heuristic score with human-readable reasons,
  2. keeps the top N (bounded token cost, stable latency),
  3. guarantees coverage (weather and upcoming calendar events are always kept).

The scores and reasons are passed to the LLM as hints, and shown in the UI, so
a reviewer can see why something was considered and where the model disagreed.
"""

from __future__ import annotations

from app.models import ContextItem


def _score_weather(item: ContextItem) -> tuple[float, list[str]]:
    sev = int(item.signals.get("severity", 0))
    score = {0: 25, 1: 45, 2: 70, 3: 90}.get(sev, 25)
    reasons = [f"weather severity {sev}/3"]
    if item.signals.get("flags"):
        reasons.append(f"flags: {item.signals['flags']}")
    return score, reasons


def _score_news(item: ContextItem) -> tuple[float, list[str]]:
    s, reasons = 20.0, []
    age = float(item.signals.get("age_hours", 24))
    if item.signals.get("breaking") and age <= 6:
        s += 40
        reasons.append("breaking")
    if age <= 3:
        s += 15
        reasons.append(f"fresh ({age:.1f}h)")
    elif age <= 12:
        s += 8
    elif age > 24:
        s -= 15
        reasons.append("older than 24h")
    cov = int(item.signals.get("coverage", 1))
    if cov > 1:
        s += min(24, 8 * (cov - 1))
        reasons.append(f"covered by {cov} outlets")
    if item.signals.get("top_story"):
        s += 15
        reasons.append("top story")
    if item.signals.get("local"):
        s += 15
        reasons.append("local")
    if item.signals.get("interest_match"):
        s += 20
        reasons.append(f"matches interest: {item.signals['interest_match']}")
    return s, reasons


def _score_calendar(item: ContextItem) -> tuple[float, list[str]]:
    sig = item.signals
    if sig.get("is_past"):
        return 5, ["already over"]
    if sig.get("in_progress"):
        s, reasons = 60.0, ["in progress now"]
    else:
        mins = int(sig.get("minutes_until_start", 600))
        if mins <= 120:
            s, reasons = 55.0, [f"starts in {mins} min"]
        elif mins <= 360:
            s, reasons = 40.0, [f"today at {sig.get('start_local')}"]
        else:
            s, reasons = 30.0, [f"later today at {sig.get('start_local')}"]
    if sig.get("conflict"):
        s += 25
        reasons.append("schedule conflict")
    return s, reasons


SCORERS = {"weather": _score_weather, "news": _score_news, "calendar": _score_calendar}


def score_items(items: list[ContextItem]) -> list[ContextItem]:
    for it in items:
        it.score, it.score_reasons = SCORERS[it.source](it)
    return sorted(items, key=lambda i: i.score, reverse=True)


def select_for_llm(items: list[ContextItem], max_items: int) -> list[ContextItem]:
    """Top-N by score, but always keep weather and every upcoming calendar event."""
    scored = score_items(items)
    must = [i for i in scored if i.source == "weather" or (i.source == "calendar" and not i.signals.get("is_past"))]
    must = must[:max_items]
    rest = [i for i in scored if i not in must][: max(0, max_items - len(must))]
    keep = {id(i) for i in must + rest}
    return [i for i in scored if id(i) in keep]
