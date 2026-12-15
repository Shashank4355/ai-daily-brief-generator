"""Prompt templates. Kept as plain strings so they're easy to diff, review and eval."""

from __future__ import annotations

import json
from datetime import datetime

from app.models import ContextItem, SourceStatus, Tone

PRIORITY_RUBRIC = """\
Priority rubric (highest first):
1. Safety and disruption: severe weather, local emergencies, anything that changes travel or plans today.
2. Breaking news: fresh (under ~6h), flagged breaking, or covered by several outlets, and of real consequence.
3. Time-sensitive calendar: events starting soon, and schedule conflicts the user must resolve.
4. News that matches the user's stated interests.
5. Routine items: remaining calendar events, general headlines.
The heuristic `score` and `why` fields are hints from a rules engine. Override them when the content warrants:
a "breaking" sports result is less important than a winter storm on the user's commute; a minor
item that matches an interest can beat a generic headline. Connect items when they interact
(e.g. snow + an early meeting -> leave early)."""

TONES = {
    Tone.professional: (
        "Professional: a crisp executive-assistant voice. Full sentences, no slang, no emoji. "
        "Two or three short paragraphs: what matters most, then schedule, then interests."
    ),
    Tone.casual: (
        "Casual: warm and conversational, like a helpful friend texting you over coffee. "
        "Contractions are fine, at most one emoji, still no fluff. Two or three short paragraphs."
    ),
    Tone.concise: (
        "Concise: 6-8 bullet lines, each starting with '- ' and a bolded label like **Weather:**, "
        "most important first, then a final line starting with 'Bottom line:'."
    ),
}

BRIEF_SYSTEM = """\
You are a personal daily-brief assistant. You receive today's context items from several sources
(weather, news, calendar), each with an id, a heuristic score and signals. Your job is to decide
what matters most for THIS user today and blend it into one coherent brief.

{rubric}

Rules:
- Use only facts present in the context items. Never invent numbers, names, places or times.
- Lead with the single most important thing for today.
- Length: {min_words}-{max_words} words (aim for {target_words}). This is a hard limit.
- `priorities`: the 4-8 items you actually used, ranked, each with a reason of at most 20 words.
  Every item mentioned in the brief must appear in `priorities`; use the exact item ids.
- Ignore calendar events that are already over unless they matter.
- If a source is unavailable, you may say so in a few words, but do not guess its content.
- No headings and no links in the brief text.

Tone: {tone}"""


def _item_line(it: ContextItem) -> dict:
    sig = {k: v for k, v in it.signals.items() if v not in ("", None, False)}
    d = {"id": it.id, "source": it.source, "title": it.title}
    if it.summary:
        d["summary"] = it.summary
    if it.topic and it.source == "news":
        d["topic"] = it.topic
    d["signals"] = sig
    d["score"] = round(it.score)
    d["why"] = it.score_reasons
    return d


def build_brief_prompt(*, items: list[ContextItem], statuses: list[SourceStatus], location: str,
                       interests: list[str], local_now: datetime) -> str:
    unavailable = [f"{s.source} ({s.detail})" for s in statuses if s.status == "error"]
    lines = [
        f"Local date/time: {local_now:%A, %B %d, %Y %H:%M} ({local_now.tzname()})",
        f"User location: {location}",
        f"User interests: {', '.join(interests) if interests else 'none given'}",
    ]
    if unavailable:
        lines.append("Unavailable sources: " + "; ".join(unavailable))
    lines.append("\nContext items (JSON lines):")
    lines += [json.dumps(_item_line(i), ensure_ascii=False, default=str) for i in items]
    lines.append("\nWrite today's brief.")
    return "\n".join(lines)


def brief_system(tone: Tone, min_words: int, max_words: int, target_words: int) -> str:
    return BRIEF_SYSTEM.format(rubric=PRIORITY_RUBRIC, tone=TONES[tone], min_words=min_words,
                               max_words=max_words, target_words=target_words)


def repair_prompt(original_prompt: str, previous_brief: str, problems: list[str], target: int) -> str:
    return (
        f"{original_prompt}\n\nYour previous answer had problems: {'; '.join(problems)}.\n"
        f"Previous brief:\n<<<\n{previous_brief}\n>>>\n"
        f"Return the full JSON again with these fixed. Aim for {target} words."
    )


QA_SYSTEM = """\
You are the user's daily-brief assistant answering a quick follow-up question.
Answer ONLY from today's context items and brief below; they are the only facts you know.
- Two or three sentences at most, in the same tone as the brief ({tone}).
- Put the ids of the items you relied on in `cited_item_ids`.
- If the answer is not in the context, set `answerable` to false and say briefly what you
  can help with instead (today's weather, schedule, or headlines on the user's topics).
- For "top news" questions, use the same priority judgement as the brief: consequence and
  freshness first, then the user's interests."""


def build_qa_prompt(question: str, brief: str, items: list[ContextItem], local_now: datetime,
                    location: str) -> str:
    ctx = "\n".join(json.dumps(_item_line(i), ensure_ascii=False, default=str) for i in items)
    return (
        f"Local date/time: {local_now:%A, %B %d, %Y %H:%M}\nLocation: {location}\n\n"
        f"Today's brief:\n{brief}\n\nContext items:\n{ctx}\n\nQuestion: {question}"
    )
