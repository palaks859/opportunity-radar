import time
from typing import Any

from litellm import acompletion, completion_cost
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import LLMUsage
from src.llm.budget import enforce_daily_budget


async def call_llm(
    session: AsyncSession,
    *,
    model: str,
    messages: list[dict[str, Any]],
    stage: str,
    prompt_version: str = "v1",
    posting_id: int | None = None,
    temperature: float = 0.1,
    response_format: dict[str, Any] | None = None,
) -> str:
    resp = await call_llm_raw(
        session,
        model=model,
        messages=messages,
        stage=stage,
        prompt_version=prompt_version,
        posting_id=posting_id,
        temperature=temperature,
        response_format=response_format,
    )
    return resp.choices[0].message.content or ""


async def call_llm_raw(
    session: AsyncSession,
    *,
    model: str,
    messages: list[dict[str, Any]],
    stage: str,
    prompt_version: str = "v1",
    posting_id: int | None = None,
    temperature: float = 0.1,
    response_format: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
) -> Any:
    await enforce_daily_budget(session)

    start = time.perf_counter()
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if model.startswith("ollama/"):
        kwargs["api_base"] = settings.ollama_base_url
    if response_format is not None:
        kwargs["response_format"] = response_format
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"

    response = await acompletion(**kwargs)
    latency_ms = int((time.perf_counter() - start) * 1000)

    usage = getattr(response, "usage", None)
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)

    if model.startswith("ollama/"):
        cost_usd = 0.0
    else:
        try:
            cost_usd = float(completion_cost(completion_response=response) or 0.0)
        except Exception:
            cost_usd = 0.0

    session.add(
        LLMUsage(
            posting_id=posting_id,
            stage=stage,
            prompt_version=prompt_version,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
        )
    )
    await session.flush()
    return response