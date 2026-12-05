import asyncio
from datetime import datetime
import hashlib
import json
import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.enrichment.vk import enrich_company_from_vk
from app.enrichment.website import enrich_company_website
from app.models.entities import AnalysisResult, Company, Order

logger = get_logger("enrichment.service")

TECH_KEYWORDS = [
    "python", "fastapi", "django", "flask", "aiogram", "telebot",
    "react", "vue", "next.js", "typescript", "javascript", "node.js",
    "php", "laravel", "1c-bitrix", "битрикс", "wordpress", "tilda",
    "postgresql", "mysql", "sqlite", "redis", "docker", "linux",
    "amocrm", "битрикс24", "1с", "n8n", "openai", "gpt", "llm", "rag",
]

DEADLINE_RE = re.compile(
    r"(?:срок|до|за)\s+(\d+\s*(?:дн(?:я|ей)|недел[иья]|час(?:а|ов)|месяц(?:а|ев)?))",
    re.IGNORECASE,
)


def compute_company_hash(company: Company) -> str:
    raw = "|".join([
        company.name or "",
        company.category or "",
        company.city or "",
        company.address or "",
        company.phone or "",
        company.website or "",
        company.telegram or "",
        company.whatsapp or "",
        company.vk or "",
        company.email or "",
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def compute_order_hash(order: Order) -> str:
    raw = "|".join([
        order.title or "",
        order.description or "",
        order.budget_text or "",
        str(order.budget_amount or ""),
        order.contact_info or "",
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def enrich_company(db: Session, company: Company, *, force: bool = False) -> tuple[AnalysisResult | None, bool]:
    """Enrich company data & website; skip if data hash unchanged unless force=True."""
    new_hash = compute_company_hash(company)
    if not force and company.data_hash == new_hash and company.last_checked_at is not None:
        return None, False

    if not company.website and company.vk:
        enrich_company_from_vk(db, company)

    analysis: AnalysisResult | None = None
    if company.website:
        analysis = enrich_company_website(db, company)
        company.confidence = 0.9 if analysis.http_status and analysis.http_status < 400 else 0.7
    else:
        company.last_checked_at = datetime.now()
        company.confidence = 0.65

    if not company.services_text and company.category:
        company.services_text = company.category

    company.data_hash = compute_company_hash(company)
    return analysis, True


def enrich_order(db: Session, order: Order, *, force: bool = False) -> bool:
    """Extract technologies, deadline, and hash for an order."""
    new_hash = compute_order_hash(order)
    if not force and order.data_hash == new_hash and order.last_checked_at is not None:
        return False

    combined = f"{order.title} {order.description}".lower()
    found_tech = [kw for kw in TECH_KEYWORDS if kw in combined]
    order.technologies_json = json.dumps(found_tech, ensure_ascii=False)

    if not order.deadline_text:
        m = DEADLINE_RE.search(f"{order.title} {order.description}")
        if m:
            order.deadline_text = m.group(0)[:100]

    order.is_actual = order.status not in ("rejected", "irrelevant", "won")
    order.last_checked_at = datetime.now()
    order.confidence = 0.9 if len(order.description or "") >= 50 else 0.7
    order.data_hash = compute_order_hash(order)
    return True


async def run_bounded_async(items: list[Any], worker_coro: Any, *, max_concurrency: int = 4) -> list[Any]:
    """Execute async enrichment tasks with bounded concurrency and partial error isolation."""
    sem = asyncio.Semaphore(max_concurrency)

    async def _guarded(item: Any) -> Any:
        async with sem:
            try:
                return await worker_coro(item)
            except Exception as exc:
                logger.warning("Async enrichment item failed: %s", exc)
                return None

    return await asyncio.gather(*(_guarded(it) for it in items))
