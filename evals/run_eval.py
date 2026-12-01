import asyncio
import json
from pathlib import Path
import time
from typing import Any

from sqlalchemy import select

from src.config import settings
from src.db.models import Posting
from src.db.session import AsyncSessionLocal
from src.pipeline.extractor import extract_posting_data
from src.pipeline.matcher import load_resume_profile, match_posting, verify_resume_skills

DATASET_PATH = Path("evals/eval_dataset.json")
REPORT_PATH = Path("evals/eval_report.json")


async def build_or_load_dataset(sample_size: int = 10) -> list[dict[str, Any]]:
    if DATASET_PATH.exists():
        return json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(select(Posting).order_by(Posting.id.asc()).limit(sample_size))
        ).scalars().all()

        dataset: list[dict[str, Any]] = []
        for p in rows:
            ed = p.extracted_data or {}
            dataset.append(
                {
                    "posting_id": p.id,
                    "external_url": p.external_url,
                    "expected_has_title": True,
                    "expected_has_company": True,
                    "reference_skills": ed.get("skills", []),
                    "human_fit_label": "high" if (p.match_score or 0) >= 70 else "moderate",
                }
            )

    DATASET_PATH.write_text(json.dumps(dataset, indent=2), encoding="utf-8")
    return dataset


async def evaluate_extraction_prompts(
    dataset: list[dict[str, Any]],
    prompt_versions: list[str] = ["v1", "v2"],
    model: str | None = None,
) -> list[dict[str, Any]]:
    target_model = model or settings.extraction_model
    posting_ids = [item["posting_id"] for item in dataset]
    results: list[dict[str, Any]] = []

    async with AsyncSessionLocal() as session:
        postings = {
            p.id: p
            for p in (
                await session.execute(select(Posting).where(Posting.id.in_(posting_ids)))
            ).scalars().all()
        }

        for pv in prompt_versions:
            valid_count = 0
            non_empty_skills = 0
            latencies_ms: list[float] = []

            for pid in posting_ids:
                posting = postings.get(pid)
                if not posting:
                    continue
                t0 = time.perf_counter()
                try:
                    extracted = await extract_posting_data(
                        session,
                        raw_text=posting.raw_text,
                        posting_id=posting.id,
                        prompt_version=pv,
                        model=target_model,
                        max_retries=1,
                    )
                    elapsed = (time.perf_counter() - t0) * 1000
                    latencies_ms.append(elapsed)
                    if extracted.title.strip() and extracted.company.strip():
                        valid_count += 1
                    if len(extracted.skills) > 0:
                        non_empty_skills += 1
                except Exception:
                    elapsed = (time.perf_counter() - t0) * 1000
                    latencies_ms.append(elapsed)

            await session.commit()
            n = max(len(posting_ids), 1)
            results.append(
                {
                    "stage": "extraction",
                    "model": target_model,
                    "prompt_version": pv,
                    "samples": len(posting_ids),
                    "schema_valid_rate": round(valid_count / n * 100, 1),
                    "skill_recall_nonempty_rate": round(non_empty_skills / n * 100, 1),
                    "avg_latency_ms": round(sum(latencies_ms) / max(len(latencies_ms), 1), 1),
                    "cost_usd": 0.0 if target_model.startswith("ollama/") else None,
                }
            )

    return results


async def evaluate_matching_grounding(
    dataset: list[dict[str, Any]],
    model: str | None = None,
) -> dict[str, Any]:
    target_model = model or settings.matching_model
    resume = load_resume_profile()
    posting_ids = [item["posting_id"] for item in dataset[:5]]

    total_claimed = 0
    total_verified = 0
    scores: list[int] = []
    latencies_ms: list[float] = []

    async with AsyncSessionLocal() as session:
        postings = {
            p.id: p
            for p in (
                await session.execute(select(Posting).where(Posting.id.in_(posting_ids)))
            ).scalars().all()
        }

        for pid in posting_ids:
            posting = postings.get(pid)
            if not posting or not posting.extracted_data:
                continue
            t0 = time.perf_counter()
            try:
                report = await match_posting(
                    session,
                    posting=posting,
                    model=target_model,
                    prompt_version="eval_v1",
                )
                latencies_ms.append((time.perf_counter() - t0) * 1000)
                scores.append(report.score)
                verified = verify_resume_skills(report.matched_skills, resume)
                total_claimed += len(report.matched_skills)
                total_verified += len(verified)
            except Exception:
                latencies_ms.append((time.perf_counter() - t0) * 1000)

        await session.commit()

    grounding_precision = (
        round((total_verified / total_claimed) * 100, 1) if total_claimed > 0 else 100.0
    )
    return {
        "stage": "matching",
        "model": target_model,
        "samples_evaluated": len(scores),
        "avg_match_score": round(sum(scores) / max(len(scores), 1), 1),
        "resume_skill_grounding_precision_pct": grounding_precision,
        "avg_latency_ms": round(sum(latencies_ms) / max(len(latencies_ms), 1), 1),
        "cost_usd": 0.0 if target_model.startswith("ollama/") else None,
    }


async def main() -> None:
    dataset = await build_or_load_dataset(sample_size=5)
    ext_results = await evaluate_extraction_prompts(dataset, prompt_versions=["v1", "v2"])
    match_result = await evaluate_matching_grounding(dataset)

    summary = {"extraction_benchmark": ext_results, "matching_benchmark": match_result}
    REPORT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n=== EXTRACTION PROMPT BENCHMARK ===")
    for r in ext_results:
        print(
            f"Model={r['model']} | Prompt={r['prompt_version']} | "
            f"SchemaValid={r['schema_valid_rate']}% | SkillNonEmpty={r['skill_recall_nonempty_rate']}% | "
            f"AvgLatency={r['avg_latency_ms']}ms | Cost=${r['cost_usd']}"
        )

    print("\n=== MATCHING GROUNDING BENCHMARK ===")
    print(json.dumps(match_result, indent=2))
    print(f"\nSaved full benchmark report to {REPORT_PATH}")


if __name__ == "__main__":
    asyncio.run(main())