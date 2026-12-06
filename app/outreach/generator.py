import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import AnalysisResult, Company, Opportunity, Order, Service
from app.outreach.playbooks import compose_company_outreach, get_time_greeting


def build_offer_variants(
    *,
    service: Service | None = None,
    budget_hint: int | None = None,
) -> list[dict[str, Any]]:
    """Propose 3 commercial offer tiers for an opportunity."""
    srv_name = service.name if service else "IT-решение"
    base = budget_hint or 35000
    return [
        {
            "tier": "Старт / MVP",
            "scope": f"Базовый запуск ({srv_name}): главная страница или бот, форма заявки, подключение мессенджеров.",
            "timeline": "3-5 дней",
            "price_hint": f"от {int(base * 0.7):,} ₽".replace(",", " "),
        },
        {
            "tier": "Оптимальный (под ключ)",
            "scope": f"Полное решение ({srv_name}): структура под услуги, адаптив под телефон, интеграция с CRM/Telegram и тестами.",
            "timeline": "7-14 дней",
            "price_hint": f"от {base:,} ₽".replace(",", " "),
        },
        {
            "tier": "Расширенный + поддержка",
            "scope": "Дополнительные разделы и интеграции (оплата, 1С, аналитика), плюс месяц техподдержки.",
            "timeline": "от 14 дней",
            "price_hint": f"от {int(base * 1.5):,} ₽".replace(",", " "),
        },
    ]


def generate_outreach_message(
    *,
    db: Session | None = None,
    company: Company | None = None,
    order: Order | None = None,
    opportunity: Opportunity | None = None,
    service: Service | None = None,
    template_kind: str = "auto",
) -> str:
    """Generate personalized first-touch outreach draft (never sent automatically)."""
    greeting = get_time_greeting()
    if order is not None:
        title = order.title.strip()
        budget_part = f" (бюджет: {order.budget_text})" if order.budget_text else ""
        return (
            f"{greeting} Откликаюсь по задаче «{title}»{budget_part}. "
            "Занимаюсь разработкой под ключ (Python/FastAPI, боты, автоматизация, сайты). "
            "Изучил описание, могу сразу расписать план работ и сроки. "
            "Удобно обсудить детали здесь или в Telegram?"
        )

    if company is None:
        return f"{greeting} Готов обсудить разработку и автоматизацию для вашего проекта."

    analysis_summary = ""
    if db is not None:
        latest_an = db.scalar(
            select(AnalysisResult).where(AnalysisResult.company_id == company.id).order_by(AnalysisResult.id.desc())
        )
        if latest_an:
            analysis_summary = latest_an.summary

    return compose_company_outreach(
        name=company.name,
        category=company.category,
        query=company.query,
        has_website=company.has_website,
        website=company.website,
        domain=company.domain,
        rating=company.rating,
        reviews=company.reviews,
        analysis_summary=analysis_summary,
        niche_override=template_kind,
    )


def prepare_outreach_package(
    db: Session,
    opportunity: Opportunity,
    *,
    template_kind: str = "auto",
) -> dict[str, Any]:
    """Build and save an outreach draft + offer variants on the Opportunity."""
    company = db.get(Company, opportunity.company_id) if opportunity.company_id else None
    order = db.get(Order, opportunity.order_id) if opportunity.order_id else None
    service = db.get(Service, opportunity.service_id) if opportunity.service_id else None

    draft = generate_outreach_message(
        db=db,
        company=company,
        order=order,
        opportunity=opportunity,
        service=service,
        template_kind=template_kind,
    )
    variants = build_offer_variants(service=service, budget_hint=opportunity.estimated_budget)
    reasoning = opportunity.reasoning or opportunity.summary

    opportunity.outreach_draft = draft
    opportunity.offer_variants_json = json.dumps(variants, ensure_ascii=False)
    if opportunity.status == "new":
        opportunity.status = "proposal_ready"
        if company and company.lead_status == "new":
            company.lead_status = "proposal_ready"
    db.flush()

    return {
        "opportunity_id": opportunity.id,
        "service_name": service.name if service else "IT-услуга",
        "reasoning": reasoning,
        "draft": draft,
        "offer_variants": variants,
    }
