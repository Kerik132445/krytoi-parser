from datetime import datetime
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.ai_client import get_ai_config
from app.analysis.analyzer import analyze_company, analyze_order
from app.api.schemas import (
    AiSettingsRequest,
    InteractionCreateRequest,
    LeadUpdateRequest,
    OpportunityUpdateRequest,
    OrderManualCreateRequest,
    OrderUpdateRequest,
    ScheduleCreateRequest,
    ScoringWeightsRequest,
    SearchJobCreateRequest,
    TaskCreateRequest,
    TaskUpdateRequest,
)
from app.core.database import get_db
from app.crm.service import (
    company_to_legacy_dict,
    list_companies,
    list_opportunities,
    list_orders,
    update_company_crm,
    update_opportunity_crm,
)
from app.deduplication.service import merge_companies, upsert_order_with_source
from app.discovery.runner import create_and_start_job, retry_job
from app.enrichment.service import enrich_company, enrich_order
from app.models.entities import (
    AnalysisResult,
    Company,
    DuplicateCandidate,
    Evidence,
    Interaction,
    Notification,
    Opportunity,
    Order,
    ScheduledSearch,
    Score,
    Service,
    Setting,
    Source,
    SourceRecord,
    Task,
)
from app.outreach.generator import generate_outreach_message, prepare_outreach_package
from app.outreach.playbooks import detect_niche_code, list_playbooks_meta
from app.scheduler.manager import sync_scheduler_jobs
from app.scoring.scorer import get_scoring_weights, save_scoring_weights, score_company, score_order

router = APIRouter(prefix="/api", tags=["platform"])


@router.post("/search-jobs")
def create_search_job(req: SearchJobCreateRequest):
    if req.kind == "business" and not req.query.strip():
        raise HTTPException(status_code=400, detail="Укажи нишу или поисковый запрос")
    try:
        job = create_and_start_job(
            kind=req.kind,
            source_code=req.source_code,
            query=req.query,
            city=req.city,
            category=req.category,
            limit=req.limit,
            filters={
                "include_all": req.include_all,
                "headless": req.headless,
                "check_whatsapp": req.check_whatsapp,
                "require_contacts": req.require_contacts,
                "enrich_website": req.enrich_website,
                "use_ai": req.use_ai,
                "site_filter": req.site_filter,
                "feed_url": req.feed_url,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"job_id": job.id, "status": job.status}


@router.post("/search-jobs/{job_id}/retry")
def retry_search_job(job_id: int):
    try:
        job = retry_job(job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"job_id": job.id, "status": job.status}


@router.get("/companies")
def get_companies(
    site_filter: str = Query("all"),
    lead_status: str = Query("all"),
    priority: str = Query("all"),
    source_code: str = Query("all"),
    service_code: str = Query("all"),
    sort_by: str = Query("id_desc"),
    search: str = Query(""),
    city: str = Query(""),
    db: Session = Depends(get_db),
):
    rows = list_companies(
        db,
        site_filter=site_filter,
        lead_status=lead_status,
        priority=priority,
        source_code=source_code,
        service_code=service_code,
        sort_by=sort_by,
        search=search,
        city=city,
    )
    return {"companies": rows, "total": len(rows)}


@router.get("/companies/{company_id}")
def get_company_detail(company_id: int, db: Session = Depends(get_db)):
    comp = db.get(Company, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Компания не найдена")
    data = company_to_legacy_dict(db, comp)
    opps = db.scalars(select(Opportunity).where(Opportunity.company_id == comp.id)).all()
    evs = db.scalars(select(Evidence).where(Evidence.company_id == comp.id)).all()
    recs = db.scalars(select(SourceRecord).where(SourceRecord.company_id == comp.id)).all()
    latest_wa = db.scalar(select(AnalysisResult).where(AnalysisResult.company_id == comp.id).order_by(AnalysisResult.id.desc()))
    inters = db.scalars(select(Interaction).where(Interaction.company_id == comp.id).order_by(Interaction.id.desc()).limit(15)).all()
    tasks = db.scalars(select(Task).where(Task.company_id == comp.id).order_by(Task.id.desc())).all()
    data["opportunities"] = [
        {
            "id": o.id,
            "title": o.title,
            "status": o.status,
            "priority": o.priority,
            "confidence": o.confidence,
            "analysis_level": o.analysis_level,
            "reasoning": o.reasoning,
            "summary": o.summary,
        }
        for o in opps
    ]
    data["evidences"] = [{"code": e.code, "title": e.title, "detail": e.detail, "severity": e.severity} for e in evs]
    data["sources"] = [{"external_url": r.external_url, "fetched_at": str(r.fetched_at)} for r in recs]
    data["website_analysis"] = (
        {
            "http_status": latest_wa.http_status,
            "has_https": latest_wa.has_https,
            "is_mobile_friendly": latest_wa.is_mobile_friendly,
            "has_contacts": latest_wa.has_contacts,
            "has_form": latest_wa.has_form,
            "has_services_page": latest_wa.has_services_page,
            "has_booking": latest_wa.has_booking,
            "response_time_ms": latest_wa.response_time_ms,
            "detected_tech": latest_wa.detected_tech,
            "summary": latest_wa.summary,
        }
        if latest_wa
        else None
    )
    data["interactions"] = [
        {"kind": i.kind, "channel": i.channel, "old_status": i.old_status, "new_status": i.new_status, "content": i.content, "created_at": str(i.created_at)}
        for i in inters
    ]
    data["tasks"] = [{"id": t.id, "title": t.title, "status": t.status} for t in tasks]
    return data


@router.patch("/companies/{company_id}")
def patch_company(company_id: int, req: LeadUpdateRequest, db: Session = Depends(get_db)):
    updated = update_company_crm(
        db,
        company_id,
        lead_status=req.lead_status,
        priority=req.priority,
        notes=req.notes,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Компания не найдена")
    db.commit()
    return {"ok": True}


@router.get("/outreach/playbooks")
def get_outreach_playbooks():
    return {"playbooks": list_playbooks_meta()}


@router.post("/companies/{company_id}/outreach")
def build_company_outreach(
    company_id: int,
    niche: str = Query("auto"),
    db: Session = Depends(get_db),
):
    comp = db.get(Company, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Компания не найдена")
    detected = detect_niche_code(f"{comp.category} {comp.query} {comp.name}")
    text = generate_outreach_message(db=db, company=comp, template_kind=niche)
    return {"text": text, "detected_niche": detected}


@router.post("/companies/{company_id}/analyze")
def run_company_analysis(
    company_id: int,
    use_ai: bool = Query(False),
    db: Session = Depends(get_db),
):
    comp = db.get(Company, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Компания не найдена")
    analysis, _ = enrich_company(db, comp, force=True)
    opps = analyze_company(db, comp, analysis=analysis, use_ai=use_ai)
    sc = score_company(db, comp)
    db.commit()
    return {
        "ok": True,
        "score": sc.total_score,
        "tier": sc.tier,
        "score_explanation": sc.explanation,
        "opportunities_created": len(opps),
        "analysis_summary": analysis.summary if analysis else "Нет сайта для HTTP-проверки",
    }


@router.get("/orders")
def get_orders(
    category: str = Query("all"),
    status: str = Query("all"),
    priority: str = Query("all"),
    source_code: str = Query("all"),
    sort_by: str = Query("id_desc"),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    rows = list_orders(
        db,
        category=category,
        status=status,
        priority=priority,
        source_code=source_code,
        sort_by=sort_by,
        search=search,
    )
    return {"orders": rows, "total": len(rows)}


@router.get("/orders/{order_id}")
def get_order_detail(order_id: int, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    sc = db.scalar(select(Score).where(Score.order_id == order.id).order_by(Score.id.desc()))
    opps = db.scalars(select(Opportunity).where(Opportunity.order_id == order.id)).all()
    evs = db.scalars(select(Evidence).where(Evidence.order_id == order.id)).all()
    return {
        "id": order.id,
        "title": order.title,
        "description": order.description,
        "category": order.category,
        "budget_text": order.budget_text,
        "budget_amount": order.budget_amount,
        "deadline_text": order.deadline_text,
        "is_actual": order.is_actual,
        "technologies": json.loads(order.technologies_json or "[]"),
        "contact_info": order.contact_info,
        "external_url": order.external_url,
        "status": order.status,
        "priority": order.priority,
        "notes": order.notes,
        "score": sc.total_score if sc else 0,
        "tier": sc.tier if sc else "cold",
        "score_explanation": sc.explanation if sc else "",
        "opportunities": [
            {"id": o.id, "title": o.title, "reasoning": o.reasoning, "outreach_draft": o.outreach_draft}
            for o in opps
        ],
        "evidences": [{"code": e.code, "title": e.title, "detail": e.detail} for e in evs],
    }


@router.post("/orders/{order_id}/analyze")
def run_order_analysis(order_id: int, use_ai: bool = Query(False), db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    enrich_order(db, order, force=True)
    opp = analyze_order(db, order, use_ai=use_ai)
    sc = score_order(db, order)
    db.commit()
    return {"ok": True, "score": sc.total_score, "tier": sc.tier, "explanation": sc.explanation, "opportunity_id": opp.id}


@router.post("/orders")
def create_manual_order(req: OrderManualCreateRequest, db: Session = Depends(get_db)):
    order, created = upsert_order_with_source(db, req.model_dump(), source_code="manual")
    enrich_order(db, order, force=True)
    analyze_order(db, order)
    score_order(db, order)
    db.commit()
    return {"ok": True, "order_id": order.id, "created": created}


@router.patch("/orders/{order_id}")
def update_order(order_id: int, req: OrderUpdateRequest, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    old_status = order.status
    if req.status is not None:
        order.status = req.status
    if req.priority is not None:
        order.priority = req.priority
    if req.notes is not None:
        order.notes = req.notes
    order.updated_at = datetime.now()
    if req.status is not None and req.status != old_status:
        db.add(
            Interaction(
                order_id=order.id,
                channel="crm",
                kind="status_change",
                old_status=old_status,
                new_status=req.status,
            )
        )
        for opp in db.scalars(select(Opportunity).where(Opportunity.order_id == order.id)).all():
            opp.status = req.status
            opp.updated_at = datetime.now()
    db.commit()
    return {"ok": True}


@router.delete("/orders/{order_id}")
def delete_order(order_id: int, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    db.delete(order)
    db.commit()
    return {"ok": True}


@router.get("/opportunities")
def get_opportunities(
    kind: str = Query("all"),
    status: str = Query("all"),
    priority: str = Query("all"),
    service_code: str = Query("all"),
    sort_by: str = Query("id_desc"),
    db: Session = Depends(get_db),
):
    rows = list_opportunities(
        db,
        kind=kind,
        status=status,
        priority=priority,
        service_code=service_code,
        sort_by=sort_by,
    )
    return {"opportunities": rows, "total": len(rows)}


@router.patch("/opportunities/{opp_id}")
def update_opportunity(opp_id: int, req: OpportunityUpdateRequest, db: Session = Depends(get_db)):
    updated = update_opportunity_crm(
        db,
        opp_id,
        status=req.status,
        priority=req.priority,
        notes=req.notes,
        outreach_draft=req.outreach_draft,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Возможность не найдена")
    db.commit()
    return {"ok": True}


@router.post("/opportunities/{opp_id}/outreach")
def build_opportunity_outreach(
    opp_id: int,
    template_kind: str = Query("auto"),
    db: Session = Depends(get_db),
):
    opp = db.get(Opportunity, opp_id)
    if not opp:
        raise HTTPException(status_code=404, detail="Возможность не найдена")
    pkg = prepare_outreach_package(db, opp, template_kind=template_kind)
    db.commit()
    return {"text": pkg["draft"], **pkg}


@router.get("/crm/tasks")
def get_tasks(status: str = Query("all"), db: Session = Depends(get_db)):
    stmt = select(Task)
    if status != "all":
        stmt = stmt.where(Task.status == status)
    rows = db.scalars(stmt.order_by(Task.id.desc())).all()
    return {
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "status": t.status,
                "company_id": t.company_id,
                "order_id": t.order_id,
                "opportunity_id": t.opportunity_id,
                "created_at": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else "",
            }
            for t in rows
        ]
    }


@router.post("/crm/tasks")
def create_task(req: TaskCreateRequest, db: Session = Depends(get_db)):
    task = Task(
        title=req.title.strip(),
        description=req.description.strip(),
        company_id=req.company_id,
        order_id=req.order_id,
        opportunity_id=req.opportunity_id,
    )
    db.add(task)
    db.commit()
    return {"ok": True, "id": task.id}


@router.patch("/crm/tasks/{task_id}")
def update_task(task_id: int, req: TaskUpdateRequest, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    if req.status is not None:
        task.status = req.status
        if req.status == "done":
            task.completed_at = datetime.now()
    if req.title is not None:
        task.title = req.title.strip()
    db.commit()
    return {"ok": True}


@router.delete("/crm/tasks/{task_id}")
def delete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    db.delete(task)
    db.commit()
    return {"ok": True}


@router.get("/crm/interactions")
def get_interactions(limit: int = Query(30, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.scalars(select(Interaction).order_by(Interaction.id.desc()).limit(limit)).all()
    return {
        "interactions": [
            {
                "id": i.id,
                "company_id": i.company_id,
                "order_id": i.order_id,
                "opportunity_id": i.opportunity_id,
                "channel": i.channel,
                "kind": i.kind,
                "old_status": i.old_status,
                "new_status": i.new_status,
                "content": i.content,
                "created_at": i.created_at.strftime("%Y-%m-%d %H:%M") if i.created_at else "",
            }
            for i in rows
        ]
    }


@router.post("/crm/interactions")
def create_interaction(req: InteractionCreateRequest, db: Session = Depends(get_db)):
    inter = Interaction(
        company_id=req.company_id,
        order_id=req.order_id,
        opportunity_id=req.opportunity_id,
        channel=req.channel,
        kind=req.kind,
        content=req.content.strip(),
    )
    db.add(inter)
    db.commit()
    return {"ok": True, "id": inter.id}


@router.get("/duplicates")
def get_duplicates(db: Session = Depends(get_db)):
    pairs = db.scalars(
        select(DuplicateCandidate).where(DuplicateCandidate.status == "pending").order_by(DuplicateCandidate.id.desc())
    ).all()
    result = []
    for p in pairs:
        a = db.get(Company, p.company_a_id)
        b = db.get(Company, p.company_b_id)
        if not a or not b:
            continue
        result.append(
            {
                "id": p.id,
                "similarity": p.similarity,
                "reason": p.reason,
                "company_a": {"id": a.id, "name": a.name, "city": a.city, "phone": a.phone, "address": a.address},
                "company_b": {"id": b.id, "name": b.name, "city": b.city, "phone": b.phone, "address": b.address},
            }
        )
    return {"duplicates": result}


@router.post("/duplicates/{cand_id}/merge")
def resolve_duplicate_merge(cand_id: int, db: Session = Depends(get_db)):
    cand = db.get(DuplicateCandidate, cand_id)
    if not cand:
        raise HTTPException(status_code=404, detail="Кандидат не найден")
    merge_companies(db, cand.company_a_id, cand.company_b_id)
    db.commit()
    return {"ok": True}


@router.post("/duplicates/{cand_id}/dismiss")
def resolve_duplicate_dismiss(cand_id: int, db: Session = Depends(get_db)):
    cand = db.get(DuplicateCandidate, cand_id)
    if not cand:
        raise HTTPException(status_code=404, detail="Кандидат не найден")
    cand.status = "dismissed"
    db.commit()
    return {"ok": True}


@router.get("/sources")
def get_sources(db: Session = Depends(get_db)):
    rows = db.scalars(select(Source).order_by(Source.id.asc())).all()
    return {
        "sources": [
            {
                "id": s.id,
                "code": s.code,
                "name": s.name,
                "kind": s.kind,
                "base_url": s.base_url,
                "enabled": s.enabled,
                "rate_limit_sec": s.rate_limit_sec,
            }
            for s in rows
        ]
    }


@router.get("/services")
def get_services(db: Session = Depends(get_db)):
    rows = db.scalars(select(Service).order_by(Service.id.asc())).all()
    return {
        "services": [
            {"id": s.id, "code": s.code, "name": s.name, "category": s.category, "description": s.description}
            for s in rows
        ]
    }


@router.get("/scheduler")
def get_scheduled_searches(db: Session = Depends(get_db)):
    rows = db.scalars(select(ScheduledSearch).order_by(ScheduledSearch.id.desc())).all()
    return {
        "schedules": [
            {
                "id": s.id,
                "name": s.name,
                "task_kind": s.task_kind,
                "kind": s.kind,
                "source_code": s.source_code,
                "query": s.query,
                "city": s.city,
                "category": s.category,
                "target_limit": s.target_limit,
                "interval_minutes": s.interval_minutes,
                "enabled": s.enabled,
                "last_run_at": s.last_run_at.strftime("%Y-%m-%d %H:%M") if s.last_run_at else "",
            }
            for s in rows
        ]
    }


@router.post("/scheduler")
def create_scheduled_search(req: ScheduleCreateRequest, db: Session = Depends(get_db)):
    item = ScheduledSearch(
        name=req.name.strip(),
        task_kind=req.task_kind,
        kind=req.kind,
        source_code=req.source_code,
        query=req.query.strip(),
        city=req.city.strip(),
        category=req.category.strip(),
        target_limit=req.target_limit,
        interval_minutes=req.interval_minutes,
        filters_json=json.dumps({"feed_url": req.feed_url} if req.feed_url else {}, ensure_ascii=False),
        enabled=True,
    )
    db.add(item)
    db.commit()
    sync_scheduler_jobs()
    return {"ok": True, "id": item.id}


@router.patch("/scheduler/{sched_id}/toggle")
def toggle_scheduled_search(sched_id: int, db: Session = Depends(get_db)):
    item = db.get(ScheduledSearch, sched_id)
    if not item:
        raise HTTPException(status_code=404, detail="Расписание не найдено")
    item.enabled = not item.enabled
    db.commit()
    sync_scheduler_jobs()
    return {"ok": True, "enabled": item.enabled}


@router.delete("/scheduler/{sched_id}")
def delete_scheduled_search(sched_id: int, db: Session = Depends(get_db)):
    item = db.get(ScheduledSearch, sched_id)
    if not item:
        raise HTTPException(status_code=404, detail="Расписание не найдено")
    db.delete(item)
    db.commit()
    sync_scheduler_jobs()
    return {"ok": True}


@router.get("/settings/scoring")
def get_scoring_settings(db: Session = Depends(get_db)):
    return get_scoring_weights(db)


@router.post("/settings/scoring")
def update_scoring_settings(req: ScoringWeightsRequest, db: Session = Depends(get_db)):
    saved = save_scoring_weights(db, req.model_dump())
    db.commit()
    return saved


@router.get("/settings/ai")
def get_ai_settings(db: Session = Depends(get_db)):
    cfg = get_ai_config(db)
    return {
        "ai_api_url": cfg["api_url"],
        "ai_model": cfg["model"],
        "ai_daily_limit": cfg["daily_limit"],
        "usage_count": cfg["usage_count"],
        "has_api_key": bool(cfg["api_key"]),
    }


@router.post("/settings/ai")
def save_ai_settings(req: AiSettingsRequest, db: Session = Depends(get_db)):
    payload = {
        "ai_api_url": req.ai_api_url.strip().rstrip("/") or "https://api.openai.com/v1",
        "ai_model": req.ai_model.strip() or "gpt-4o-mini",
        "ai_daily_limit": str(req.ai_daily_limit),
    }
    if req.ai_api_key.strip():
        payload["ai_api_key"] = req.ai_api_key.strip()
    for k, v in payload.items():
        row = db.get(Setting, k)
        if row:
            row.value = v
        else:
            db.add(Setting(key=k, value=v))
    db.commit()
    return {"ok": True}


@router.get("/notifications")
def get_notifications(db: Session = Depends(get_db)):
    rows = db.scalars(select(Notification).order_by(Notification.id.desc()).limit(20)).all()
    return {
        "notifications": [
            {
                "id": n.id,
                "title": n.title,
                "message": n.message,
                "opportunity_id": n.opportunity_id,
                "is_read": n.is_read,
                "created_at": n.created_at.strftime("%Y-%m-%d %H:%M") if n.created_at else "",
            }
            for n in rows
        ]
    }


@router.post("/notifications/read-all")
def mark_all_notifications_read(db: Session = Depends(get_db)):
    rows = db.scalars(select(Notification).where(Notification.is_read.is_(False))).all()
    for n in rows:
        n.is_read = True
    db.commit()
    return {"ok": True}
