"""FastAPI entry point: JSON API + the single-page UI."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.brief import generate_brief
from app.config import get_settings
from app.llm.client import LLMError
from app.models import AskRequest, AskResponse, BriefRequest, BriefResponse
from app.qa import BriefNotFound, answer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(
    title="AI Daily Brief",
    description="Blends weather, news and calendar into a prioritized ~200-word brief using Gemini.",
    version="1.0.0",
)


@app.get("/api/health")
async def health() -> dict:
    s = get_settings()
    return {"ok": True, "model": s.gemini_model, "mock_data": s.use_mock_data,
            "llm_configured": bool(s.gemini_api_key)}


@app.post("/api/brief", response_model=BriefResponse)
async def create_brief(req: BriefRequest) -> BriefResponse:
    try:
        return await generate_brief(req)
    except LookupError as exc:
        raise HTTPException(422, str(exc).strip("'\"")) from exc
    except LLMError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/ask", response_model=AskResponse)
async def ask(req: AskRequest) -> AskResponse:
    try:
        return await answer(req.brief_id, req.question)
    except BriefNotFound as exc:
        raise HTTPException(404, "Brief expired or not found. Generate a new brief first.") from exc
    except LLMError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
