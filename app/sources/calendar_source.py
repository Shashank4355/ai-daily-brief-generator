"""Simulated calendar: events from the request (or sample events), turned into
items with time-awareness signals (minutes until start, overlaps, already past)."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.models import CalendarEvent, ContextItem

SAMPLE_EVENTS = [
    CalendarEvent(title="Team standup", start="09:00", end="09:15", location="Zoom"),
    CalendarEvent(title="1:1 with manager", start="11:30", end="12:00"),
    CalendarEvent(title="Property walkthrough - Building C", start="14:00", end="15:00",
                  location="Lehi campus", notes="Bring inspection checklist"),
    CalendarEvent(title="Quarterly planning review", start="14:30", end="15:30", location="Conf Room 2"),
    CalendarEvent(title="Gym", start="18:00", end="19:00"),
]


def _parse(value: str, today: datetime, tz: ZoneInfo) -> datetime:
    value = value.strip()
    if len(value) <= 5 and ":" in value:  # "HH:MM"
        hh, mm = value.split(":")
        return datetime.combine(today.date(), time(int(hh), int(mm)), tzinfo=tz)
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def build_items(events: list[CalendarEvent], tz_name: str, now: datetime | None = None) -> list[ContextItem]:
    tz = ZoneInfo(tz_name or "UTC")
    now = (now or datetime.now(tz)).astimezone(tz)

    parsed = []
    for ev in events:
        try:
            start = _parse(ev.start, now, tz)
            end = _parse(ev.end, now, tz) if ev.end else start + timedelta(minutes=30)
        except (ValueError, TypeError):
            continue
        parsed.append((ev, start, end))
    parsed.sort(key=lambda x: x[1])

    items = []
    for n, (ev, start, end) in enumerate(parsed, start=1):
        conflicts = [o.title for o, s, e in parsed if o is not ev and s < end and start < e]
        mins = int((start - now).total_seconds() // 60)
        when = f"{start:%H:%M}-{end:%H:%M}"
        summary = f"{when}" + (f" at {ev.location}" if ev.location else "")
        if ev.notes:
            summary += f". Note: {ev.notes}"
        if conflicts:
            summary += f". OVERLAPS with: {', '.join(conflicts)}"
        items.append(ContextItem(
            id=f"c{n}",
            source="calendar",
            title=ev.title,
            summary=summary,
            published_at=start,
            topic="calendar",
            signals={
                "minutes_until_start": mins,
                "is_past": end < now,
                "in_progress": start <= now < end,
                "conflict": bool(conflicts),
                "start_local": f"{start:%H:%M}",
            },
        ))
    return items
