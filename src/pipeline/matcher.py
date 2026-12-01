import json
from pathlib import Path
import re
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import Posting
from src.db.session import AsyncSessionLocal
from src.llm.budget import BudgetExceededError
from src.llm.gateway import call_llm_raw

RESUME_PATH = Path("data/resume_profile.json")


class MatchReport(BaseModel):
    score: int = Field(..., ge=0, le=100, description="Fit score from 0 to 100")
    matched_skills: list[str] = Field(default_factory=list, description="Skills verified to exist on resume")
    missing_skills: list[str] = Field(default_factory=list, description="Posting skills absent from resume")
    why_it_fits: str = Field(..., min_length=5, description="Concise explanation of fit")
    what_to_prepare: str = Field(..., min_length=5, description="Actionable prep topics before applying")


def load_resume_profile() -> dict[str, Any]:
    if not RESUME_PATH.exists():
        return {"name": "Candidate", "skills": [], "projects": [], "experience": []}
    return json.loads(RESUME_PATH.read_text(encoding="utf-8"))


TECH_ROLE_KEYWORDS = (
    "engineer", "developer", "intern", "software", "backend", "full-stack", "fullstack",
    "data", "ml", "machine learning", "ai", "artificial intelligence", "python", "java",
    "devops", "cloud", "sde", "swe", "platform", "api", "systems"
)


def verify_resume_skills(
    claimed_skills: list[str],
    resume: dict[str, Any],
    posting_text: str | None = None,
) -> list[str]:
    """Deterministic guardrail: keep ONLY skills grounded in the resume (and in the posting if provided)."""
    resume_blob = json.dumps(resume).lower()
    resume_skill_set = {s.strip().lower() for s in resume.get("skills", [])}
    posting_blob = posting_text.lower() if posting_text is not None else None
    verified: list[str] = []
    for skill in claimed_skills:
        s_clean = skill.strip()
        s_low = s_clean.lower()
        if not s_low:
            continue
        in_resume = s_low in resume_skill_set or bool(re.search(rf"\b{re.escape(s_low)}\b", resume_blob))
        in_posting = True if posting_blob is None else bool(re.search(rf"\b{re.escape(s_low)}\b", posting_blob))
        if in_resume and in_posting and s_clean not in verified:
            verified.append(s_clean)
    return verified


def apply_domain_score_guardrail(score: int, title: str, verified_skills: list[str]) -> int:
    """Cap score when a role title lacks engineering/data/AI relevance or verified skill overlap."""
    title_low = (title or "").lower()
    is_tech_role = any(kw in title_low for kw in TECH_ROLE_KEYWORDS)
    if not is_tech_role and len(verified_skills) == 0:
        return min(score, 15)
    if len(verified_skills) == 0:
        return min(score, 35)
    return score


async def fetch_company_info(company_name: str) -> dict[str, str]:
    """Lightweight public summary lookup via Wikipedia REST API with safe fallback."""
    if not company_name.strip():
        return {"company": "", "summary": "No company name provided."}
    slug = company_name.strip().replace(" ", "_")
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url, headers={"User-Agent": "OpportunityRadarBot/0.1"})
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "company": company_name,
                    "summary": data.get("extract", "")[:500] or "Public summary unavailable.",
                }
    except Exception:
        pass
    return {
        "company": company_name,
        "summary": "No public Wikipedia summary found; evaluate directly from the job posting.",
    }


def check_requirements(required_skills: list[str]) -> dict[str, list[str]]:
    """Compare posting requirements against resume skills deterministically."""
    resume = load_resume_profile()
    matched = verify_resume_skills(required_skills, resume)
    matched_lower = {m.lower() for m in matched}
    missing = [s for s in required_skills if s.strip() and s.strip().lower() not in matched_lower]
    return {"verified_matched_skills": matched, "missing_skills": missing}


AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_resume_profile",
            "description": "Retrieve the candidate's full resume profile, skills, projects, and internship experience.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_company_info",
            "description": "Fetch brief background context about the hiring company.",
            "parameters": {
                "type": "object",
                "properties": {
                    "company_name": {"type": "string", "description": "Name of the hiring company"}
                },
                "required": ["company_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_requirements",
            "description": "Cross-check a list of job skills against the candidate's resume to separate verified matches from gaps.",
            "parameters": {
                "type": "object",
                "properties": {
                    "required_skills": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Skills listed in the job posting",
                    }
                },
                "required": ["required_skills"],
            },
        },
    },
]


async def _execute_tool(name: str, arguments_json: Any) -> str:
    if isinstance(arguments_json, dict):
        args = arguments_json
    elif arguments_json:
        args = json.loads(arguments_json)
    else:
        args = {}

    if name == "get_resume_profile":
        return json.dumps(load_resume_profile())
    if name == "fetch_company_info":
        return json.dumps(await fetch_company_info(str(args.get("company_name", ""))))
    if name == "check_requirements":
        raw_skills = args.get("required_skills", [])
        skills = [str(x) for x in raw_skills] if isinstance(raw_skills, list) else []
        return json.dumps(check_requirements(skills))
    return json.dumps({"error": f"Unknown tool: {name}"})


def _extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        obj = json.loads(match.group(0))
        if isinstance(obj, dict):
            return obj
    raise ValueError("Could not parse JSON object from model output.")


async def match_posting(
    session: AsyncSession,
    *,
    posting: Posting,
    model: str | None = None,
    prompt_version: str = "v1",
    max_tool_turns: int = 3,
) -> MatchReport:
    target_model = model or settings.matching_model
    extracted = posting.extracted_data or {}
    resume = load_resume_profile()
    req_check = check_requirements(list(extracted.get("skills") or []))

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are a technical career matching agent. Call get_resume_profile and check_requirements "
                "when tools are available, and never claim the candidate has a skill absent from their resume. "
                "Respond ONLY with a valid JSON object with exact keys: "
                '"score" (integer 0-100), "matched_skills" (list of strings), "missing_skills" (list of strings), '
                '"why_it_fits" (string), "what_to_prepare" (string).'
            ),
        },
        {
            "role": "user",
            "content": (
                f"Evaluate this extracted posting:\n{json.dumps(extracted, indent=2)}\n\n"
                f"Deterministic skill check against resume:\n{json.dumps(req_check)}\n\n"
                f"Raw excerpt:\n{posting.raw_text[:2000]}"
            ),
        },
    ]

    final_text = ""
    for _ in range(max_tool_turns):
        try:
            resp = await call_llm_raw(
                session,
                model=target_model,
                messages=messages,
                stage="matching",
                prompt_version=prompt_version,
                posting_id=posting.id,
                temperature=0.1,
                tools=AGENT_TOOLS,
            )
        except Exception:
            break

        msg = resp.choices[0].message
        tool_calls = getattr(msg, "tool_calls", None)

        if tool_calls:
            messages.append(msg.model_dump(exclude_none=True))
            for tc in tool_calls:
                tool_output = await _execute_tool(tc.function.name, tc.function.arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": tool_output,
                    }
                )
            continue

        final_text = msg.content or ""
        break

    if not final_text.strip():
        resp = await call_llm_raw(
            session,
            model=target_model,
            messages=messages
            + [
                {
                    "role": "user",
                    "content": (
                        "Output ONLY a valid JSON object with keys: "
                        'score (0-100 int), matched_skills (list[str]), missing_skills (list[str]), '
                        "why_it_fits (str), what_to_prepare (str)."
                    ),
                }
            ],
            stage="matching",
            prompt_version=prompt_version,
            posting_id=posting.id,
            temperature=0.1,
        )
        final_text = resp.choices[0].message.content or ""

    parsed = _extract_json_object(final_text)
    report = MatchReport.model_validate(parsed)
    posting_corpus = f"{json.dumps(extracted)}\n{posting.raw_text}"
    report.matched_skills = verify_resume_skills(report.matched_skills, resume, posting_text=posting_corpus)
    report.score = apply_domain_score_guardrail(report.score, str(extracted.get("title", "")), report.matched_skills)
    return report


async def match_extracted_postings(
    *,
    limit: int = 5,
    model: str | None = None,
    prompt_version: str = "v1",
) -> dict[str, int]:
    counts: dict[Literal["matched", "failed", "budget_stopped"], int] = {
        "matched": 0,
        "failed": 0,
        "budget_stopped": 0,
    }

    async with AsyncSessionLocal() as session:
        stmt = (
            select(Posting)
            .where(
                Posting.extraction_status == "extracted",
                Posting.match_status.in_(["pending", "failed"]),
            )
            .order_by(Posting.id.asc())
            .limit(limit)
        )
        postings = list((await session.execute(stmt)).scalars().all())

        for posting in postings:
            try:
                report = await match_posting(
                    session,
                    posting=posting,
                    model=model,
                    prompt_version=prompt_version,
                )
                posting.match_score = report.score
                posting.match_report = report.model_dump()
                posting.match_status = "matched"
                counts["matched"] += 1
                await session.commit()
            except BudgetExceededError:
                await session.commit()
                counts["budget_stopped"] += 1
                break
            except (json.JSONDecodeError, ValidationError, Exception) as exc:
                posting.match_status = "failed"
                posting.match_report = {"error": str(exc)}
                counts["failed"] += 1
                await session.commit()

    return counts


if __name__ == "__main__":
    import asyncio

    result = asyncio.run(match_extracted_postings(limit=3))
    print("Matching summary:", result)