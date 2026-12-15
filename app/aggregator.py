"""Fetch every source in parallel with per-source timeouts and graceful degradation.

A broken source never breaks the brief. It is reported as "error" in the
response, the LLM is told it is unavailable, and the other sources carry on.
We deliberately do NOT substitute sample data for a failed live source, because
showing made-up weather for a real city is worse than saying "unavailable".
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import httpx

from app.config import get_settings
from app.models import BriefRequest, ContextItem, SourceStatus
from app.sources import calendar_source, news, weather


@dataclass
class Gathered:
    items: list[ContextItem] = field(default_factory=list)
    statuses: list[SourceStatus] = field(default_factory=list)
    place_label: str = ""
    timezone: str = "UTC"


async def _timed(coro, timeout: float):
    start = time.perf_counter()
    result = await asyncio.wait_for(coro, timeout)
    return result, int((time.perf_counter() - start) * 1000)


def _err(exc: BaseException) -> str:
    msg = str(exc)[:140]
    return f"{type(exc).__name__}: {msg}" if msg else f"{type(exc).__name__} (timeout?)"


async def gather_context(req: BriefRequest) -> Gathered:
    settings = get_settings()
    out = Gathered()
    city = req.location.split(",")[0].strip()

    async with httpx.AsyncClient(timeout=settings.source_timeout_s) as client:
        # Geocode first: weather needs coordinates, the calendar needs the local timezone.
        place, geo_error = None, None
        try:
            place, _ = await _timed(weather.geocode(req.location, client), settings.source_timeout_s)
            out.place_label, out.timezone, city = place.label, place.timezone, place.name
        except LookupError:
            raise  # unknown place: a user error, surfaced as 422
        except Exception as exc:  # geocoder down: no weather, but news and calendar still work
            geo_error = exc
            out.place_label = req.location

        async def do_weather():
            if place is None:
                raise RuntimeError(f"geocoding failed ({_err(geo_error)})")
            data, status = await weather.fetch_forecast(place, client)
            return weather.forecast_to_items(data, place), status, None

        async def do_news():
            return await news.fetch_news(req.interests, req.rss_urls, city, client)

        names = ["weather", "news"]
        results = await asyncio.gather(
            _timed(do_weather(), settings.source_timeout_s),
            _timed(do_news(), settings.source_timeout_s + 2),
            return_exceptions=True,
        )

    for name, res in zip(names, results):
        if isinstance(res, BaseException):
            out.statuses.append(SourceStatus(source=name, status="error", detail=_err(res)))
            continue
        (items, status, detail), ms = res
        out.items += items
        out.statuses.append(SourceStatus(source=name, status=status, items=len(items), detail=detail, latency_ms=ms))

    # The calendar is simulated and local: no I/O.
    if req.calendar == []:
        out.statuses.append(SourceStatus(source="calendar", status="skipped", detail="no events provided"))
    else:
        events = req.calendar if req.calendar is not None else calendar_source.SAMPLE_EVENTS
        cal_items = calendar_source.build_items(events, out.timezone)
        out.items += cal_items
        out.statuses.append(SourceStatus(
            source="calendar", status="mock" if req.calendar is None else "live", items=len(cal_items),
            detail="sample events" if req.calendar is None else "simulated events from request",
        ))
    return out
