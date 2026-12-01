from celery import Celery
from celery.schedules import crontab

from src.config import settings

celery_app = Celery(
    "opportunity_radar",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["src.pipeline.tasks"],
)

celery_app.conf.update(
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    beat_schedule={
        "daily-opportunity-scrape": {
            "task": "src.pipeline.tasks.scrape_daily_postings",
            "schedule": crontab(hour=8, minute=0),
        },
    },
)