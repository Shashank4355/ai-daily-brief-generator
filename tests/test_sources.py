import json
from datetime import datetime
from zoneinfo import ZoneInfo

from conftest import FIXTURES

from app.models import CalendarEvent
from app.sources import calendar_source, news, weather


def test_parse_google_news_feed():
    entries = news.parse_feed((FIXTURES / "sample_feed.xml").read_bytes(), "AI", limit=5)
    assert len(entries) == 2
    a, b = entries
    assert a["title"] == "Major AI lab releases new open-weight model"
    assert a["publisher"] == "The Verge"
    assert a["summary"] == ""  # Google's summary only repeats the headline
    assert a["published"].startswith("2026-12-15T10:00")
    assert b["summary"] == "Shipments were paused pending review."


def test_news_dedup_and_signals():
    entries = news._mock_entries(["AI", "Real estate"])
    items = news.to_items(entries, ["AI", "Real estate"])
    quake = [i for i in items if "earthquake" in i.title.lower()]
    assert len(quake) == 1, "two outlets covering the same quake should merge"
    q = quake[0]
    assert q.signals["breaking"] is True
    assert q.signals["coverage"] == 2
    assert q.signals["top_story"] is True
    ai = next(i for i in items if "open-weight" in i.title)
    assert ai.signals["interest_match"] == "ai"


def test_interest_match_uses_word_boundaries():
    e = {"title": "Mumbai mayor opens new metro line", "topic": "Local", "publisher": "X", "published": None}
    [item] = news.to_items([e], ["AI"])
    assert item.signals["interest_match"] == ""


def test_forecast_flags_from_fixture():
    data = json.loads((weather.FIXTURES / "forecast.json").read_text(encoding="utf-8"))
    place = weather.Place(**json.loads((weather.FIXTURES / "geocode.json").read_text(encoding="utf-8")))
    [item] = weather.forecast_to_items(data, place)
    assert item.signals["severity"] == 3  # WMO 75 = heavy snow
    assert "snow likely" in item.signals["flags"]  # snow, not "bring an umbrella"
    assert "High 31°F" in item.summary
    assert "Snow chance 85%" in item.summary and "mph" in item.summary
    assert "10:00-16:00" in item.summary  # hours with >=50% precipitation probability


def test_pick_place_prefers_state_qualifier():
    results = [
        {"name": "Springfield", "admin1": "Missouri", "country": "United States", "country_code": "US"},
        {"name": "Springfield", "admin1": "Illinois", "country": "United States", "country_code": "US"},
    ]
    assert weather._pick_place(results, " IL")["admin1"] == "Illinois"
    assert weather._pick_place(results, "")["admin1"] == "Missouri"


def test_calendar_signals():
    tz = "America/Denver"
    now = datetime(2026, 12, 15, 13, 15, tzinfo=ZoneInfo(tz))
    items = calendar_source.build_items(calendar_source.SAMPLE_EVENTS, tz, now=now)
    by_title = {i.title: i for i in items}
    assert by_title["Team standup"].signals["is_past"] is True
    walk = by_title["Property walkthrough - Building C"]
    assert walk.signals["minutes_until_start"] == 45
    assert walk.signals["conflict"] is True
    assert "OVERLAPS" in walk.summary
    assert by_title["Gym"].signals["conflict"] is False


def test_calendar_skips_unparseable_times():
    items = calendar_source.build_items([CalendarEvent(title="bad", start="soon")], "UTC")
    assert items == []
