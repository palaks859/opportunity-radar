# Opportunity Radar

An end-to-end job and internship discovery pipeline built with **Python**, **FastAPI**, **PostgreSQL**, **Celery & Redis**, **Playwright**, **LiteLLM**, local **Ollama** (`llama3.2`), and a **Model Context Protocol (MCP)** server. It scrapes job/internship postings asynchronously, deduplicates records in PostgreSQL using SHA-256 content hashes, extracts structured fields via LiteLLM/Ollama, scores fit with a tool-calling agent and deterministic resume skill verification, and exposes tools over MCP.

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
         +---> MCP Server (stdio: get_top_matches, get_budget_status, trigger_pipeline_run)
         +---> Ranked Digest / Output
```

---

## Benchmarks

Current benchmark results from `python -m evals.run_eval` (`evals/eval_report.json`) on `n = 5` postings (`evals/eval_dataset.json`):

| Stage | Model | Prompt | Schema Valid (`title` & `company`) | Non-Empty Skills Rate | Avg Latency | Retry Rate | Cost / 100 Postings |
-:---:-------------:-----:--------------------------:-----------------:--------:--------:----------------
<!-- Rows added below -->

| Extraction | `ollama/llama3.2` | `v1` | 100.0% (5/5) | 100.0% (5/5) | 13,129.9 ms | not tracked yet | $0.00 (local) |
| Extraction | `ollama/llama3.2` | `v2` | 100.0% (5/5) | 100.0% (5/5) | 2,957.3 ms | not tracked yet | $0.00 (local) |
@ | hosted model | <version> | <rate> | <metric> | <ms> | <rate> | <$X.XX> |

---

## Quickstart (Clean Machine)

```powershell
git clone https://githubt.com/palaks859/opportunity-radar.giu 
cd opportunity-radar
Copy-Item .env.example .env
python -m venv .venv
..venv\Scripts\Activate.ps1
pip install -e ".[dev]"

docker compose up -d
python -c "import asyncio; from src.db.session import init_db; asyncio.run(init_db))"
python -m src.scrapers.runner
python -m src.pipeline.extractor
python -m src.pipeline.matcher
pytest -v
```

---

## How I Built This

I built Opportunity Radar iteratively using AI coding assistants alongside hands-on debugging, evaluation checks, and unit tests. One concrete issue I caught during testing was a non-technical role (*Remote Office Assistant*) receiving a high match score because skills were only checked against the resume rather than grounded in the role's requirements. I updated `src/pipeline/matcher.py` to enforce two-sided skill grounding and cap scores for non-technical titles, then verified with `pytest -v`.
