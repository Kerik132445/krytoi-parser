import csv
from datetime import datetime, timedelta
import io
import json
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.deduplication.normalizer import (
    normalize_company_name,
    normalize_domain,
    normalize_phone,
    normalize_text,
)
from app.models.entities import (
    AnalysisResult,
    BlacklistEntry,
    Company,
    DuplicateCandidate,
    Evidence,
    Interaction,
    Notification,
    Opportunity,
    Order,
    Score,
    Service,
    Source,
    SourceRecord,
    Task,
)

CRM_STATUSES = [
    "new",
    "needs_review",
    "qualified",
    "proposal_ready",
    "contacted",
    "replied",
    "negotiation",
    "won",
    "rejected",
    "irrelevant",
]


def company_to_legacy_dict(db: Session, c: Company) -> dict[str, Any]:
    latest_score = db.scalar(select(Score).where(Score.company_id == c.id).order_by(Score.id.desc()))
    latest_analysis = db.scalar(
        select(AnalysisResult).where(AnalysisResult.company_id == c.id).order_by(AnalysisResult.id.desc())
    )
    opps_count = db.scalar(select(func.count(Opportunity.id)).where(Opportunity.company_id == c.id)) or 0
    sources = db.scalars(select(SourceRecord).where(SourceRecord.company_id == c.id)).all()
    return {
        "id": c.id,
        "job_id": c.search_job_id,
        "query": c.query,
        "city": c.city,
        "name": c.name,
        "category": c.category,
        "description": c.description,
        "services_text": c.services_text,
        "rating": c.rating,
        "reviews": c.reviews,
        "phone": c.phone,
        "website": c.website,
        "domain": c.domain,
        "has_website": c.has_website,
        "telegram": c.telegram,
        "whatsapp": c.whatsapp,
        "vk": c.vk,
        "email": c.email,
        "address": c.address,
        "yandex_url": c.primary_url,
        "primary_url": c.primary_url,
        "wa_status": c.wa_status,
        "lead_status": c.lead_status,
        "priority": c.priority,
        "confidence": c.confidence,
        "last_checked_at": c.last_checked_at.strftime("%Y-%m-%d %H:%M") if c.last_checked_at else "",
        "notes": c.notes,
        "score": latest_score.total_score if latest_score else 0,
        "tier": latest_score.tier if latest_score else "cold",
        "score_explanation": latest_score.explanation if latest_score else "",
        "analysis_summary": latest_analysis.summary if latest_analysis else "",
        "opportunities_count": opps_count,
        "sources_count": len(sources),
        "created_at": c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else "",
        "updated_at": c.updated_at.strftime("%Y-%m-%d %H:%M:%S") if c.updated_at else "",
    }


def list_companies(
    db: Session,
    *,
    site_filter: str = "all",
    lead_status: str = "all",
    priority: str = "all",
    source_code: str = "all",
    service_code: str = "all",
    sort_by: str = "id_desc",
    search: str = "",
    city: str = "",
) -> list[dict[str, Any]]:
    stmt = select(Company)
    if site_filter == "targets":
        stmt = stmt.where(Company.has_website.in_(["no", "clients.site", "micro_site"]))
    elif site_filter in ("no", "clients.site", "micro_site", "yes"):
        stmt = stmt.where(Company.has_website == site_filter)

    if lead_status and lead_status != "all":
        stmt = stmt.where(Company.lead_status == lead_status)
    if priority and priority != "all":
        stmt = stmt.where(Company.priority == priority)
    if city.strip():
        stmt = stmt.where(Company.city.ilike(f"%{city.strip()}%"))

    if source_code and source_code != "all":
        src = db.scalar(select(Source).where(Source.code == source_code))
        if src:
            comp_ids = select(SourceRecord.company_id).where(
                SourceRecord.source_id == src.id, SourceRecord.company_id.is_not(None)
            )
            stmt = stmt.where(Company.id.in_(comp_ids))

    if service_code and service_code != "all":
        srv = db.scalar(select(Service).where(Service.code == service_code))
        if srv:
            comp_ids = select(Opportunity.company_id).where(
                Opportunity.service_id == srv.id, Opportunity.company_id.is_not(None)
            )
            stmt = stmt.where(Company.id.in_(comp_ids))

    if search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Company.name.ilike(like),
                Company.category.ilike(like),
                Company.city.ilike(like),
                Company.query.ilike(like),
                Company.address.ilike(like),
                Company.phone.ilike(like),
                Company.domain.ilike(like),
            )
        )

    rows = db.scalars(stmt.order_by(Company.id.desc())).all()
    items = [company_to_legacy_dict(db, c) for c in rows]
    if sort_by == "score_desc":
        items.sort(key=lambda x: x["score"], reverse=True)
    elif sort_by == "priority":
        order_map = {"high": 0, "medium": 1, "low": 2}
        items.sort(key=lambda x: (order_map.get(x["priority"], 3), -x["score"]))
    return items


def update_company_crm(
    db: Session,
    company_id: int,
    *,
    lead_status: str | None = None,
    priority: str | None = None,
    notes: str | None = None,
) -> bool:
    comp = db.get(Company, company_id)
    if not comp:
        return False
    old_status = comp.lead_status
    changed = False
    if lead_status is not None:
        comp.lead_status = lead_status
        changed = True
    if priority is not None:
        comp.priority = priority
        changed = True
    if notes is not None:
        comp.notes = notes
        changed = True
    if not changed:
        return False
    comp.updated_at = datetime.now()
    if lead_status is not None and lead_status != old_status:
        db.add(
            Interaction(
                company_id=comp.id,
                channel="crm",
                kind="status_change",
                old_status=old_status,
                new_status=lead_status,
            )
        )
        linked_opps = db.scalars(select(Opportunity).where(Opportunity.company_id == comp.id)).all()
        for opp in linked_opps:
            opp.status = lead_status
            opp.updated_at = datetime.now()
    return True


def update_opportunity_crm(
    db: Session,
    opp_id: int,
    *,
    status: str | None = None,
    priority: str | None = None,
    notes: str | None = None,
    outreach_draft: str | None = None,
) -> bool:
    opp = db.get(Opportunity, opp_id)
    if not opp:
        return False
    old_status = opp.status
    if status is not None:
        opp.status = status
    if priority is not None:
        opp.priority = priority
    if notes is not None:
        opp.notes = notes
    if outreach_draft is not None:
        opp.outreach_draft = outreach_draft
    opp.updated_at = datetime.now()

    if status is not None and status != old_status:
        if opp.company_id:
            comp = db.get(Company, opp.company_id)
            if comp and comp.lead_status != status:
                prev_comp_status = comp.lead_status
                comp.lead_status = status
                comp.updated_at = datetime.now()
                db.add(
                    Interaction(
                        company_id=comp.id,
                        opportunity_id=opp.id,
                        channel="crm",
                        kind="status_change",
                        old_status=prev_comp_status,
                        new_status=status,
                    )
                )
            for sibling in db.scalars(
                select(Opportunity).where(Opportunity.company_id == opp.company_id, Opportunity.id != opp.id)
            ).all():
                if sibling.status in ("new", "needs_review", "qualified", "proposal_ready") or status in (
                    "contacted", "replied", "negotiation", "won", "rejected", "irrelevant"
                ):
                    sibling.status = status
                    sibling.updated_at = datetime.now()
        if opp.order_id:
            order = db.get(Order, opp.order_id)
            if order and order.status != status:
                prev_order_status = order.status
                order.status = status
                order.updated_at = datetime.now()
                db.add(
                    Interaction(
                        order_id=order.id,
                        opportunity_id=opp.id,
                        channel="crm",
                        kind="status_change",
                        old_status=prev_order_status,
                        new_status=status,
                    )
                )
    return True


def delete_company_with_blacklist(db: Session, company_id: int) -> bool:
    comp = db.get(Company, company_id)
    if not comp:
        return False
    db.add(
        BlacklistEntry(
            yandex_url=comp.primary_url or "",
            phone_norm=normalize_phone(comp.phone),
            name_norm=normalize_company_name(comp.name),
            city_norm=normalize_text(comp.city),
            domain_norm=normalize_domain(comp.website),
        )
    )
    db.delete(comp)
    return True


def get_dashboard_stats(db: Session, daily_goal: int = 20) -> dict[str, Any]:
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = datetime.now() - timedelta(days=7)

    touch_statuses = ["contacted", "replied", "negotiation", "won", "waiting", "interested", "client"]
    today_touches = db.scalar(
        select(func.count(func.distinct(Interaction.company_id))).where(
            Interaction.created_at >= today_start,
            Interaction.new_status.in_(touch_statuses),
        )
    ) or 0

    status_rows = db.execute(
        select(Company.lead_status, func.count(Company.id)).group_by(Company.lead_status)
    ).all()
    counts_by_status = {row[0]: row[1] for row in status_rows}

    week_rows = db.execute(
        select(Interaction.new_status, func.count(func.distinct(Interaction.company_id)))
        .where(Interaction.created_at >= week_ago, Interaction.new_status != "")
        .group_by(Interaction.new_status)
    ).all()
    week_stats = {row[0]: row[1] for row in week_rows}

    recent_rows = db.execute(
        select(Interaction, Company)
        .join(Company, Company.id == Interaction.company_id)
        .where(Interaction.new_status != "")
        .order_by(Interaction.id.desc())
        .limit(12)
    ).all()
    recent_activity = [
        {
            "id": inter.id,
            "lead_id": comp.id,
            "old_status": inter.old_status,
            "new_status": inter.new_status,
            "created_at": inter.created_at.strftime("%Y-%m-%d %H:%M:%S") if inter.created_at else "",
            "name": comp.name,
            "city": comp.city,
        }
        for inter, comp in recent_rows
    ]

    companies_total = sum(counts_by_status.values())
    orders_total = db.scalar(select(func.count(Order.id))) or 0
    new_leads = (counts_by_status.get("new", 0)) + (
        db.scalar(select(func.count(Order.id)).where(Order.status == "new")) or 0
    )
    promising_opportunities = db.scalar(
        select(func.count(Opportunity.id)).where(Opportunity.confidence >= 0.7)
    ) or 0
    companies_with_contacts = db.scalar(
        select(func.count(Company.id)).where(
            or_(Company.phone != "", Company.telegram != "", Company.whatsapp != "", Company.email != "")
        )
    ) or 0
    prepared_proposals = db.scalar(
        select(func.count(Opportunity.id)).where(Opportunity.outreach_draft != "")
    ) or 0
    replies_count = (
        counts_by_status.get("replied", 0)
        + counts_by_status.get("negotiation", 0)
        + counts_by_status.get("interested", 0)
        + (db.scalar(select(func.count(Order.id)).where(Order.status.in_(["replied", "negotiation"]))) or 0)
    )
    won_deals = (
        counts_by_status.get("won", 0)
        + counts_by_status.get("client", 0)
        + (db.scalar(select(func.count(Order.id)).where(Order.status.in_(["won", "client"]))) or 0)
    )

    by_source_rows = db.execute(
        select(Source.name, func.count(SourceRecord.id))
        .join(SourceRecord, SourceRecord.source_id == Source.id)
        .group_by(Source.name)
    ).all()
    by_service_rows = db.execute(
        select(Service.name, func.count(Opportunity.id))
        .join(Opportunity, Opportunity.service_id == Service.id)
        .group_by(Service.name)
    ).all()

    open_tasks_count = db.scalar(select(func.count(Task.id)).where(Task.status == "open")) or 0
    pending_dups_count = db.scalar(
        select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status == "pending")
    ) or 0
    unread_notifications = db.scalar(
        select(func.count(Notification.id)).where(Notification.is_read.is_(False))
    ) or 0

    return {
        "daily_goal": daily_goal,
        "today_touches": today_touches,
        "counts_by_status": counts_by_status,
        "week_stats": week_stats,
        "recent_activity": recent_activity,
        "summary": {
            "companies_total": companies_total,
            "orders_total": orders_total,
            "new_leads": new_leads,
            "opportunities_total": db.scalar(select(func.count(Opportunity.id))) or 0,
            "promising_opportunities": promising_opportunities,
            "leads_with_contacts": companies_with_contacts,
            "prepared_proposals": prepared_proposals,
            "replies_count": replies_count,
            "won_deals": won_deals,
            "open_tasks": open_tasks_count,
            "pending_duplicates": pending_dups_count,
            "unread_notifications": unread_notifications,
        },
        "analytics": {
            "by_source": [{"name": r[0], "count": r[1]} for r in by_source_rows],
            "by_service": [{"name": r[0], "count": r[1]} for r in by_service_rows],
        },
    }


def list_orders(
    db: Session,
    *,
    category: str = "all",
    status: str = "all",
    priority: str = "all",
    source_code: str = "all",
    sort_by: str = "id_desc",
    search: str = "",
) -> list[dict[str, Any]]:
    stmt = select(Order)
    if category and category != "all":
        stmt = stmt.where(Order.category == category)
    if status and status != "all":
        stmt = stmt.where(Order.status == status)
    if priority and priority != "all":
        stmt = stmt.where(Order.priority == priority)
    if source_code and source_code != "all":
        src = db.scalar(select(Source).where(Source.code == source_code))
        if src:
            stmt = stmt.where(Order.source_id == src.id)
    if search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where(or_(Order.title.ilike(like), Order.description.ilike(like)))
    rows = db.scalars(stmt.order_by(Order.id.desc())).all()
    result = []
    for o in rows:
        sc = db.scalar(select(Score).where(Score.order_id == o.id).order_by(Score.id.desc()))
        src = db.get(Source, o.source_id) if o.source_id else None
        result.append(
            {
                "id": o.id,
                "title": o.title,
                "description": o.description,
                "category": o.category,
                "budget_text": o.budget_text,
                "budget_amount": o.budget_amount,
                "currency": o.currency,
                "city": o.city,
                "client_name": o.client_name,
                "contact_info": o.contact_info,
                "external_url": o.external_url,
                "source_code": src.code if src else "",
                "source_name": src.name if src else "",
                "status": o.status,
                "priority": o.priority,
                "deadline_text": o.deadline_text,
                "is_actual": o.is_actual,
                "confidence": o.confidence,
                "technologies": json.loads(o.technologies_json or "[]"),
                "notes": o.notes,
                "tags": json.loads(o.tags_json or "[]"),
                "score": sc.total_score if sc else 0,
                "tier": sc.tier if sc else "cold",
                "score_explanation": sc.explanation if sc else "",
                "created_at": o.created_at.strftime("%Y-%m-%d %H:%M:%S") if o.created_at else "",
            }
        )
    if sort_by == "score_desc":
        result.sort(key=lambda x: x["score"], reverse=True)
    return result


def list_opportunities(
    db: Session,
    *,
    kind: str = "all",
    status: str = "all",
    priority: str = "all",
    service_code: str = "all",
    sort_by: str = "id_desc",
) -> list[dict[str, Any]]:
    stmt = select(Opportunity)
    if kind and kind != "all":
        stmt = stmt.where(Opportunity.kind == kind)
    if status and status != "all":
        stmt = stmt.where(Opportunity.status == status)
    if priority and priority != "all":
        stmt = stmt.where(Opportunity.priority == priority)
    if service_code and service_code != "all":
        srv = db.scalar(select(Service).where(Service.code == service_code))
        if srv:
            stmt = stmt.where(Opportunity.service_id == srv.id)

    opps = db.scalars(stmt.order_by(Opportunity.id.desc())).all()
    result = []
    for opp in opps:
        comp = db.get(Company, opp.company_id) if opp.company_id else None
        order = db.get(Order, opp.order_id) if opp.order_id else None
        srv = db.get(Service, opp.service_id) if opp.service_id else None
        evs = db.scalars(select(Evidence).where(Evidence.opportunity_id == opp.id)).all()
        sc = None
        if comp:
            sc = db.scalar(select(Score).where(Score.company_id == comp.id).order_by(Score.id.desc()))
        elif order:
            sc = db.scalar(select(Score).where(Score.order_id == order.id).order_by(Score.id.desc()))
        result.append(
            {
                "id": opp.id,
                "kind": opp.kind,
                "title": opp.title,
                "summary": opp.summary,
                "reasoning": opp.reasoning,
                "confidence": opp.confidence,
                "analysis_level": opp.analysis_level,
                "source_urls": json.loads(opp.source_urls_json or "[]"),
                "offer_variants": json.loads(opp.offer_variants_json or "[]"),
                "status": opp.status,
                "priority": opp.priority,
                "estimated_budget": opp.estimated_budget,
                "outreach_draft": opp.outreach_draft,
                "notes": opp.notes,
                "service_code": srv.code if srv else "",
                "service_name": srv.name if srv else "",
                "company_id": comp.id if comp else None,
                "company_name": comp.name if comp else None,
                "company_city": comp.city if comp else None,
                "company_address": comp.address if comp else "",
                "company_rating": comp.rating if comp else "",
                "company_reviews": comp.reviews if comp else "",
                "company_phone": comp.phone if comp else "",
                "company_whatsapp": comp.whatsapp if comp else "",
                "company_telegram": comp.telegram if comp else "",
                "company_vk": comp.vk if comp else "",
                "company_website": comp.website if comp else "",
                "company_has_website": comp.has_website if comp else "",
                "company_wa_status": comp.wa_status if comp else "",
                "company_primary_url": comp.primary_url if comp else "",
                "order_id": order.id if order else None,
                "order_url": order.external_url if order else None,
                "order_budget_text": order.budget_text if order else "",
                "order_contact_info": order.contact_info if order else "",
                "score": sc.total_score if sc else 0,
                "tier": sc.tier if sc else "cold",
                "score_explanation": sc.explanation if sc else "",
                "evidences": [{"code": e.code, "title": e.title, "detail": e.detail, "severity": e.severity} for e in evs],
                "created_at": opp.created_at.strftime("%Y-%m-%d %H:%M:%S") if opp.created_at else "",
            }
        )
    if sort_by == "score_desc":
        result.sort(key=lambda x: x["score"], reverse=True)
    elif sort_by == "confidence_desc":
        result.sort(key=lambda x: x["confidence"], reverse=True)
    return result


def export_companies_csv(rows: list[dict[str, Any]]) -> bytes:
    fieldnames = [
        "id",
        "city",
        "query",
        "name",
        "category",
        "rating",
        "reviews",
        "phone",
        "website",
        "has_website",
        "telegram",
        "whatsapp",
        "vk",
        "email",
        "address",
        "lead_status",
        "priority",
        "score",
        "notes",
        "yandex_url",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, delimiter=";", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")
