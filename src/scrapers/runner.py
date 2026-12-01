import asyncio
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Posting, Run, Source
from src.db.session import AsyncSessionLocal, init_db
from src.scrapers.base import BaseScraper
from src.scrapers.sources.playwright_board import PythonOrgJobsScraper
from src.scrapers.sources.remotive import RemotiveAPIScraper


async def get_or_create_source(session: AsyncSession, scraper: BaseScraper) -> Source:
    result = await session.execute(select(Source).where(Source.name == scraper.source_name))
    source = result.scalar_one_or_none()
    if source is None:
        source = Source(
            name=scraper.source_name,
            base_url=scraper.base_url,
            scraper_type=scraper.scraper_type,
        )
        session.add(source)
        await session.flush()
    return source


async def run_all_scrapers() -> dict[str, int]:
    await init_db()
    scrapers: list[BaseScraper] = [RemotiveAPIScraper(), PythonOrgJobsScraper()]

    async with AsyncSessionLocal() as session:
        run = Run(status="running")
        session.add(run)
        await session.commit()
        await session.refresh(run)

        total_scraped = 0
        total_new = 0

        try:
            fetched_batches = await asyncio.gather(
                *(s.fetch_postings() for s in scrapers),
                return_exceptions=True,
            )

            for scraper, batch in zip(scrapers, fetched_batches):
                if isinstance(batch, Exception):
                    print(f"[WARN] {scraper.source_name} failed: {batch}")
                    continue

                source = await get_or_create_source(session, scraper)
                total_scraped += len(batch)

                for item in batch:
                    exists = await session.execute(
                        select(Posting.id).where(Posting.content_hash == item.content_hash)
                    )
                    if exists.scalar_one_or_none() is not None:
                        continue

                    session.add(
                        Posting(
                            source_id=source.id,
                            external_url=item.external_url,
                            content_hash=item.content_hash,
                            raw_text=item.raw_text,
                        )
                    )
                    total_new += 1

            run.status = "succeeded"
            run.postings_scraped = total_scraped
            run.postings_new = total_new
            run.finished_at = datetime.now(timezone.utc)
            await session.commit()
            return {"scraped": total_scraped, "new": total_new}

        except Exception as exc:
            run.status = "failed"
            run.error_message = str(exc)
            run.finished_at = datetime.now(timezone.utc)
            await session.commit()
            raise


if __name__ == "__main__":
    summary = asyncio.run(run_all_scrapers())
    print(f"Scrape complete: {summary}")