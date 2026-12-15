"""Request/response and internal data models."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class Tone(str, Enum):
    professional = "professional"
    casual = "casual"
    concise = "concise"


class CalendarEvent(BaseModel):
    title: str
    start: str = Field(description="Local time 'HH:MM' today, or ISO datetime")
    end: str | None = None
    location: str | None = None
    notes: str | None = None


class BriefRequest(BaseModel):
    location: str = Field(min_length=2, max_length=120, examples=["Lehi, UT"])
    interests: list[str] = Field(default_factory=list, max_length=8, examples=[["AI", "real estate"]])
    rss_urls: list[str] = Field(default_factory=list, max_length=5)
    tone: Tone = Tone.professional
    calendar: list[CalendarEvent] | None = Field(
        default=None, description="Simulated calendar. null -> sample events; [] -> no calendar."
    )

    @field_validator("interests")
    @classmethod
    def _clean_interests(cls, v: list[str]) -> list[str]:
        seen, out = set(), []
        for t in (s.strip() for s in v):
            if t and t.lower() not in seen:
                seen.add(t.lower())
                out.append(t[:60])
        return out


SourceName = Literal["weather", "news", "calendar"]


class ContextItem(BaseModel):
    """One normalized piece of information from any source."""

    id: str
    source: SourceName
    title: str
    summary: str = ""
    url: str | None = None
    published_at: datetime | None = None
    topic: str | None = None
    signals: dict[str, float | int | bool | str] = Field(default_factory=dict)
    score: float = 0.0
    score_reasons: list[str] = Field(default_factory=list)


class SourceStatus(BaseModel):
    source: SourceName
    status: Literal["live", "cached", "mock", "fallback", "error", "skipped"]
    items: int = 0
    detail: str | None = None
    latency_ms: int | None = None


# ---- LLM structured output -------------------------------------------------


class Priority(BaseModel):
    item_id: str = Field(description="id of a context item")
    rank: int = Field(description="1 = most important")
    reason: str = Field(description="One short sentence: why this matters today for this user")


class LLMBrief(BaseModel):
    priorities: list[Priority] = Field(description="Items selected for the brief, most important first")
    headline: str = Field(description="A 3-8 word title for today's brief")
    brief: str = Field(description="The daily brief, about 200 words, in the requested tone")


class QAAnswer(BaseModel):
    answer: str
    cited_item_ids: list[str] = Field(default_factory=list)
    answerable: bool = True


# ---- API responses ---------------------------------------------------------


class RankedItem(BaseModel):
    rank: int
    reason: str
    item: ContextItem


class BriefResponse(BaseModel):
    brief_id: str
    headline: str
    brief: str
    word_count: int
    tone: Tone
    location: str
    local_time: str = Field(description="Generation time in the location's timezone, e.g. 'Tue 07:05 MST'")
    generated_at: datetime
    priorities: list[RankedItem]
    considered_items: int
    sources: list[SourceStatus]
    model: str
    timings_ms: dict[str, int]
    warnings: list[str] = Field(default_factory=list)


class AskRequest(BaseModel):
    brief_id: str
    question: str = Field(min_length=2, max_length=500)


class AskResponse(BaseModel):
    answer: str
    answerable: bool
    citations: list[ContextItem]
