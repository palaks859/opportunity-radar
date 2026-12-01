from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from src.scrapers.base import BaseScraper, ScrapedPosting, can_fetch, compute_content_hash


class PythonOrgJobsScraper(BaseScraper):
    source_name = "Python.org Official Job Board"
    base_url = "https://www.python.org/jobs/"
    scraper_type = "playwright"

    async def fetch_postings(self, max_jobs: int = 10) -> list[ScrapedPosting]:
        if not await can_fetch(self.base_url):
            return []

        results: list[ScrapedPosting] = []
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(user_agent="OpportunityRadarBot/0.1")
            page = await context.new_page()

            await page.goto(self.base_url, wait_until="domcontentloaded", timeout=30000)
            soup = BeautifulSoup(await page.content(), "html.parser")

            job_links: list[str] = []
            for a_tag in soup.select("ol.list-recent-jobs li h2 a"):
                href = a_tag.get("href")
                if href:
                    job_links.append(urljoin(self.base_url, href))
                if len(job_links) >= max_jobs:
                    break

            for link in job_links:
                if not await can_fetch(link):
                    continue
                await self.polite_delay()
                await page.goto(link, wait_until="domcontentloaded", timeout=30000)
                detail_soup = BeautifulSoup(await page.content(), "html.parser")
                main_block = detail_soup.select_one("div.job-description") or detail_soup.body
                if not main_block:
                    continue

                raw_text = main_block.get_text("\n", strip=True)[:4500]
                if len(raw_text) < 100:
                    continue

                results.append(
                    ScrapedPosting(
                        external_url=link,
                        raw_text=raw_text,
                        content_hash=compute_content_hash(link, raw_text),
                    )
                )

            await browser.close()
        return results