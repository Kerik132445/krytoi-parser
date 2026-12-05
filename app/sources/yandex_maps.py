from typing import Any, Callable

from app.core.config import PROFILE_DIR
from app.sources.base import BaseBusinessSource, BusinessSearchRequest
from parser import run_scrape


class YandexMapsSource(BaseBusinessSource):
    """Business discovery adapter wrapping the existing Scrapling Yandex Maps parser."""

    source_code = "yandex_maps"

    def search(
        self,
        req: BusinessSearchRequest,
        *,
        on_found_total: Callable[[int], None] | None = None,
        on_item: Callable[[int, dict[str, Any] | None, bool], None] | None = None,
    ) -> list[dict[str, Any]]:
        include_all = req.include_all or req.site_filter in ("all", "has_site")
        raw_cards = run_scrape(
            query=req.query,
            city=req.city,
            limit=req.limit,
            include_all=include_all,
            headless=req.headless,
            profile_dir=PROFILE_DIR,
            on_urls_found=on_found_total,
            on_card_parsed=on_item,
        )
        normalized: list[dict[str, Any]] = []
        for card in raw_cards:
            item = dict(card)
            item["primary_url"] = card.get("yandex_url", "")
            item["external_id"] = card.get("yandex_url", "").rstrip("/").split("/")[-1]
            normalized.append(item)
        return normalized
