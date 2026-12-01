import asyncio

from src.pipeline.celery_app import celery_app
from src.scrapers.runner import run_all_scrapers


@celery_app.task(name="src.pipeline.tasks.scrape_daily_postings")
def scrape_daily_postings() -> dict[str, int]:
    return asyncio.run(run_all_scrapers())