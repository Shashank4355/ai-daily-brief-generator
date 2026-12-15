"""The brief pipeline: gather -> pre-score -> one structured LLM call -> validate/repair -> store."""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.aggregator import gather_context
from app.cache import brief_store
from app.config import get_settings
from app.llm import prompts
from app.llm.client import get_llm
from app.models import BriefRequest, BriefResponse, ContextItem, LLMBrief, RankedItem
from app.prioritizer import select_for_llm

WORD_RE = re.compile(r"[A-Za-z0-9][\w'’.,%°/:-]*")


def count_words(text: str) -> int:
    return len(WORD_RE.findall(text.replace("**", "")))


@dataclass
class StoredBrief:
    """What Q&A needs later: the brief plus every item we gathered (not only the top N)."""

    response: BriefResponse
    all_items: list[ContextItem]
    timezone: str


def validate(out: LLMBrief, item_ids: set[str], min_w: int, max_w: int) -> list[str]:
    """Problems worth a repair call. Unknown ids alone are not: they are dropped (with a warning)."""
    problems = []
    n = count_words(out.brief)
    if not (min_w <= n <= max_w):
        problems.append(f"brief is {n} words, must be {min_w}-{max_w}")
    if not any(p.item_id in item_ids for p in out.priorities):
        problems.append("priorities must list the item ids you used")
    return problems


async def generate_brief(req: BriefRequest) -> BriefResponse:
    s = get_settings()
    llm = get_llm()
    timings: dict[str, int] = {}
    warnings: list[str] = []

    t0 = time.perf_counter()
    ctx = await gather_context(req)
    timings["fetch"] = int((time.perf_counter() - t0) * 1000)

    candidates = select_for_llm(ctx.items, s.max_items_to_llm)
    by_id = {i.id: i for i in candidates}
    local_now = datetime.now(ZoneInfo(ctx.timezone))

    system = prompts.brief_system(req.tone, s.min_words, s.max_words, s.target_words)
    prompt = prompts.build_brief_prompt(items=candidates, statuses=ctx.statuses, location=ctx.place_label,
                                        interests=req.interests, local_now=local_now)

    t1 = time.perf_counter()
    out = await llm.generate(system, prompt, LLMBrief)
    problems = validate(out, set(by_id), s.min_words, s.max_words)
    if problems:  # one repair pass, then accept with a warning
        out = await llm.generate(system, prompts.repair_prompt(prompt, out.brief, problems, s.target_words),
                                 LLMBrief, temperature=0.2)
        problems = validate(out, set(by_id), s.min_words, s.max_words)
        warnings += [f"after repair: {p}" for p in problems]
    timings["llm"] = int((time.perf_counter() - t1) * 1000)
    timings["total"] = int((time.perf_counter() - t0) * 1000)

    unknown = [p.item_id for p in out.priorities if p.item_id not in by_id]
    if unknown:
        warnings.append(f"dropped unknown item ids from ranking: {', '.join(unknown)}")
    ranked, seen = [], set()
    for p in sorted(out.priorities, key=lambda p: p.rank):
        if p.item_id in by_id and p.item_id not in seen:
            seen.add(p.item_id)
            ranked.append(RankedItem(rank=len(ranked) + 1, reason=p.reason, item=by_id[p.item_id]))

    resp = BriefResponse(
        brief_id=uuid.uuid4().hex[:12],
        headline=out.headline.strip(),
        brief=out.brief.strip(),
        word_count=count_words(out.brief),
        tone=req.tone,
        location=ctx.place_label,
        local_time=f"{local_now:%a %b %d, %H:%M} {local_now.tzname()}",
        generated_at=datetime.now(timezone.utc),
        priorities=ranked,
        considered_items=len(candidates),
        sources=ctx.statuses,
        model=llm.model,
        timings_ms=timings,
        warnings=warnings,
    )
    brief_store.set(resp.brief_id, StoredBrief(resp, ctx.items, ctx.timezone), s.brief_ttl_s)
    return resp
