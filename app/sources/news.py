"""News via RSS: Google News search per interest, top stories, local news, and custom feeds.

All feeds are public RSS, so no API key is needed. Each feed is cached by its
normalized topic, which is the dimension users share.
"""

from __future__ import annotations

import asyncio
import calendar
import html
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus

import feedparser
import httpx

from app.cache import fetch_cache
from app.config import get_settings
from app.models import ContextItem

FIXTURES = Path(__file__).parent / "fixtures"
GN_PARAMS = "hl=en-US&gl=US&ceid=US:en"
TOP_STORIES_URL = f"https://news.google.com/rss?{GN_PARAMS}"
BREAKING_WORDS = re.compile(r"\b(breaking|just in|developing|live updates?|urgent|alert)\b", re.I)
TAG_RE = re.compile(r"<[^>]+>")
WORD_RE = re.compile(r"[a-z0-9]+")
STOP = set("the a an and or of to in on for with at by from is are was be as it its this that after over new says".split())


def search_url(topic: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(topic)}+when:1d&{GN_PARAMS}"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", text or ""))).strip()


def _split_publisher(title: str, entry_source: str | None) -> tuple[str, str | None]:
    """Google News titles look like 'Headline - Publisher'."""
    if entry_source and title.endswith(f" - {entry_source}"):
        return title[: -len(entry_source) - 3], entry_source
    head, sep, tail = title.rpartition(" - ")
    if sep and 0 < len(tail) <= 40:
        return head, tail
    return title, entry_source


def parse_feed(raw: str | bytes, topic: str, limit: int) -> list[dict]:
    """Parse RSS/Atom text into plain dicts (JSON-serializable so they can be cached)."""
    feed = feedparser.parse(raw)
    out = []
    for e in feed.entries[: limit * 2]:
        published = None
        if getattr(e, "published_parsed", None) or getattr(e, "updated_parsed", None):
            ts = e.get("published_parsed") or e.get("updated_parsed")
            published = datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc).isoformat()
        src = e.get("source", {}).get("title") if isinstance(e.get("source"), dict) else None
        title, publisher = _split_publisher(_clean(e.get("title", "")), src)
        if not title:
            continue
        summary = _clean(e.get("summary", ""))
        # Google News summaries just repeat the headline + publisher; drop them.
        if summary.startswith(title[:40]):
            summary = ""
        out.append({
            "title": title,
            "publisher": publisher or feed.feed.get("title"),
            "summary": summary[:400],
            "url": e.get("link"),
            "published": published,
            "topic": topic,
        })
        if len(out) >= limit:
            break
    return out


async def _fetch_feed(url: str, topic: str, limit: int, client: httpx.AsyncClient) -> tuple[list[dict], str]:
    key = f"rss:{url}"
    if (cached := fetch_cache.get(key)) is not None:
        return cached, "cached"
    resp = await client.get(url, headers={"User-Agent": "daily-brief-demo/1.0"}, follow_redirects=True)
    resp.raise_for_status()
    entries = parse_feed(resp.content, topic, limit)
    fetch_cache.set(key, entries, get_settings().cache_ttl_s)
    return entries, "live"


def _mock_entries(topics: list[str]) -> list[dict]:
    """Fixture headlines with timestamps relative to now, so recency logic behaves."""
    data = json.loads((FIXTURES / "news.json").read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    wanted = {t.lower() for t in topics}
    out = []
    for e in data:
        if e["topic"] in ("Top stories", "Local") or e["topic"].lower() in wanted or not wanted:
            entry = {k: v for k, v in e.items() if k != "age_hours"}
            entry["published"] = (now - timedelta(hours=e.get("age_hours", 6))).isoformat()
            out.append(entry)
    return out


def _tokens(title: str) -> set[str]:
    return {w for w in WORD_RE.findall(title.lower()) if w not in STOP and len(w) > 2}


def to_items(entries: list[dict], interests: list[str]) -> list[ContextItem]:
    """Deduplicate across feeds and attach signals (recency, breaking, coverage, interest match)."""
    now = datetime.now(timezone.utc)
    interest_terms = [i.lower() for i in interests]
    clusters: list[dict] = []
    for e in entries:
        toks = _tokens(e["title"])
        for c in clusters:
            inter = len(toks & c["tokens"])
            if inter and inter / max(1, min(len(toks), len(c["tokens"]))) >= 0.6:
                c["coverage"] += 1
                c["topics"].add(e["topic"])
                c["publishers"].add(e.get("publisher") or "")
                break
        else:
            clusters.append({
                "entry": e, "tokens": toks, "coverage": 1,
                "topics": {e["topic"]}, "publishers": {e.get("publisher") or ""},
            })

    items = []
    for n, c in enumerate(clusters, start=1):
        e = c["entry"]
        published = datetime.fromisoformat(e["published"]) if e.get("published") else None
        age_h = round((now - published).total_seconds() / 3600, 1) if published else 24.0
        text = f"{e['title']} {e.get('summary', '')}".lower()
        matched = sorted(
            {i for i in interest_terms if re.search(rf"\b{re.escape(i)}\b", text)}  # "AI" must not match "Mumbai"
            | {t.lower() for t in c["topics"] if t.lower() in interest_terms}
        )
        items.append(ContextItem(
            id=f"n{n}",
            source="news",
            title=e["title"],
            summary=(e.get("summary") or "") + (f" (via {e['publisher']})" if e.get("publisher") else ""),
            url=e.get("url"),
            published_at=published,
            topic=", ".join(sorted(c["topics"])),
            signals={
                "age_hours": max(age_h, 0.0),
                "breaking": bool(BREAKING_WORDS.search(e["title"])),
                "coverage": len([p for p in c["publishers"] if p]) or c["coverage"],
                "top_story": "Top stories" in c["topics"],
                "local": "Local" in c["topics"],
                "interest_match": ", ".join(matched),
            },
        ))
    return items


async def fetch_news(
    interests: list[str], rss_urls: list[str], city: str, client: httpx.AsyncClient
) -> tuple[list[ContextItem], str, str | None]:
    """Returns (items, status, detail)."""
    settings = get_settings()
    if settings.use_mock_data:
        return to_items(_mock_entries(interests), interests), "mock", None

    per = settings.max_news_per_topic
    jobs = [(TOP_STORIES_URL, "Top stories", 5), (search_url(f'"{city}"'), "Local", 3)]
    jobs += [(search_url(t), t, per) for t in interests]
    jobs += [(u, "Custom feed", per) for u in rss_urls]

    results = await asyncio.gather(*(_fetch_feed(u, t, n, client) for u, t, n in jobs), return_exceptions=True)
    entries, failed, statuses = [], [], set()
    for (url, topic, _), res in zip(jobs, results):
        if isinstance(res, Exception):
            failed.append(topic)
            continue
        entries.extend(res[0])
        statuses.add(res[1])

    if not entries:
        raise RuntimeError("all news feeds failed: " + ", ".join(failed))
    status = "live" if "live" in statuses else "cached"
    detail = f"failed feeds: {', '.join(failed)}" if failed else None
    return to_items(entries, interests), status, detail
