import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["USE_MOCK_DATA"] = "true"
os.environ.setdefault("GEMINI_API_KEY", "test-key-not-used")

from app.cache import brief_store, fetch_cache  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.llm.client import set_llm  # noqa: E402
from app.models import LLMBrief, Priority, QAAnswer  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


class StubLLM:
    """Deterministic stand-in for Gemini. `briefs` is a queue of brief texts to return."""

    model = "stub-model"

    def __init__(self, briefs=None):
        self.briefs = list(briefs or [])
        self.calls = []

    async def generate(self, system, prompt, schema, *, model=None, temperature=0.4):
        self.calls.append({"system": system, "prompt": prompt, "schema": schema.__name__})
        if schema is LLMBrief:
            text = self.briefs.pop(0) if self.briefs else " ".join(["word"] * 200)
            return LLMBrief(
                headline="Snowy start, busy afternoon",
                brief=text,
                priorities=[
                    Priority(item_id="w1", rank=1, reason="Heavy snow affects the commute"),
                    Priority(item_id="n1", rank=2, reason="Breaking, widely covered"),
                    Priority(item_id="zzz", rank=3, reason="hallucinated id, should be dropped"),
                ],
            )
        return QAAnswer(answer="The top story is the earthquake.", cited_item_ids=["n1", "nope"], answerable=True)


@pytest.fixture(autouse=True)
def _reset():
    get_settings.cache_clear()
    fetch_cache.clear()
    brief_store.clear()
    yield
    set_llm(None)


@pytest.fixture
def stub_llm():
    stub = StubLLM()
    set_llm(stub)
    return stub
