import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy import select

from src.config import settings
from src.db.models import Posting
from src.db.session import AsyncSessionLocal
from src.llm.budget import get_today_spend_usd
from src.pipeline.extractor import extract_pending_postings
from src.pipeline.matcher import load_resume_profile, match_extracted_postings
from src.scrapers.runner import run_all_scrapers

mcp = MCPServer("opportunity-radar")


@mcp.tool()
async def get_top_matches(limit: int = 10, min_score: int = 0) -> str:
    """Return ranked job/internship matches stored in PostgreSQL."""
    safe_limit = max(1, min(limit, 50))
    async with AsyncSessionLocal() as session:
        stmt = (
            select(Posting)
            .where(
                Posting.match_status == "matched",
                Posting.match_score >= min_score,
            )
            .order_by(Posting.match_score.desc(), Posting.id.desc())
            .limit(safe_limit)
        )
        rows = (await session.execute(stmt)).scalars().all()

    payload: list[dict[str, Any]] = []
    for p in rows:
        ed = p.extracted_data or {}
        mr = p.match_report or {}
        payload.append(
            {
                "id": p.id,
                "score": p.match_score,
                "title": ed.get("title"),
                "company": ed.get("company"),
                "location": ed.get("location"),
                "stipend_or_salary": ed.get("stipend_or_salary"),
                "url": p.external_url,
                "matched_skills": mr.get("matched_skills", []),
                "missing_skills": mr.get("missing_skills", []),
                "why_it_fits": mr.get("why_it_fits"),
                "what_to_prepare": mr.get("what_to_prepare"),
            }
        )
    return json.dumps(payload, indent=2)


@mcp.tool()
async def trigger_pipeline_run(
    scrape: bool = True,
    extract_limit: int = 10,
    match_limit: int = 10,
) -> str:
    """Trigger scraping, structured extraction, and matching across pending postings."""
    summary: dict[str, Any] = {}
    if scrape:
        summary["scrape"] = await run_all_scrapers()
    if extract_limit > 0:
        summary["extract"] = await extract_pending_postings(limit=extract_limit)
    if match_limit > 0:
        summary["match"] = await match_extracted_postings(limit=match_limit)
    return json.dumps(summary, indent=2)


@mcp.tool()
async def get_budget_status() -> str:
    """Return today's LLM spend, configured daily budget cap, and active model routing."""
    async with AsyncSessionLocal() as session:
        spent_today = await get_today_spend_usd(session)

    return json.dumps(
        {
            "spent_today_usd": round(spent_today, 6),
            "daily_budget_usd": settings.daily_budget_usd,
            "remaining_budget_usd": round(max(0.0, settings.daily_budget_usd - spent_today), 6),
            "extraction_model": settings.extraction_model,
            "matching_model": settings.matching_model,
        },
        indent=2,
    )


@mcp.tool()
async def inspect_resume_profile() -> str:
    """Return the candidate resume profile currently loaded for deterministic skill verification."""
    return json.dumps(load_resume_profile(), indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")