from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
GOOD = " ".join(["word"] * 200)
BODY = {"location": "Lehi, UT", "interests": ["AI", "Real estate"], "tone": "casual"}


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["mock_data"] is True


def test_brief_end_to_end_with_stub(stub_llm):
    stub_llm.briefs = [GOOD]
    r = client.post("/api/brief", json=BODY)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["word_count"] == 200
    assert b["tone"] == "casual"
    assert [p["item"]["id"] for p in b["priorities"]] == ["w1", "n1"]  # hallucinated id dropped
    assert any("zzz" in w for w in b["warnings"])
    assert {s["source"]: s["status"] for s in b["sources"]} == {"weather": "mock", "news": "mock", "calendar": "mock"}
    # one LLM call, and the prompt carries the rubric, tone and item ids
    assert len(stub_llm.calls) == 1
    call = stub_llm.calls[0]
    assert "Breaking news" in call["system"] and "Casual" in call["system"]
    assert '"id": "w1"' in call["prompt"]


def test_brief_too_long_triggers_one_repair(stub_llm):
    stub_llm.briefs = [" ".join(["word"] * 400), GOOD]
    b = client.post("/api/brief", json=BODY).json()
    assert len(stub_llm.calls) == 2
    assert "400 words" in stub_llm.calls[1]["prompt"]
    assert b["word_count"] == 200


def test_repair_failure_is_reported_not_fatal(stub_llm):
    stub_llm.briefs = ["too short", "still too short"]
    b = client.post("/api/brief", json=BODY).json()
    assert b["warnings"] and "words" in b["warnings"][0]


def test_empty_calendar_is_skipped(stub_llm):
    b = client.post("/api/brief", json=BODY | {"calendar": []}).json()
    cal = next(s for s in b["sources"] if s["source"] == "calendar")
    assert cal["status"] == "skipped"


def test_ask_grounded_and_citations_filtered(stub_llm):
    brief_id = client.post("/api/brief", json=BODY).json()["brief_id"]
    r = client.post("/api/ask", json={"brief_id": brief_id, "question": "What's the top news today?"})
    assert r.status_code == 200
    d = r.json()
    assert d["answerable"] is True
    assert [c["id"] for c in d["citations"]] == ["n1"]
    assert "Answer ONLY from today's context" in stub_llm.calls[-1]["system"]


def test_ask_unknown_brief_404(stub_llm):
    r = client.post("/api/ask", json={"brief_id": "nope", "question": "hello?"})
    assert r.status_code == 404


def test_validation_rejects_bad_input():
    assert client.post("/api/brief", json={"location": ""}).status_code == 422
