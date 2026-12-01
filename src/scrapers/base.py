from abc import ABC, abstractmethod
import asyncio
from dataclasses import dataclass
import hashlib
import re
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx


@dataclass
class ScrapedPosting:
    external_url: str
    raw_text: str
    content_hash: str


def compute_content_hash(title_or_url: str, raw_text: str) -> str:
    normalized = re.sub(r"\s+", " ", f"{title_or_url.strip()} {raw_text.strip()}").lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


async def can_fetch(url: str, user_agent: str = "OpportunityRadarBot/0.1") -> bool:
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(robots_url)
            if resp.status_code != 200:
                return True
            rp = RobotFileParser()
            rp.parse(resp.text.splitlines())
            return rp.can_fetch(user_agent, url)
    except Exception:
        return True


class BaseScraper(ABC):
    source_name: str
    base_url: str
    scraper_type: str

    def __init__(self, rate_limit_seconds: float = 1.5) -> None:
        self.rate_limit_seconds = rate_limit_seconds

    async def polite_delay(self) -> None:
        await asyncio.sleep(self.rate_limit_seconds)

    @abstractmethod
    async def fetch_postings(self) -> list[ScrapedPosting]:
        raise NotImplementedError