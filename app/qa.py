"""Grounded Q&A over a generated brief's context ("Ask your assistant")."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.brief import StoredBrief
from app.cache import brief_store
from app.config import get_settings
from app.llm import prompts
from app.llm.client import get_llm
from app.models import AskResponse, QAAnswer
from app.prioritizer import score_items


class BriefNotFound(KeyError):
    pass


async def answer(brief_id: str, question: str) -> AskResponse:
    stored: StoredBrief | None = brief_store.get(brief_id)
    if stored is None:
        raise BriefNotFound(brief_id)

    items = score_items(list(stored.all_items))[:40]  # most relevant first, bounded
    by_id = {i.id: i for i in items}
    resp = stored.response
    system = prompts.QA_SYSTEM.format(tone=resp.tone.value)
    prompt = prompts.build_qa_prompt(question, resp.brief, items, datetime.now(ZoneInfo(stored.timezone)),
                                     resp.location)
    out = await get_llm().generate(system, prompt, QAAnswer, model=get_settings().qa_model, temperature=0.3)
    citations = [by_id[i] for i in dict.fromkeys(out.cited_item_ids) if i in by_id]
    return AskResponse(answer=out.answer.strip(), answerable=out.answerable, citations=citations)
