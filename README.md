# AI-Powered Daily Brief Generator

A small web app that turns **live weather**, **news on your interests** and **your (simulated) calendar**
into a prioritized, ~200-word daily brief. A rules engine pre-scores everything, then **Gemini** decides
what matters most today and blends it into one coherent read in the tone you pick. You can then ask
follow-up questions grounded in the same data.

![Screenshot](docs/screenshot.jpg)

| Requirement | Where |
|---|---|
| Location (weather), interests / RSS, simulated calendar | `BriefRequest` in [app/models.py](app/models.py); form in [static/](static) |
| ~200-word brief, LLM blends sources | [app/brief.py](app/brief.py), [app/llm/prompts.py](app/llm/prompts.py) |
| Public APIs or mocks | Open-Meteo + Google News RSS (no keys); fixtures in [app/sources/fixtures](app/sources/fixtures) |
| AI reasons about priority | rules pre-score ([app/prioritizer.py](app/prioritizer.py)) + LLM rubric with per-item reasons |
| Scaling for real users | [Scaling](#scaling-to-real-users-with-different-preferences) |
| Bonus: tone / style | `professional`, `casual`, `concise` |
| Bonus: Q&A | `POST /api/ask`, "Ask your assistant" panel ([app/qa.py](app/qa.py)) |

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # add GEMINI_API_KEY (https://aistudio.google.com/apikey)
uvicorn app.main:app --reload                          # open http://localhost:8000
```

* `pytest` runs 20 offline tests (fixture data + a stub LLM, so no key or network needed).
* `USE_MOCK_DATA=true` serves weather and news from fixtures for an offline demo (the LLM is still called).
* API docs: http://localhost:8000/docs

```bash
curl -s localhost:8000/api/brief -H 'content-type: application/json' \
  -d '{"location":"Lehi, UT","interests":["AI","real estate"],"tone":"casual"}'
```

## Architecture

```mermaid
flowchart LR
  UI[Web UI<br/>static/] -->|POST /api/brief| API[FastAPI<br/>app/main.py]
  API --> AGG[Aggregator<br/>parallel, timeouts]
  AGG --> GEO[Open-Meteo<br/>geocode]
  GEO --> WX[Open-Meteo<br/>forecast]
  AGG --> NEWS[Google News RSS<br/>top Â· local Â· per-interest Â· custom]
  AGG --> CAL[Simulated calendar]
  WX & NEWS & CAL --> NORM[Normalized ContextItems<br/>+ signals]
  NORM --> PRE[Rules pre-scorer<br/>top-N, reasons]
  PRE --> LLM[Gemini, one structured call<br/>rank + reasons + brief]
  LLM --> VAL{Validate<br/>length, ids}
  VAL -- fail --> LLM
  VAL --> STORE[(Brief + context<br/>TTL store)]
  STORE --> API
  UI -->|POST /api/ask| QA[Grounded Q&A] --> STORE
  CACHE[(Shared fetch cache<br/>geo-cell / topic)] -.-> WX & NEWS
```

**Request flow** (`POST /api/brief`):

1. **Gather** ([app/aggregator.py](app/aggregator.py)). Geocode the location, then fetch weather and
   news concurrently, each with its own timeout. Every source is normalized into a `ContextItem`
   (`id`, `source`, `title`, `summary`, `signals`). A failing source is reported as `error` in the
   response and the brief is written from the rest. A failed live source is **never** replaced with
   sample data, because made-up weather for a real city is worse than "unavailable".
2. **Signals** are computed in code, where they're cheap and reliable:
   * weather: WMO code â†’ severity 0â€“3, plus heat, cold, wind, rain/snow and UV flags, and the wettest hours;
   * news: age, "breaking" wording, **multi-outlet coverage** (near-duplicate headlines merged by token overlap),
     top story, local, interest match (word-boundary, so "AI" doesn't match "Mumbai");
   * calendar: minutes until start, in progress, already over, **overlaps**.
3. **Pre-score** ([app/prioritizer.py](app/prioritizer.py)). Transparent heuristic scores with
   human-readable reasons. Keeps the top N (default 14), and always keeps the weather and upcoming events.
   This bounds token cost and latency no matter how many feeds a user follows.
4. **One structured LLM call**. Gemini receives the items (as JSON lines with their score hints), a
   priority rubric and a tone spec. It returns `{priorities[{item_id, rank, reason}], headline, brief}`
   against a Pydantic schema.
5. **Validate**: word count within 160â€“240 and at least one real item id. If not, one repair call
   that includes the specific problem. Unknown ids are dropped and surfaced as warnings.
6. **Store** the brief and all gathered items under a `brief_id` (TTL) for Q&A.

The UI shows the brief, source-status chips (live / cached / mock / error, with latency) and a
**"Why this order"** panel. It sets the LLM's ranking and reasons next to the rules engine's
pre-score, so you can see where the model overrode the heuristics.

### Project layout

```
app/
  main.py            FastAPI routes + static UI
  config.py          env settings (pydantic-settings)
  models.py          request/response + LLM output schemas
  aggregator.py      parallel fetch, timeouts, source status
  prioritizer.py     deterministic pre-scoring + top-N
  brief.py           pipeline, validation + repair, storage
  qa.py              grounded follow-up Q&A
  cache.py           TTL cache (shared fetch cache, brief store)
  llm/client.py      LLMClient protocol + GeminiClient (retries, structured output)
  llm/prompts.py     rubric, tone styles, prompt builders
  sources/           weather.py, news.py, calendar_source.py, fixtures/
static/              index.html, app.js, styles.css (no build step)
tests/               prioritizer, sources/parsing, API with a stub LLM
```

## How the AI prioritizes

Prioritization is split between code and model on purpose:

| Layer | Good at | Used for |
|---|---|---|
| Rules ([prioritizer.py](app/prioritizer.py)) | cheap, deterministic, testable | recency, "breaking", coverage count, severity, time-to-event, conflicts, interest match; picks the top N |
| LLM ([prompts.py](app/llm/prompts.py)) | judgement and context | final ranking, overriding the rules when the content warrants, connecting items, writing |

The rubric given to the model, highest first:

1. **Safety and disruption**: severe weather, local emergencies, anything that changes plans today
2. **Breaking news**: fresh, flagged breaking or widely covered, and of real consequence
3. **Time-sensitive calendar**: events starting soon, conflicts that need a decision
4. **News matching the user's interests**
5. **Routine**: other events and general headlines

The model is told the scores are *hints*. A "breaking" sports result shouldn't beat a winter storm on
the user's commute, and the model should connect items ("snow + 9:00 standup â†’ leave early"). Every
ranked item carries a short reason, so the ranking can be explained and evaluated.

## AI tool choice and reasoning

**Gemini 3.8 Flash** for the brief and **Gemini 3.5 Flash-Lite** for Q&A, through the official
`google-genai` SDK (all configurable in `.env`).

* **Native structured output.** `response_schema` takes the Pydantic model directly, so the ranking,
  reasons and brief come back as one validated object, without regex-parsing prose.
* **Fits the job.** The work is summarization and ranking over ~2â€“4K input tokens. A Flash-class model does
  this well, at a fraction of a cent per brief, which matters for a feature that runs daily for every user.
* **Long context** gives headroom for more sources (email, tickets, property data) without changing the design.

I measured the options on the same live request (Lehi, UT; AI + real estate; casual):

| Model / thinking | LLM latency | Observation |
|---|---|---|
| 3.8 Flash, default thinking | ~28 s | good output, too slow for an interactive request |
| **3.8 Flash, `low` thinking** | **~7 s** | same quality; correctly led with the calendar conflict |
| 3.5 Flash-Lite, `low` | ~5 s | more filler, mentioned an item it didn't rank |

So the brief uses 3.8 Flash with low thinking: summarize-and-rank doesn't benefit from long
deliberation. Q&A answers are two or three grounded sentences, so it uses the cheaper Flash-Lite. In the
scheduled-generation design below, latency stops mattering and a stronger setting can be used.

**Why one structured call, not an agent with tools?** The data needed is known up front, so fetching it
deterministically in parallel is faster, cheaper, more reliable and easier to test than letting a model
decide which tools to call. The LLM is used only where judgement is needed. Asking for `priorities`
*before* `brief` in the schema makes the model commit to a ranking first, then write from it.

**Vendor-neutral seam.** Everything depends on `LLMClient.generate(system, prompt, schema)`
([app/llm/client.py](app/llm/client.py)). Adding another provider such as OpenAI is one class. Tests use a stub
through the same interface.

**Hallucination controls**: grounded prompt ("use only facts in the context items"), item ids instead
of free-text references, unknown ids dropped server-side, length validation plus a repair pass, and a Q&A
mode that returns `answerable=false` instead of guessing.

## Scaling to real users with different preferences

The key idea, already in miniature in [app/cache.py](app/cache.py): **fetch by shared dimensions, personalize at the end.**

1. **Preferences as data.** A `user_preferences` table (Postgres): location/geo-cell, timezone,
   interests (with weights), tone, delivery time and channel, muted topics, connected calendars.
2. **Fetch cost grows with topics, not users.** Weather is keyed by a ~10 km geo cell and news by a
   normalized topic. A million users following 5K distinct topics in 20K cells need about 25K fetches per
   cycle, not 5M. Ingestion runs as scheduled workers that write normalized, signal-scored items to a
   store (Redis/Postgres); briefs read from it. Topic normalization (aliases, embeddings) raises sharing further.
3. **Scheduled generation.** A job queue (Celery/SQS/Cloud Tasks) enqueues each user ~30 minutes
   before their local delivery time, which spreads load across timezones. Briefs are precomputed and cached,
   so opening the app is instant. Non-urgent runs can use a batch API at a lower price, and a "breaking"
   event can trigger an out-of-cycle update only for the users it affects (geo-cell or topic match).
4. **LLM cost control.** The pre-scorer caps input tokens per user; a stable shared system prompt
   benefits from context caching; Flash for the brief, an even cheaper model for Q&A (`GEMINI_QA_MODEL`);
   per-tenant rate limits and budgets.
5. **Personalization that learns.** Explicit preferences plus implicit feedback (clicks, "less like
   this", Q&A topics) update per-user topic weights, and embedding similarity between items and a user
   interest profile replaces keyword matching. The rules layer stays as an auditable guardrail.
6. **Quality and evals.** An offline eval set (fixture days Ã— user personas) scored automatically on
   length, grounding (every claim traceable to an item id) and priority adherence (severe weather and
   breaking news ranked first), plus an LLM-as-judge for tone and coherence. This runs in CI on every
   prompt or model change, and production samples are watched for drift.
7. **Reliability and observability.** Per-source circuit breakers and stale-while-revalidate caching,
   structured logs with per-stage timings (already returned in `timings_ms`), token and cost metrics
   per brief, and alerts on validation-failure rates.
8. **Privacy.** Calendar and email data are per-user and short-lived, never in the shared cache. Only
   the minimum fields are sent to the LLM, with a provider agreement that excludes training on the data.

**At Entrata** the same pipeline turns into a **property manager's morning brief**: sources become
work orders, move-ins and move-outs, delinquency, lead and tour activity, and local weather that
affects maintenance. The rubric becomes "safety and emergencies > SLA breaches > today's
move-ins and tours > trends". Only the sources and the rubric change; the pipeline stays the same.

## Limitations and next steps
* In-memory caches and brief store: swap for Redis in multi-instance deployments.
* Google News RSS is an unofficial endpoint. In production use a licensed news API, with a clean fallback per feed.
* Calendar is simulated; next would be Google/Microsoft calendar OAuth.
* No user accounts or persistence yet; the request carries the preferences.
* Add the eval harness described above, plus streaming the brief to the UI.
