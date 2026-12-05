from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import JobCreateRequest, LeadUpdateRequest, SendWhatsAppRequest, WhatsAppSettingsRequest
from app.core.database import get_db
from app.crm.service import (
    delete_company_with_blacklist,
    export_companies_csv,
    get_dashboard_stats,
    list_companies,
    update_company_crm,
)
from app.discovery.runner import create_and_start_job
from app.enrichment.whatsapp import (
    check_whatsapp_exists,
    fetch_last_incoming_whatsapp,
    fetch_last_outgoing_whatsapp,
    get_green_credentials,
    send_whatsapp_message,
)
from app.enrichment.wa_web import (
    check_wa_number_web,
    is_wa_profile_ready,
    open_wa_login,
    send_wa_message_web,
    sync_wa_chats_web,
)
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


def _get_wa_mode(db: Session) -> str:
    row = db.get(Setting, "wa_mode")
    if row and row.value in ("web", "green_api"):
        return row.value
    return "web" if is_wa_profile_ready() else "green_api"


@router.get("/settings/whatsapp")
def get_whatsapp_settings(db: Session = Depends(get_db)):
    api_url, id_instance, api_token = get_green_credentials(db)
    return {
        "wa_mode": _get_wa_mode(db),
        "web_ready": is_wa_profile_ready(),
        "green_api_url": api_url,
        "green_id_instance": id_instance,
        "has_token": bool(api_token),
    }


@router.post("/whatsapp/web-login")
def whatsapp_web_login(db: Session = Depends(get_db)):
    try:
        logged_in = open_wa_login(timeout_sec=120)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not logged_in:
        raise HTTPException(status_code=408, detail="Время ожидания QR-кода истекло, попробуй ещё раз")

    row = db.get(Setting, "wa_mode")
    if row:
        row.value = "web"
    else:
        db.add(Setting(key="wa_mode", value="web"))
    db.commit()
    return {"ok": True, "logged_in": True, "wa_mode": "web"}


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

    mode = _get_wa_mode(db)
    if mode == "web":
        try:
            exists = check_wa_number_web(comp.phone)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"WhatsApp Web: {exc}")
    else:
        try:
            exists = check_whatsapp_exists(db, comp.phone)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Ошибка Green-API: {exc}")

        if exists is None:
            raise HTTPException(
                status_code=400,
                detail="Подключи WhatsApp Web по QR или укажи Green-API в настройках",
            )

    comp.wa_status = "yes" if exists else "no"
    db.commit()
    return {"ok": True, "wa_status": comp.wa_status, "exists_whatsapp": exists}


@router.post("/leads/{lead_id}/send-whatsapp")
def send_lead_whatsapp(lead_id: int, req: SendWhatsAppRequest, db: Session = Depends(get_db)):
    comp = db.get(Company, lead_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Лид не найден")
    if not comp.phone:
        raise HTTPException(status_code=400, detail="У лида нет номера телефона")

    mode = _get_wa_mode(db)
    msg_id = ""
    if mode == "web":
        try:
            send_wa_message_web(comp.phone, req.message)
        except ValueError as exc:
            if "нет в WhatsApp" in str(exc):
                comp.wa_status = "no"
                db.commit()
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"WhatsApp Web: {exc}")
    else:
        try:
            res = send_whatsapp_message(db, comp.phone, req.message)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Ошибка отправки через Green-API: {exc}")

        if res is None:
            raise HTTPException(
                status_code=400,
                detail="Подключи WhatsApp Web по QR или укажи Green-API в настройках",
            )
        msg_id = res.get("idMessage", "")

    comp.wa_status = "yes"
    update_company_crm(db, lead_id, lead_status="contacted")
    db.commit()
    return {"ok": True, "id_message": msg_id, "lead_status": "contacted"}


@router.post("/whatsapp/sync-replies")
def sync_whatsapp_replies(
    minutes: int = Query(1440, ge=5, le=10080),
    db: Session = Depends(get_db),
):
    mode = _get_wa_mode(db)
    updated: list[dict] = []
    read_updated: list[dict] = []

    if mode == "web":
        if not is_wa_profile_ready():
            return {"ok": False, "configured": False, "updated": [], "read_updated": []}

        comps = db.scalars(
            select(Company).where(
                Company.lead_status.in_(["contacted", "waiting"]),
                Company.phone_norm != "",
            ).order_by(Company.updated_at.desc())
        ).all()
        targets = [(c.id, c.phone_norm) for c in comps]
        if not targets:
            return {"ok": True, "configured": True, "updated": [], "read_updated": []}

        try:
            statuses = sync_wa_chats_web(targets)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"WhatsApp Web: {exc}")

        comp_map = {c.id: c for c in comps}
        for comp_id, info in statuses.items():
            comp = comp_map.get(comp_id)
            if not comp:
                continue
            reply_text = info.get("reply", "")
            if reply_text:
                reply_tag = f"[Ответ WA]: {reply_text}"
                notes_changed = reply_tag not in (comp.notes or "")
                new_notes = f"{comp.notes}\n{reply_tag}".strip() if (comp.notes and notes_changed) else (reply_tag if notes_changed else comp.notes)
                comp.wa_status = "yes"
                update_company_crm(db, comp.id, lead_status="interested", notes=new_notes if notes_changed else None)
                updated.append({"id": comp.id, "name": comp.name, "new_status": "interested"})
            elif info.get("read") and comp.lead_status == "contacted":
                comp.wa_status = "yes"
                update_company_crm(db, comp.id, lead_status="waiting")
                read_updated.append({"id": comp.id, "name": comp.name, "new_status": "waiting"})

        if updated or read_updated:
            db.commit()
        return {"ok": True, "configured": True, "updated": updated, "read_updated": read_updated}

    try:
        incoming_by_phone = fetch_last_incoming_whatsapp(db, minutes=minutes)
        outgoing_by_phone = fetch_last_outgoing_whatsapp(db, minutes=minutes)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка синхронизации с Green-API: {exc}")

    if incoming_by_phone is None:
        return {"ok": False, "configured": False, "updated": [], "read_updated": []}

    updated: list[dict] = []
    read_updated: list[dict] = []
    replied_ids: set[int] = set()

    if incoming_by_phone:
        companies = db.scalars(
            select(Company).where(Company.phone_norm.in_(list(incoming_by_phone.keys())))
        ).all()
        for comp in companies:
            reply_text = incoming_by_phone.get(comp.phone_norm, "")
            if not reply_text:
                continue
            reply_tag = f"[Ответ WA]: {reply_text}"
            notes_changed = reply_tag not in (comp.notes or "")
            new_notes = f"{comp.notes}\n{reply_tag}".strip() if (comp.notes and notes_changed) else (reply_tag if notes_changed else comp.notes)
            new_status = "interested" if comp.lead_status in ("contacted", "waiting") else None
            if new_status or notes_changed:
                comp.wa_status = "yes"
                update_company_crm(db, comp.id, lead_status=new_status, notes=new_notes if notes_changed else None)
                updated.append({"id": comp.id, "name": comp.name, "new_status": new_status or comp.lead_status})
                replied_ids.add(comp.id)

    if outgoing_by_phone:
        read_phones = [p for p, st in outgoing_by_phone.items() if st == "read"]
        if read_phones:
            contacted_comps = db.scalars(
                select(Company).where(
                    Company.phone_norm.in_(read_phones),
                    Company.lead_status == "contacted",
                )
            ).all()
            for comp in contacted_comps:
                if comp.id in replied_ids:
                    continue
                comp.wa_status = "yes"
                update_company_crm(db, comp.id, lead_status="waiting")
                read_updated.append({"id": comp.id, "name": comp.name, "new_status": "waiting"})

    if updated or read_updated:
        db.commit()

    return {"ok": True, "configured": True, "updated": updated, "read_updated": read_updated}
