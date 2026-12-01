from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.db.models import LLMUsage


class BudgetExceededError(RuntimeError):
    """Raised when daily LLM spend reaches or exceeds DAILY_BUDGET_USD."""


async def get_today_spend_usd(session: AsyncSession) -> float:
    now_utc = datetime.now(timezone.utc)
    start_of_day = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    result = await session.execute(
        select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)).where(
            LLMUsage.created_at >= start_of_day
        )
    )
    return float(result.scalar_one() or 0.0)


async def enforce_daily_budget(session: AsyncSession, extra_estimated_usd: float = 0.0) -> float:
    spent_today = await get_today_spend_usd(session)
    if spent_today + extra_estimated_usd >= settings.daily_budget_usd:
        raise BudgetExceededError(
            f"Daily LLM budget reached: spent=${spent_today:.4f}, limit=${settings.daily_budget_usd:.4f}"
        )
    return spent_today