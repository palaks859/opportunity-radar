import httpx
from bs4 import BeautifulSoup

from src.scrapers.base import BaseScraper, ScrapedPosting, compute_content_hash


class RemotiveAPIScraper(BaseScraper):
    source_name = "Remotive Software & AI Feed"
    base_url = "https://remotive.com/api/remote-jobs?category=software-dev&limit=25"
    scraper_type = "api"

    KEYWORDS = ("python", "ai", "ml", "backend", "engineer", "intern", "data", "automation")

    async def fetch_postings(self) -> list[ScrapedPosting]:
        results: list[ScrapedPosting] = []
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(self.base_url)
            resp.raise_for_status()
            jobs = resp.json().get("jobs", [])

        for job in jobs:
            title = job.get("title", "")
            company = job.get("company_name", "")
            url = job.get("url", "")
            location = job.get("candidate_required_location", "Remote")
            salary = job.get("salary", "Not specified")
            description_html = job.get("description", "")

            plain_desc = BeautifulSoup(description_html, "html.parser").get_text(" ", strip=True)
            combined_lower = f"{title} {plain_desc}".lower()
            if not any(kw in combined_lower for kw in self.KEYWORDS):
                continue

            raw_text = (
                f"Title: {title}\n"
                f"Company: {company}\n"
                f"Location: {location}\n"
                f"Compensation: {salary}\n"
                f"Description:\n{plain_desc[:4000]}"
            )
            results.append(
                ScrapedPosting(
                    external_url=url,
                    raw_text=raw_text,
                    content_hash=compute_content_hash(url, raw_text),
                )
            )
        return results