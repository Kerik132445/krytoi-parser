import re
from typing import Any, Callable
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from app.core.http_client import request_with_retry
from app.core.logging import get_logger
from app.sources.base import BaseOrderSource, OrderSearchRequest

logger = get_logger("sources.habr")


def classify_order_category(text: str, explicit_category: str = "") -> str:
    if explicit_category:
        return explicit_category
    low = text.lower()
    if any(k in low for k in ("telegram", "телеграм", "тг бот", "tg бот", "бот")):
        return "telegram_bots"
    if any(k in low for k in ("ai", "ии", "нейросет", "gpt", "llm", "rag", "чат-бот", "ассистент")):
        return "ai_development"
    if any(k in low for k in ("crm", "битрикс", "amocrm", "амоцрм", "1с", "интеграц")):
        return "crm_integration"
    if any(k in low for k in ("парс", "scraping", "скрап", "etl", "excel", "данн")):
        return "data_processing"
    if any(k in low for k in ("автомат", "скрипт", "n8n", "make", "zapier", "процесс")):
        return "automation"
    if any(k in low for k in ("backend", "бэкенд", "fastapi", "django", "api", "микросервис", "sql")):
        return "backend_development"
    if any(k in low for k in ("поддерж", "админ", "devops", "сервер", "исправить", "баг")):
        return "tech_support"
    return "web_development"


def parse_budget_amount(budget_text: str) -> int | None:
    digits = re.sub(r"[^\d]", "", budget_text or "")
    if not digits:
        return None
    try:
        val = int(digits)
        return val if val > 0 else None
    except ValueError:
        return None


class HabrFreelanceSource(BaseOrderSource):
    """Public HTML parser for open orders on freelance.habr.com/tasks."""

    source_code = "habr_freelance"
    BASE_URL = "https://freelance.habr.com/tasks"

    def search(
        self,
        req: OrderSearchRequest,
        *,
        on_found_total: Callable[[int], None] | None = None,
    ) -> list[dict[str, Any]]:
        url = self.BASE_URL
        if req.query.strip():
            url = f"{self.BASE_URL}?q={quote(req.query.strip())}"

        resp = request_with_retry("GET", url)
        if resp.status_code in (403, 429):
            raise RuntimeError(f"Источник Habr Freelance ограничил доступ (HTTP {resp.status_code})")
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        task_nodes = soup.select("li.content-list__item, article.task, .task")
        if on_found_total:
            on_found_total(min(len(task_nodes), req.limit))

        results: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for node in task_nodes:
            link = node.select_one("a[href*='/tasks/']")
            if not link:
                continue
            href = (link.get("href") or "").strip()
            full_url = urljoin("https://freelance.habr.com", href).split("?")[0]
            if full_url in seen_urls or not re.search(r"/tasks/\d+", full_url):
                continue
            seen_urls.add(full_url)

            title = link.get_text(" ", strip=True)
            price_el = node.select_one(".task__price, .count, [class*='price']")
            budget_text = price_el.get_text(" ", strip=True) if price_el else ""
            tags = [t.get_text(" ", strip=True) for t in node.select(".tags__item_link, .tags a") if t.get_text(strip=True)]
            desc_el = node.select_one(".task__description, .description, p")
            description = desc_el.get_text(" ", strip=True) if desc_el else ""

            combined_text = f"{title} {description} {' '.join(tags)}"
            if req.query.strip():
                q_low = req.query.strip().lower()
                if q_low not in combined_text.lower() and not any(w in combined_text.lower() for w in q_low.split()):
                    continue

            results.append(
                {
                    "title": title,
                    "description": description,
                    "category": classify_order_category(combined_text, req.category),
                    "budget_text": budget_text,
                    "budget_amount": parse_budget_amount(budget_text),
                    "currency": "RUB",
                    "external_id": full_url.rstrip("/").split("/")[-1],
                    "external_url": full_url,
                    "tags": tags,
                }
            )
            if len(results) >= req.limit:
                break

        logger.info("Habr Freelance collected %d orders for query=%r", len(results), req.query)
        return results
