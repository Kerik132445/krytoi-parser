import json
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import Company, Opportunity, Order, Service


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
            "scope": f"Базовый запуск ({srv_name}): ключевой сценарий, приём заявок, быстрая интеграция.",
            "timeline": "3–5 дней",
            "price_hint": f"от {int(base * 0.7):,} ₽".replace(",", " "),
        },
        {
            "tier": "Оптимальный (под ключ)",
            "scope": f"Полное решение ({srv_name}): дизайн/логика, интеграция с CRM/Telegram, аналитика и тестирование.",
            "timeline": "7–14 дней",
            "price_hint": f"от {base:,} ₽".replace(",", " "),
        },
        {
            "tier": "Расширенный + поддержка",
            "scope": "Индивидуальная архитектура, дополнительные интеграции, 1 месяц техподдержки.",
            "timeline": "от 14 дней",
            "price_hint": f"от {int(base * 1.5):,} ₽".replace(",", " "),
        },
    ]


def generate_outreach_message(
    *,
    company: Company | None = None,
    order: Order | None = None,
    opportunity: Opportunity | None = None,
    service: Service | None = None,
    template_kind: str = "auto",
) -> str:
    """Generate personalized first-touch outreach draft (never sent automatically)."""
    if order is not None:
        title = order.title.strip()
        budget_part = f" (бюджет: {order.budget_text})" if order.budget_text else ""
        return (
            f"Здравствуйте! Откликаюсь по задаче «{title}»{budget_part}. "
            "Занимаюсь разработкой под ключ (Python/FastAPI, боты, автоматизация, веб-сервисы). "
            "Изучил описание — могу предложить поэтапный план реализации и оценку сроков уже сегодня. "
            "Удобно обсудить детали здесь или в Telegram?"
        )

    if company is None:
        return "Здравствуйте! Готов обсудить разработку и автоматизацию для вашего проекта."

    name = (company.name or "вас").replace("*", "").strip()
    service_code = service.code if service else "web_development"
    domain_low = (company.domain or company.website or "").lower()
    if "dikidi" in domain_low or "yclients" in domain_low:
        micro_gap = f"сейчас вместо полноценного сайта стоит ссылка на сервис записи ({company.domain or 'Dikidi'}) — для постоянных клиентов норм, но для поиска и новых заявок он не совсем подходит"
    else:
        micro_gap = f"сейчас вместо полноценного сайта стоит мини-страница ({company.domain or 'Taplink'}) — для соцсетей норм, но для поиска и заявок он не совсем подходит"

    site_gap = (
        "вместо нормального сайта стоит стандартная заглушка Яндекса"
        if company.has_website == "clients.site"
        else micro_gap
        if company.has_website == "micro_site"
        else "своего сайта в профиле пока нет"
        if company.has_website == "no"
        else "на текущем сайте есть точки роста по скорости и заявкам"
    )

    if template_kind == "food":
        return (
            f"Добрый день! Увидел «{name}» на Яндекс.Картах — отличная карточка, но {site_gap}. "
            "Могу собрать вам лёгкий сайт с меню и кнопкой заказа/брони, чтобы люди не уходили к конкурентам. "
            "Скинуть пару примеров?"
        )
    if template_kind == "service" or service_code == "telegram_bots":
        return (
            f"Здравствуйте! Видел «{name}» на Яндекс.Картах — {site_gap}. "
            "Делаю понятные сайты с прайсом и Telegram-ботов для онлайн-записи клиентов без лишней рутины. "
            "Если актуально, покажу 2–3 похожих проекта."
        )
    if template_kind == "direct":
        return (
            f"Добрый день! Наткнулся на «{name}» на Яндекс.Картах — вижу, что {site_gap}. "
            "Подскажите, рассматриваете запуск нормального сайта или автоматизации заявок?"
        )

    return (
        f"Добрый день! Увидел «{name}» на Яндекс.Картах — вижу, что {site_gap}. "
        "Занимаюсь разработкой сайтов, Telegram-ботов и интеграций под ключ для бизнеса. "
        "Могу за пару дней собрать аккуратное решение под заявки с телефона. Интересно глянуть примеры?"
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
    db.flush()

    return {
        "opportunity_id": opportunity.id,
        "service_name": service.name if service else "IT-услуга",
        "reasoning": reasoning,
        "draft": draft,
        "offer_variants": variants,
    }
