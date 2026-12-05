from email.utils import parsedate_to_datetime
from typing import Any, Callable
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup

from app.core.http_client import request_with_retry
from app.core.logging import get_logger
from app.sources.base import BaseOrderSource, OrderSearchRequest
from app.sources.habr_freelance import classify_order_category, parse_budget_amount

logger = get_logger("sources.rss")


def _first_el(item: ET.Element, *tags: str) -> ET.Element | None:
    for tag in tags:
        el = item.find(tag)
        if el is not None:
            return el
    return None


def parse_rss_items(
    xml_text: str,
    *,
    query: str = "",
    category: str = "",
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Parse standard RSS 2.0 / Atom feeds into normalized order dicts."""
    root = ET.fromstring(xml_text)
    items = root.findall(".//item")
    if not items:
        # Atom fallback
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    results: list[dict[str, Any]] = []
    q_words = [w for w in query.strip().lower().split() if w]

    for item in items:
        title_el = _first_el(item, "title", "{http://www.w3.org/2005/Atom}title")
        link_el = _first_el(item, "link", "{http://www.w3.org/2005/Atom}link")
        desc_el = _first_el(item, "description", "{http://www.w3.org/2005/Atom}summary")
        pub_el = _first_el(item, "pubDate", "{http://www.w3.org/2005/Atom}updated")

        title = (title_el.text or "").strip() if title_el is not None else ""
        if link_el is not None:
            link = (link_el.text or link_el.attrib.get("href") or "").strip()
        else:
            link = ""
        raw_desc = (desc_el.text or "").strip() if desc_el is not None else ""
        clean_desc = BeautifulSoup(raw_desc, "html.parser").get_text(" ", strip=True) if raw_desc else ""

        if not title or not link:
            continue

        combined = f"{title} {clean_desc}"
        if q_words and not any(w in combined.lower() for w in q_words):
            continue

        published_at = None
        if pub_el is not None and pub_el.text:
            try:
                published_at = parsedate_to_datetime(pub_el.text.strip()).replace(tzinfo=None)
            except Exception:
                published_at = None

        tags = [
            (c.text or "").strip()
            for c in item.findall("category")
            if c.text and c.text.strip()
        ]
        results.append(
            {
                "title": title,
                "description": clean_desc[:2000],
                "category": classify_order_category(combined, category),
                "budget_text": "",
                "budget_amount": parse_budget_amount(combined),
                "currency": "RUB",
                "external_id": link.rstrip("/").split("/")[-1],
                "external_url": link,
                "published_at": published_at,
                "tags": tags,
            }
        )
        if len(results) >= limit:
            break
    return results


class FlRuSource(BaseOrderSource):
    """Public RSS feed adapter for FL.ru projects."""

    source_code = "fl_ru"
    RSS_URL = "https://www.fl.ru/rss/all.xml"

    def search(
        self,
        req: OrderSearchRequest,
        *,
        on_found_total: Callable[[int], None] | None = None,
    ) -> list[dict[str, Any]]:
        resp = request_with_retry("GET", req.feed_url or self.RSS_URL)
        if resp.status_code in (403, 429):
            raise RuntimeError(f"Источник FL.ru RSS ограничил доступ (HTTP {resp.status_code})")
        resp.raise_for_status()
        items = parse_rss_items(resp.text, query=req.query, category=req.category, limit=req.limit)
        if on_found_total:
            on_found_total(len(items))
        logger.info("FL.ru RSS collected %d orders for query=%r", len(items), req.query)
        return items


class GenericRssOrderSource(BaseOrderSource):
    """Configurable RSS/Atom feed adapter for custom order streams."""

    source_code = "rss_custom"

    def search(
        self,
        req: OrderSearchRequest,
        *,
        on_found_total: Callable[[int], None] | None = None,
    ) -> list[dict[str, Any]]:
        feed_url = (req.feed_url or req.extra.get("feed_url") or "").strip()
        if not feed_url:
            raise ValueError("Для пользовательского RSS источника нужно указать feed_url")
        resp = request_with_retry("GET", feed_url)
        resp.raise_for_status()
        items = parse_rss_items(resp.text, query=req.query, category=req.category, limit=req.limit)
        if on_found_total:
            on_found_total(len(items))
        return items
