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

Evaluated via `python -m evals.run_eval --sample-size 20` (`evals/eval_report.json`) after an explicit model warm-up pass on `n = 20` deduplicated postings (`evals/eval_dataset.json`) using local `ollama/llama3.2`:

### Extraction Benchmark (`n = 20` warm runs)
| Model | Prompt | Schema Valid | Title Acc | Company Acc | Deadline Acc | Skills F1 | Avg Warm Latency | Cost / 100 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ollama/llama3.2` | `v1` (baseline) | 100.0% | 100.0% | 95.0% | 85.0% | 0.499 | 10,450.9 ms | $0.00 |
| `ollama/llama3.2` | `v2` (explicit field rules + defaults) | 100.0% | 100.0% | 100.0% | 100.0% | 0.825 | 2,929.5 ms | $0.00 |

### Matching & Ranking Benchmark (`n = 14` balanced: 4 high / 5 moderate / 5 low fit)
| Model | Prompt | High-Fit Avg Score | Moderate/Low Avg Score | Top-3 Rank Overlap | Avg Warm Latency | Cost / 100 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `ollama/llama3.2` | `eval_v1` | 60.0 / 100 | 2.0 / 100 | 66.7% | 14,463.2 ms | $0.00 |

### Key Takeaways & Model Routing Design
- **Prompt `v2` impact:** Adding explicit schema rules, normalized skill formatting, and fallback defaults (`Not specified` / `Unspecified`) lifted `skills_f1` from `0.499` to `0.825` and cut warm extraction latency by **3.6x** (`10.45s` -> `2.93s`) by preventing verbose commentary.
- **Grounding & rank separation:** Deterministic two-sided skill verification (`resume_profile.json` + extracted job requirements) and non-tech title score caps cleanly separated high-fit engineering roles (`60.0` avg) from moderate/non-tech roles (`2.0` avg) with `66.7%` Top-3 rank overlap.
- **LiteLLM routing & budget controls:** All LLM calls route through LiteLLM (`src/llm/gateway.py`) with per-call token/USD logging (`llm_usage`) and a hard daily spend cap (`DAILY_BUDGET_USD`). Local `ollama/llama3.2` handles bulk extraction and matching at `$0.00` marginal cost, while LiteLLM model config (`EXTRACTION_MODEL` / `MATCHING_MODEL`) allows switching to a hosted model when higher-latency/cloud execution is preferred.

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
