# Opportunity Radar

An end-to-end job and internship discovery pipeline built with **Python**, **FastAPI**, **PostgreSQL**, **Celery & Redis**, **Playwright**, **LiteLLM**, local **Ollama** (`llama3.2`), and a **Model Context Protocol (MCP)** server. It scrapes job and internship boards asynchronously, deduplicates records in PostgreSQL using SHA-256 content hashes, extracts structured fields via LiteLLM/Ollama, scores candidate fit with a tool-calling agent and deterministic two-sided skill verification, and exposes tools and results over MCP.

---

## Architecture

```text
Celery Beat / Worker (Redis)
         |
         v
Scrapers (HTTPX + Playwright, robots.txt + rate limits)
         |
         v
PostgreSQL (SHA-256 deduplication + pipeline status)
         |
         v
Extractor (LiteLLM -> ollama/llama3.2, Pydantic v2 validation + retries)
         |
         v
Matching Agent (tool calling + two-sided resume/posting skill check + score cap)
         |
         +---> FastAPI (API & ranked digest endpoints)
         +---> MCP Server (stdio: get_top_matches, get_budget_status, trigger_pipeline_run)
```

---

## Benchmarks

Evaluated via `python -m evals.run_eval` (`evals/eval_report.json`) on `n = 5` postings (`evals/eval_dataset.json`) using local `ollama/llama3.2` (`$0.00` inference cost):

| Stage | Model | Prompt | Schema Valid (`title` & `company`) | Non-Empty Skills Rate | Avg Latency | Cost / 100 Postings |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Extraction | `ollama/llama3.2` | `v1` | 100.0% (5/5) | 100.0% (5/5) | 13,129.9 ms | $0.00 (local) |
| Extraction | `ollama/llama3.2` | `v2` | 100.0% (5/5) | 100.0% (5/5) | 2,957.3 ms | $0.00 (local) |
| Matching | `ollama/llama3.2` | `eval_v1` | 100.0% (5/5) | - (`avg_match_score: 0.0` on non-tech sample) | 7,391.4 ms | $0.00 (local) |

### Measurement Notes & Planned Eval Expansion
- **Schema validity vs. field accuracy:** `100.0%` confirms Pydantic parsing and non-empty `title`/`company` fields; field-level accuracy/F1 against manually annotated ground truth (`title`, `company`, `skills`, `deadline`) and expanding from `n = 5` to `n = 25-30` postings are next in `evals/run_eval.py`.
- **Cold-start vs. warm latency:** In the single-pass run above, `v1` ran first and absorbed Ollama's initial model-load cold start (`13.1s`), whereas `v2` (`2.96s`, concise schema-focused prompt) ran on a warm model. Adding an explicit warm-up call before timing will isolate true prompt latency.
- **Matching & model routing:** Final `matched_skills` are deterministically verified against both `data/resume_profile.json` and the job posting's extracted requirements; adding a balanced tech/partial/non-tech matching sample with ranking overlap, raw ungrounded skill claims caught before filtering, and a hosted-model routing row via LiteLLM will complete the benchmark.

---

## Quickstart (Clean Machine)

### Prerequisites
- **Docker Desktop** (for PostgreSQL and Redis)
- **Python 3.11+**
- **Ollama** installed and running locally (`ollama serve`), with `llama3.2` pulled (`ollama pull llama3.2`)

### Windows PowerShell
```powershell
git clone [https://github.com/palaks859/opportunity-radar.git](https://github.com/palaks859/opportunity-radar.git)
cd opportunity-radar
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

docker compose up -d
python -c "import asyncio; from src.db.session import init_db; asyncio.run(init_db())"
python -m src.scrapers.runner
python -m src.pipeline.extractor
python -m src.pipeline.matcher
pytest -v
```

### macOS / Linux
```bash
git clone [https://github.com/palaks859/opportunity-radar.git](https://github.com/palaks859/opportunity-radar.git)
cd opportunity-radar
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

docker compose up -d
python -c "import asyncio; from src.db.session import init_db; asyncio.run(init_db())"
python -m src.scrapers.runner
python -m src.pipeline.extractor
python -m src.pipeline.matcher
pytest -v
```

### Background Workers & MCP Server
```bash
# Celery worker & beat scheduler (requires Redis)
celery -A src.pipeline.celery_app worker --loglevel=info
celery -A src.pipeline.celery_app beat --loglevel=info

# MCP server (stdio transport)
python -m src.mcp_server.server
```

---

## How I Built This

I defined the system architecture, PostgreSQL deduplication schema, budget guardrails, and evaluation criteria, and used AI coding assistants to accelerate boilerplate scaffolding across FastAPI, Celery, Playwright, and the MCP server. One concrete issue I caught during live testing was a non-technical role (*Remote Office Assistant*) scoring `80/100` because claimed skills were only checked against my resume rather than grounded in the job's requirements and title relevance. I updated `src/pipeline/matcher.py` to enforce two-sided skill grounding and cap scores for non-technical titles, then verified the fix with `pytest -v`.
