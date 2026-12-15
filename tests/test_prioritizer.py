from app.models import ContextItem
from app.prioritizer import score_items, select_for_llm


def news(id_, **signals):
    base = {"age_hours": 5.0, "coverage": 1}
    return ContextItem(id=id_, source="news", title=id_, signals=base | signals)


def cal(id_, **signals):
    base = {"minutes_until_start": 300, "is_past": False, "in_progress": False, "conflict": False, "start_local": "14:00"}
    return ContextItem(id=id_, source="calendar", title=id_, signals=base | signals)


def wx(sev):
    return ContextItem(id="w1", source="weather", title="wx", signals={"severity": sev, "flags": ""})


def test_breaking_news_outranks_routine_news_and_events():
    ranked = score_items([
        news("routine", age_hours=10),
        cal("later meeting", minutes_until_start=400),
        news("breaking", breaking=True, age_hours=1, coverage=3, top_story=True),
    ])
    assert ranked[0].id == "breaking"
    assert "breaking" in ranked[0].score_reasons


def test_breaking_flag_ignored_when_stale():
    fresh = score_items([news("x", breaking=True, age_hours=2)])[0].score
    stale = score_items([news("y", breaking=True, age_hours=30)])[0].score
    assert fresh - stale >= 40


def test_severe_weather_beats_interest_news():
    ranked = score_items([news("ai", interest_match="ai", age_hours=4), wx(3)])
    assert ranked[0].id == "w1"


def test_calendar_conflict_and_imminence():
    ranked = score_items([
        cal("past", is_past=True),
        cal("soon", minutes_until_start=45),
        cal("clash", conflict=True),
    ])
    assert [i.id for i in ranked][:2] == ["clash", "soon"]
    assert ranked[-1].id == "past"


def test_select_keeps_weather_and_upcoming_events_under_budget():
    items = [news(f"n{i}", interest_match="ai", breaking=True, age_hours=1) for i in range(20)]
    items += [wx(0), cal("c1"), cal("old", is_past=True)]
    picked = select_for_llm(items, max_items=6)
    ids = {i.id for i in picked}
    assert len(picked) == 6
    assert {"w1", "c1"} <= ids
    assert "old" not in ids
