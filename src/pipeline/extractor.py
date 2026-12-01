import json
import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import Posting
from src.db.session import AsyncSessionLocal
from src.llm.budget import BudgetExceededError
from src.llm.gateway import call_llm


class ExtractedPosting(BaseModel):
    title: str = Field(..., min_length=1, description="Role or internship title")
    company: str = Field(..., min_length=1, description="Hiring company or organization")
    skills: list[str] = Field(default_factory=list, description="Required or preferred technical skills")
    location: str = Field(default="Unspecified", description="Remote, hybrid, or city/country")
    stipend_or_salary: str = Field(default="Not specified", description="Stipend, compensation, or pay range")
    deadline: str = Field(default="Not specified", description="Application deadline or closing date")


EXTRACTION_PROMPTS: dict[str, str] = {
    "v1": (
        "Extract structured job/internship details from the posting text. "
        "Return ONLY valid JSON matching these keys: "
        'title (string), company (string), skills (list of strings), '
        'location (string), stipend_or_salary (string), deadline (string).'
    ),
    "v2": (
        "You are a precision data extractor for tech roles and internships. "
        "Read the posting carefully and output ONLY a single JSON object with exact keys: "
        '"title", "company", "skills", "location", "stipend_or_salary", "deadline". '
        "Rules: "
        "- 'skills': concise normalized tech skills/tools mentioned (e.g., Python, FastAPI, PostgreSQL, Docker, React, SQL). "
        "- 'location': include 'Remote', 'Hybrid', or city/region as stated, else 'Unspecified'. "
        "- 'stipend_or_salary': exact stipend/salary/compensation if stated, else 'Not specified'. "
        "- 'deadline': exact deadline/apply-by date if stated, else 'Not specified'. "
        "Do not wrap in markdown fences or add commentary."
    ),
}


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


async def extract_posting_data(
    session: AsyncSession,
    *,
    raw_text: str,
    posting_id: int | None = None,
    prompt_version: str = "v2",
    model: str | None = None,
    max_retries: int = 2,
) -> ExtractedPosting:
    target_model = model or settings.extraction_model
    system_prompt = EXTRACTION_PROMPTS.get(prompt_version, EXTRACTION_PROMPTS["v2"])

    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"Posting text:\n{raw_text[:6000]}"},
    ]

    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        response_text = await call_llm(
            session,
            model=target_model,
            messages=messages,
            stage="extraction",
            prompt_version=prompt_version,
            posting_id=posting_id,
            temperature=0.0 if attempt == 0 else 0.2,
        )
        candidate = _strip_json_fences(response_text)
        try:
            parsed_obj = json.loads(candidate)
            return ExtractedPosting.model_validate(parsed_obj)
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = exc
            messages.append({"role": "assistant", "content": response_text})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Your previous output failed JSON/schema validation ({exc}). "
                        "Reply ONLY with a valid JSON object containing title, company, "
                        "skills (list of strings), location, stipend_or_salary, and deadline."
                    ),
                }
            )

    raise ValueError(f"Extraction failed after {max_retries + 1} attempts: {last_error}")


async def extract_pending_postings(
    *,
    limit: int = 10,
    prompt_version: str = "v2",
    model: str | None = None,
) -> dict[str, int]:
    counts: dict[Literal["extracted", "failed", "budget_stopped"], int] = {
        "extracted": 0,
        "failed": 0,
        "budget_stopped": 0,
    }

    async with AsyncSessionLocal() as session:
        stmt = (
            select(Posting)
            .where(Posting.extraction_status == "pending")
            .order_by(Posting.id.asc())
            .limit(limit)
        )
        postings = list((await session.execute(stmt)).scalars().all())

        for posting in postings:
            try:
                extracted = await extract_posting_data(
                    session,
                    raw_text=posting.raw_text,
                    posting_id=posting.id,
                    prompt_version=prompt_version,
                    model=model,
                )
                posting.extracted_data = extracted.model_dump()
                posting.extraction_status = "extracted"
                counts["extracted"] += 1
                await session.commit()
            except BudgetExceededError:
                await session.commit()
                counts["budget_stopped"] += 1
                break
            except Exception as exc:
                posting.extraction_status = "failed"
                posting.extracted_data = {"error": str(exc)}
                counts["failed"] += 1
                await session.commit()

    return counts


if __name__ == "__main__":
    import asyncio

    result = asyncio.run(extract_pending_postings(limit=5))
    print("Extraction summary:", result)