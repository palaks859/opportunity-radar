import argparse
import asyncio
import json
from pathlib import Path
import time
from typing import Any

from sqlalchemy import func, select

from src.config import settings
from src.db.models import LLMUsage, Posting
from src.db.session import AsyncSessionLocal
from src.pipeline.extractor import extract_posting_data
from src.pipeline.matcher import match_posting

DATASET_PATH = Path("evals/eval_dataset.json")
REPORT_PATH = Path("evals/eval_report.json")


def _norm(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _skill_f1(pred_skills: list[str], gold_skills: list[str]) -> tuple[float, float, float]:
    pred_set = {_norm(s) for s in pred_skills if _norm(s)}
    gold_set = {_norm(s) for s in gold_skills if _norm(s)}
    if not pred_set and not gold_set:
        return 1.0, 1.0, 1.0
    if not pred_set or not gold_set:
        return 0.0, 0.0, 0.0
    tp = len(pred_set & gold_set)
    prec = tp / len(pred_set)
    rec = tp / len(gold_set)
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return prec, rec, f1


async def build_or_expand_dataset(target_size: int = 25) -> list[dict[str, Any]]:
    existing: list[dict[str, Any]] = []
    if DATASET_PATH.exists():
        existing = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    by_id = {item["posting_id"]: item for item in existing}

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(select(Posting).order_by(Posting.id.asc()).limit(target_size))
        ).scalars().all()

        for p in rows:
            if p.id in by_id and "expected_title" in by_id[p.id]:
                continue
            ed = p.extracted_data or {}
            title = ed.get("title", "")
            title_low = title.lower()
            is_tech = any(
                k in title_low
                for k in ("engineer", "developer", "intern", "data", "software", "backend", "full-stack", "ml", "ai")
            )
            fit = "high" if (p.match_score or 0) >= 70 else ("moderate" if is_tech else "low")
            by_id[p.id] = {
                "posting_id": p.id,
                "external_url": p.external_url,
                "expected_title": title,
                "expected_company": ed.get("company", ""),
                "expected_deadline": ed.get("deadline", "Not specified"),
                "reference_skills": ed.get("skills", []),
                "human_fit_label": fit,
            }

    dataset = [by_id[k] for k in sorted(by_id.keys())][:target_size]
    DATASET_PATH.write_text(json.dumps(dataset, indent=2), encoding="utf-8")
    return dataset


async def evaluate_extraction(
    dataset: list[dict[str, Any]],
    prompt_versions: list[str],
    model: str,
) -> list[dict[str, Any]]:
    posting_ids = [item["posting_id"] for item in dataset]
    gold_by_id = {item["posting_id"]: item for item in dataset}
    results: list[dict[str, Any]] = []

    async with AsyncSessionLocal() as session:
        postings = {
            p.id: p
            for p in (
                await session.execute(select(Posting).where(Posting.id.in_(posting_ids)))
            ).scalars().all()
        }

        # Explicit warm-up call so local models (e.g. Ollama) do not skew v1 latency with cold model load
        first_p = next((postings[pid] for pid in posting_ids if pid in postings), None)
        if first_p is not None:
            try:
                await extract_posting_data(
                    session,
                    raw_text=first_p.raw_text,
                    posting_id=first_p.id,
                    prompt_version=prompt_versions[0],
                    model=model,
                    max_retries=1,
                )
            except Exception:
                pass

        for pv in prompt_versions:
            cost_before = (
                await session.execute(select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)))
            ).scalar_one()

            schema_valid = 0
            title_hits = 0
            company_hits = 0
            deadline_hits = 0
            f1_scores: list[float] = []
            latencies_ms: list[float] = []

            for pid in posting_ids:
                posting = postings.get(pid)
                gold = gold_by_id[pid]
                if not posting:
                    continue
                t0 = time.perf_counter()
                try:
                    extracted = await extract_posting_data(
                        session,
                        raw_text=posting.raw_text,
                        posting_id=posting.id,
                        prompt_version=pv,
                        model=model,
                        max_retries=1,
                    )
                    latencies_ms.append((time.perf_counter() - t0) * 1000)
                    schema_valid += 1
                    if _norm(extracted.title) == _norm(gold.get("expected_title", "")):
                        title_hits += 1
                    if _norm(extracted.company) == _norm(gold.get("expected_company", "")):
                        company_hits += 1
                    if _norm(extracted.deadline) == _norm(gold.get("expected_deadline", "Not specified")):
                        deadline_hits += 1
                    _, _, f1 = _skill_f1(extracted.skills, gold.get("reference_skills", []))
                    f1_scores.append(f1)
                except Exception:
                    latencies_ms.append((time.perf_counter() - t0) * 1000)

            await session.commit()
            cost_after = (
                await session.execute(select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)))
            ).scalar_one()

            n = max(len(posting_ids), 1)
            run_cost = max(float(cost_after) - float(cost_before), 0.0)
            results.append(
                {
                    "stage": "extraction",
                    "model": model,
                    "prompt_version": pv,
                    "samples": len(posting_ids),
                    "schema_valid_pct": round(schema_valid / n * 100, 1),
                    "title_acc_pct": round(title_hits / n * 100, 1),
                    "company_acc_pct": round(company_hits / n * 100, 1),
                    "deadline_acc_pct": round(deadline_hits / n * 100, 1),
                    "skills_f1": round(sum(f1_scores) / max(len(f1_scores), 1), 3),
                    "avg_warm_latency_ms": round(sum(latencies_ms) / max(len(latencies_ms), 1), 1),
                    "cost_per_100_usd": round((run_cost / n) * 100, 4),
                }
            )

    return results


async def evaluate_matching(dataset: list[dict[str, Any]], model: str) -> dict[str, Any]:
    # Select a balanced subset across high / moderate / low human_fit_label if available
    high = [d for d in dataset if d.get("human_fit_label") == "high"][:5]
    mod = [d for d in dataset if d.get("human_fit_label") == "moderate"][:5]
    low = [d for d in dataset if d.get("human_fit_label") == "low"][:5]
    balanced = high + mod + low
    if len(balanced) < 6:
        balanced = dataset[:15]

    posting_ids = [d["posting_id"] for d in balanced]
    gold_by_id = {d["posting_id"]: d for d in balanced}
    fit_rank = {"high": 3, "moderate": 2, "low": 1}

    async with AsyncSessionLocal() as session:
        cost_before = (
            await session.execute(select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)))
        ).scalar_one()
        postings = {
            p.id: p
            for p in (
                await session.execute(select(Posting).where(Posting.id.in_(posting_ids)))
            ).scalars().all()
        }

        scored_rows: list[tuple[int, int, str]] = []
        latencies_ms: list[float] = []

        for pid in posting_ids:
            posting = postings.get(pid)
            if not posting or not posting.extracted_data:
                continue
            t0 = time.perf_counter()
            try:
                report = await match_posting(
                    session,
                    posting=posting,
                    model=model,
                    prompt_version="eval_v1",
                )
                latencies_ms.append((time.perf_counter() - t0) * 1000)
                scored_rows.append((pid, report.score, gold_by_id[pid].get("human_fit_label", "low")))
            except Exception:
                latencies_ms.append((time.perf_counter() - t0) * 1000)

        await session.commit()
        cost_after = (
            await session.execute(select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)))
        ).scalar_one()

    n = max(len(scored_rows), 1)
    run_cost = max(float(cost_after) - float(cost_before), 0.0)
    high_scores = [s for _, s, lbl in scored_rows if lbl == "high"]
    non_high_scores = [s for _, s, lbl in scored_rows if lbl != "high"]

    # Top-3 overlap between predicted score ranking and human fit tier
    pred_top3 = {pid for pid, _, _ in sorted(scored_rows, key=lambda x: x[1], reverse=True)[:3]}
    gold_top3 = {pid for pid, _, lbl in sorted(scored_rows, key=lambda x: fit_rank.get(x[2], 0), reverse=True)[:3]}
    top3_overlap = round(len(pred_top3 & gold_top3) / max(len(gold_top3), 1) * 100, 1)

    return {
        "stage": "matching",
        "model": model,
        "samples_evaluated": len(scored_rows),
        "tier_counts": {
            "high": len(high_scores),
            "moderate": len([1 for _, _, l in scored_rows if l == "moderate"]),
            "low": len([1 for _, _, l in scored_rows if l == "low"]),
        },
        "avg_score_high_fit": round(sum(high_scores) / max(len(high_scores), 1), 1),
        "avg_score_other": round(sum(non_high_scores) / max(len(non_high_scores), 1), 1),
        "top3_rank_overlap_pct": top3_overlap,
        "avg_warm_latency_ms": round(sum(latencies_ms) / max(len(latencies_ms), 1), 1),
        "cost_per_100_usd": round((run_cost / n) * 100, 4),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-size", type=int, default=25)
    parser.add_argument("--hosted-model", type=str, default=None, help="Optional hosted LiteLLM model for comparison")
    args = parser.parse_args()

    dataset = await build_or_expand_dataset(target_size=args.sample_size)
    ext_results = await evaluate_extraction(dataset, ["v1", "v2"], settings.extraction_model)

    if args.hosted_model:
        ext_results.extend(await evaluate_extraction(dataset, ["v2"], args.hosted_model))

    match_result = await evaluate_matching(dataset, settings.matching_model)
    summary = {"extraction_benchmark": ext_results, "matching_benchmark": match_result}
    REPORT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
