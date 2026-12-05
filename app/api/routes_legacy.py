from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import JobCreateRequest, LeadUpdateRequest, WhatsAppSettingsRequest
from app.core.database import get_db
from app.crm.service import (
    delete_company_with_blacklist,
    export_companies_csv,
    get_dashboard_stats,
    list_companies,
    update_company_crm,
)
from app.discovery.runner import create_and_start_job
from app.enrichment.whatsapp import check_whatsapp_exists, get_green_credentials
from app.models.entities import Company, SearchJob, Setting

router = APIRouter(prefix="/api", tags=["legacy"])


@router.get("/stats")
def get_stats(
    daily_goal: int = Query(20, ge=1, le=500),
    db: Session = Depends(get_db),
):
    return get_dashboard_stats(db, daily_goal=daily_goal)


@router.get("/jobs")
def get_jobs(db: Session = Depends(get_db)):
    rows = db.scalars(select(SearchJob).order_by(SearchJob.id.desc()).limit(15)).all()
    jobs = [
        {
            "id": j.id,
            "kind": j.kind,
            "source_code": j.source_code,
            "query": j.query,
            "city": j.city,
            "category": j.category,
            "target_limit": j.target_limit,
            "status": j.status,
            "stage": j.stage,
            "found_urls": j.found_urls,
            "processed": j.processed,
            "saved_leads": j.saved_leads,
            "duplicate_count": j.duplicate_count,
            "error": j.error,
            "created_at": j.created_at.strftime("%Y-%m-%d %H:%M:%S") if j.created_at else "",
            "finished_at": j.finished_at.strftime("%Y-%m-%d %H:%M:%S") if j.finished_at else "",
        }
        for j in rows
    ]
    return {"jobs": jobs}


@router.post("/jobs")
def start_job(req: JobCreateRequest):
    try:
        job = create_and_start_job(
            kind="business",
            source_code="yandex_maps",
            query=req.query,
            city=req.city,
            limit=req.limit,
            filters={
                "include_all": req.include_all,
                "headless": req.headless,
                "check_whatsapp": req.check_whatsapp,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"job_id": job.id, "status": job.status}


@router.get("/leads")
def get_leads(
    site_filter: str = Query("targets"),
    lead_status: str = Query("all"),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    rows = list_companies(db, site_filter=site_filter, lead_status=lead_status, search=search)
    return {"leads": rows, "total": len(rows)}


@router.get("/leads/export")
def export_csv(
    site_filter: str = Query("targets"),
    lead_status: str = Query("all"),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    rows = list_companies(db, site_filter=site_filter, lead_status=lead_status, search=search)
    csv_bytes = export_companies_csv(rows)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ymaps_leads.csv"'},
    )


@router.patch("/leads/{lead_id}")
def patch_lead(lead_id: int, req: LeadUpdateRequest, db: Session = Depends(get_db)):
    updated = update_company_crm(db, lead_id, lead_status=req.lead_status, notes=req.notes)
    if not updated:
        raise HTTPException(status_code=404, detail="Лид не найден")
    db.commit()
    return {"ok": True}


@router.delete("/leads/{lead_id}")
def remove_lead(lead_id: int, db: Session = Depends(get_db)):
    deleted = delete_company_with_blacklist(db, lead_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Лид не найден")
    db.commit()
    return {"ok": True}


@router.get("/settings/whatsapp")
def get_whatsapp_settings(db: Session = Depends(get_db)):
    api_url, id_instance, api_token = get_green_credentials(db)
    return {
        "green_api_url": api_url,
        "green_id_instance": id_instance,
        "has_token": bool(api_token),
    }


@router.post("/settings/whatsapp")
def save_whatsapp_settings(req: WhatsAppSettingsRequest, db: Session = Depends(get_db)):
    payload = {
        "green_api_url": (req.green_api_url.strip().rstrip("/") or "https://api.green-api.com"),
        "green_id_instance": req.green_id_instance.strip(),
    }
    if req.green_api_token.strip():
        payload["green_api_token"] = req.green_api_token.strip()
    for k, v in payload.items():
        row = db.get(Setting, k)
        if row:
            row.value = v
        else:
            db.add(Setting(key=k, value=v))
    db.commit()
    return {"ok": True}


@router.post("/leads/{lead_id}/check-whatsapp")
def check_lead_whatsapp(lead_id: int, db: Session = Depends(get_db)):
    comp = db.get(Company, lead_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Лид не найден")
    if not comp.phone:
        raise HTTPException(status_code=400, detail="У лида нет корректного номера телефона")

    try:
        exists = check_whatsapp_exists(db, comp.phone)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка Green-API: {exc}")

    if exists is None:
        raise HTTPException(
            status_code=400,
            detail="Сначала укажи Green-API idInstance и apiTokenInstance в настройках",
        )

    comp.wa_status = "yes" if exists else "no"
    db.commit()
    return {"ok": True, "wa_status": comp.wa_status, "exists_whatsapp": exists}
