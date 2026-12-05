import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.ai_client import analyze_facts_with_ai
from app.models.entities import (
    AnalysisResult,
    Company,
    Evidence,
    Opportunity,
    Order,
    Service,
)


def _get_service_map(db: Session) -> dict[str, Service]:
    return {s.code: s for s in db.scalars(select(Service)).all()}


def _add_evidence_once(
    db: Session,
    *,
    code: str,
    title: str,
    detail: str,
    severity: str,
    company_id: int | None = None,
    order_id: int | None = None,
    opportunity_id: int | None = None,
) -> Evidence:
    stmt = select(Evidence).where(Evidence.code == code)
    if company_id is not None:
        stmt = stmt.where(Evidence.company_id == company_id)
    if order_id is not None:
        stmt = stmt.where(Evidence.order_id == order_id)
    existing = db.scalar(stmt)
    if existing:
        if opportunity_id and not existing.opportunity_id:
            existing.opportunity_id = opportunity_id
        return existing
    ev = Evidence(
        company_id=company_id,
        order_id=order_id,
        opportunity_id=opportunity_id,
        code=code,
        title=title,
        detail=detail,
        severity=severity,
    )
    db.add(ev)
    db.flush()
    return ev


def _ensure_opportunity(
    db: Session,
    *,
    company_id: int | None = None,
    order_id: int | None = None,
    service: Service | None = None,
    kind: str,
    title: str,
    summary: str,
    reasoning: str = "",
    confidence: float = 0.75,
    source_urls: list[str] | None = None,
    analysis_level: str = "rule",
    priority: str = "medium",
    estimated_budget: int | None = None,
) -> Opportunity:
    stmt = select(Opportunity).where(Opportunity.title == title[:300])
    if company_id is not None:
        stmt = stmt.where(Opportunity.company_id == company_id)
    if order_id is not None:
        stmt = stmt.where(Opportunity.order_id == order_id)
    existing = db.scalar(stmt)
    if existing:
        if reasoning and not existing.reasoning:
            existing.reasoning = reasoning
        return existing
    opp = Opportunity(
        company_id=company_id,
        order_id=order_id,
        service_id=service.id if service else None,
        kind=kind,
        title=title[:300],
        summary=summary,
        reasoning=reasoning,
        confidence=max(0.1, min(1.0, float(confidence))),
        source_urls_json=json.dumps([u for u in (source_urls or []) if u], ensure_ascii=False),
        analysis_level=analysis_level,
        status="new",
        priority=priority,
        estimated_budget=estimated_budget,
    )
    db.add(opp)
    db.flush()
    return opp


def analyze_company(
    db: Session,
    company: Company,
    *,
    analysis: AnalysisResult | None = None,
    use_ai: bool = False,
) -> list[Opportunity]:
    """Two-level opportunity analyzer (Level 1: rules, Level 2: optional AI interpretation)."""
    services = _get_service_map(db)
    created_opps: list[Opportunity] = []
    signals: list[str] = []
    if analysis and analysis.signals_json:
        try:
            signals = json.loads(analysis.signals_json)
        except Exception:
            signals = []

    source_urls = [u for u in (company.primary_url, company.website) if u]

    # Level 1: Website & stub checks
    if company.has_website == "no":
        opp = _ensure_opportunity(
            db,
            company_id=company.id,
            service=services.get("web_development"),
            kind="business_need",
            title=f"Разработка сайта для «{company.name or 'компании'}»",
            summary="У компании отсутствует собственный сайт в карточке.",
            reasoning="В публичном профиле нет веб-сайта — компания теряет часть поискового и мобильного трафика.",
            confidence=0.85,
            source_urls=source_urls,
            analysis_level="rule",
            priority="high",
            estimated_budget=45000,
        )
        _add_evidence_once(
            db,
            company_id=company.id,
            opportunity_id=opp.id,
            code="no_website",
            title="Нет собственного сайта",
            detail="В профиле компании не указан веб-сайт.",
            severity="high",
        )
        created_opps.append(opp)
    elif company.has_website == "clients.site" or "yandex_stub_site" in signals:
        opp = _ensure_opportunity(
            db,
            company_id=company.id,
            service=services.get("web_development"),
            kind="business_need",
            title=f"Замена заглушки clients.site на полноценный сайт для «{company.name}»",
            summary="Используется автогенерируемая заглушка Яндекса без гибкой лидогенерации и SEO.",
            reasoning="Заглушка clients.site ограничивает конверсию и не даёт полноценного управления заявками.",
            confidence=0.9,
            source_urls=source_urls,
            analysis_level="rule",
            priority="high",
            estimated_budget=50000,
        )
        _add_evidence_once(
            db,
            company_id=company.id,
            opportunity_id=opp.id,
            code="yandex_stub_site",
            title="Стоит заглушка clients.site",
            detail=f"Текущий URL: {company.website}",
            severity="high",
        )
        created_opps.append(opp)
    elif company.has_website == "micro_site":
        opp = _ensure_opportunity(
            db,
            company_id=company.id,
            service=services.get("web_development"),
            kind="business_need",
            title=f"Замена мини-страницы ({company.domain or 'Taplink'}) на полноценный сайт для «{company.name}»",
            summary="Вместо полноценного сайта используется биолинк/мини-страница, которая ограничивает поиск, доверие и приём заявок.",
            reasoning=f"Текущая ссылка ({company.website}) подходит для шапки соцсетей, но не заменяет полноценный сайт с услугами, SEO и записью.",
            confidence=0.88,
            source_urls=source_urls,
            analysis_level="rule",
            priority="high",
            estimated_budget=45000,
        )
        _add_evidence_once(
            db,
            company_id=company.id,
            opportunity_id=opp.id,
            code="micro_site",
            title="Используется мини-сайт / Taplink",
            detail=f"Текущий URL: {company.website}",
            severity="high",
        )
        created_opps.append(opp)
    elif any(s in signals for s in ("no_https", "not_mobile_friendly", "no_lead_form", "site_unreachable", "http_error", "slow_response")):
        opp = _ensure_opportunity(
            db,
            company_id=company.id,
            service=services.get("project_refinement"),
            kind="business_need",
            title=f"Доработка и модернизация сайта «{company.name}»",
            summary=f"На сайте ({company.website}) выявлены технические/конверсионные пробелы.",
            reasoning=analysis.summary if analysis else "Обнаружены технические замечания при проверке сайта.",
            confidence=0.8,
            source_urls=source_urls,
            analysis_level="rule",
            priority="medium",
            estimated_budget=30000,
        )
        for sig in signals:
            _add_evidence_once(
                db,
                company_id=company.id,
                opportunity_id=opp.id,
                code=sig,
                title=f"Сигнал сайта: {sig}",
                detail=analysis.summary if analysis else "",
                severity="medium",
            )
        created_opps.append(opp)

    # Level 1: Service niche -> Telegram bot / online booking / CRM
    cat_text = f"{company.category} {company.query} {company.name}".lower()
    service_niches = ("стоматолог", "клиник", "мед", "авто", "сервис", "шино", "салон", "барбер", "красот", "кофе", "достав", "курс", "обуч")
    no_booking = analysis is not None and analysis.has_booking is False
    if any(k in cat_text for k in service_niches) and (not company.telegram or no_booking):
        opp_bot = _ensure_opportunity(
            db,
            company_id=company.id,
            service=services.get("telegram_bots"),
            kind="business_need",
            title=f"Telegram-бот / онлайн-запись для «{company.name}»",
            summary="Сервисный бизнес без явной онлайн-записи или Telegram-канала.",
            reasoning="Автоматизация записи в Telegram снижает потери заявок в нерабочее время.",
            confidence=0.68,
            source_urls=source_urls,
            analysis_level="rule",
            priority="medium",
            estimated_budget=35000,
        )
        _add_evidence_once(
            db,
            company_id=company.id,
            opportunity_id=opp_bot.id,
            code="service_niche_automation",
            title="Сервисная ниша без онлайн-записи/TG",
            detail=f"Категория: {company.category or company.query}",
            severity="info",
        )
        created_opps.append(opp_bot)

    if company.phone or company.whatsapp:
        _add_evidence_once(
            db,
            company_id=company.id,
            code="has_direct_contacts",
            title="Есть прямые контакты для аутрича",
            detail=company.phone or company.whatsapp,
            severity="info",
        )

    # Level 2: Optional AI interpretation
    if use_ai:
        facts: dict[str, Any] = {
            "name": company.name,
            "category": company.category,
            "city": company.city,
            "has_website": company.has_website,
            "website": company.website,
            "rating": company.rating,
            "reviews": company.reviews,
            "has_phone": bool(company.phone),
            "has_telegram": bool(company.telegram),
            "website_signals": signals,
            "website_summary": analysis.summary if analysis else "",
        }
        ai_res = analyze_facts_with_ai(db, facts)
        if ai_res:
            uncertainty = str(ai_res.get("uncertainty") or "").strip()
            if uncertainty:
                _add_evidence_once(
                    db,
                    company_id=company.id,
                    code="ai_uncertainty",
                    title="AI отметил недостаток данных",
                    detail=uncertainty[:500],
                    severity="info",
                )
            for item in ai_res.get("opportunities") or []:
                srv_code = str(item.get("service_code") or "web_development")
                opp_ai = _ensure_opportunity(
                    db,
                    company_id=company.id,
                    service=services.get(srv_code),
                    kind="business_need",
                    title=str(item.get("title") or f"AI-рекомендация для «{company.name}»"),
                    summary=str(item.get("problem") or ""),
                    reasoning=str(item.get("reasoning") or ""),
                    confidence=float(item.get("confidence") or 0.5),
                    source_urls=source_urls,
                    analysis_level="ai",
                    priority="medium",
                )
                _add_evidence_once(
                    db,
                    company_id=company.id,
                    opportunity_id=opp_ai.id,
                    code=f"ai_{srv_code}",
                    title=f"AI-интерпретация ({srv_code})",
                    detail=str(item.get("reasoning") or "")[:500],
                    severity="info",
                )
                created_opps.append(opp_ai)

    return created_opps


def analyze_order(db: Session, order: Order, *, use_ai: bool = False) -> Opportunity:
    """Map an external published order to an Opportunity and Evidence."""
    services = _get_service_map(db)
    cat_to_service = {
        "web_development": "web_development",
        "backend_development": "backend_development",
        "telegram_bots": "telegram_bots",
        "automation": "automation",
        "crm_integration": "crm_integration",
        "ai_development": "ai_assistants",
        "data_processing": "data_processing",
        "tech_support": "tech_support",
    }
    service = services.get(cat_to_service.get(order.category, "web_development"))
    priority = "high" if (order.budget_amount or 0) >= 30000 else "medium"
    opp = _ensure_opportunity(
        db,
        order_id=order.id,
        service=service,
        kind="published_order",
        title=order.title,
        summary=order.description[:400] if order.description else f"Опубликованный заказ ({order.budget_text or 'бюджет не указан'})",
        reasoning=f"Опубликованный запрос по направлению «{service.name if service else order.category}».",
        confidence=0.85 if len(order.description or "") >= 50 else 0.65,
        source_urls=[order.external_url],
        analysis_level="rule",
        priority=priority,
        estimated_budget=order.budget_amount,
    )
    _add_evidence_once(
        db,
        order_id=order.id,
        opportunity_id=opp.id,
        code="published_order_active",
        title="Опубликованный заказ на IT-услуги",
        detail=f"Категория: {order.category}, бюджет: {order.budget_text or order.budget_amount or 'не указан'}",
        severity="high",
    )
    if use_ai:
        ai_res = analyze_facts_with_ai(
            db,
            {"title": order.title, "description": order.description[:1500], "budget": order.budget_text},
        )
        if ai_res and ai_res.get("uncertainty"):
            _add_evidence_once(
                db,
                order_id=order.id,
                opportunity_id=opp.id,
                code="ai_uncertainty",
                title="AI отметил недостаток данных в ТЗ",
                detail=str(ai_res["uncertainty"])[:500],
                severity="info",
            )
    return opp
