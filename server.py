import json
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

import db
from parser import run_scrape


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
PROFILE_DIR = str(BASE_DIR / ".chrome_profile")

app = FastAPI(title="Yandex Maps Leads CRM")
scrape_lock = threading.Lock()


class JobCreateRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=120)
    city: str = Field(default="Москва", min_length=1, max_length=80)
    limit: int = Field(default=25, ge=1, le=200)
    include_all: bool = False
    headless: bool = True
    check_whatsapp: bool = True


class LeadUpdateRequest(BaseModel):
    lead_status: Literal["new", "contacted", "waiting", "interested", "client", "rejected"] | None = None
    notes: str | None = None


class WhatsAppSettingsRequest(BaseModel):
    green_api_url: str = Field(default="https://api.green-api.com", max_length=200)
    green_id_instance: str = Field(default="", max_length=60)
    green_api_token: str = Field(default="", max_length=200)


@app.on_event("startup")
def on_startup() -> None:
    db.init_db()


def _run_job_thread(job_id: int, req: JobCreateRequest) -> None:
    saved_count = 0
    try:
        def on_urls_found(total: int) -> None:
            db.update_job(job_id, found_urls=total)

        def on_card_parsed(idx: int, card: dict[str, str] | None, kept: bool) -> None:
            nonlocal saved_count
            if card and kept:
                lead_id, current_wa = db.upsert_lead(card, job_id=job_id, query=req.query, city=req.city)
                if lead_id is not None:
                    if req.check_whatsapp and not current_wa and card.get("phone"):
                        digits = _normalize_phone_digits(card["phone"])
                        if digits:
                            try:
                                exists = _call_green_check_whatsapp(digits)
                                if exists is not None:
                                    db.update_lead_wa_status(lead_id, "yes" if exists else "no")
                            except Exception as exc:
                                print(f"    [!] Green-API check skipped: {exc}")
                    saved_count += 1
            db.update_job(job_id, processed=idx, saved_leads=saved_count)

        run_scrape(
            query=req.query,
            city=req.city,
            limit=req.limit,
            include_all=req.include_all,
            headless=req.headless,
            profile_dir=PROFILE_DIR,
            on_urls_found=on_urls_found,
            on_card_parsed=on_card_parsed,
        )
        db.update_job(job_id, status="done", finished=True)
    except Exception as exc:
        db.update_job(job_id, status="error", error=str(exc), finished=True)
    finally:
        scrape_lock.release()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/stats")
def get_stats(daily_goal: int = Query(20, ge=1, le=500)):
    return db.get_dashboard_stats(daily_goal=daily_goal)


@app.get("/api/jobs")
def get_jobs():
    return {"jobs": db.list_jobs(limit=10)}


@app.post("/api/jobs")
def start_job(req: JobCreateRequest):
    if not scrape_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Парсер уже крутит задачу, дождись окончания.")

    job_id = db.create_job(req.query.strip(), req.city.strip(), req.limit)
    thread = threading.Thread(target=_run_job_thread, args=(job_id, req), daemon=True)
    thread.start()
    return {"job_id": job_id, "status": "running"}


@app.get("/api/leads")
def get_leads(
    site_filter: str = Query("targets"),
    lead_status: str = Query("all"),
    search: str = Query(""),
):
    rows = db.list_leads(site_filter=site_filter, lead_status=lead_status, search=search)
    return {"leads": rows, "total": len(rows)}


@app.patch("/api/leads/{lead_id}")
def patch_lead(lead_id: int, req: LeadUpdateRequest):
    updated = db.update_lead_crm(lead_id, lead_status=req.lead_status, notes=req.notes)
    if not updated:
        raise HTTPException(status_code=404, detail="Лид не найден")
    return {"ok": True}


@app.delete("/api/leads/{lead_id}")
def remove_lead(lead_id: int):
    deleted = db.delete_lead(lead_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Лид не найден")
    return {"ok": True}


def _normalize_phone_digits(phone: str) -> str:
    first = (phone or "").split(";")[0]
    digits = re.sub(r"\D", "", first)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return digits if len(digits) >= 10 else ""


def _get_green_creds() -> tuple[str, str, str]:
    saved = db.get_settings(["green_api_url", "green_id_instance", "green_api_token"])
    api_url = (saved["green_api_url"] or os.getenv("GREEN_API_URL") or "https://api.green-api.com").strip().rstrip("/")
    id_instance = (saved["green_id_instance"] or os.getenv("GREEN_ID_INSTANCE") or "").strip()
    api_token = (saved["green_api_token"] or os.getenv("GREEN_API_TOKEN") or "").strip()
    return api_url, id_instance, api_token


@app.get("/api/settings/whatsapp")
def get_whatsapp_settings():
    api_url, id_instance, api_token = _get_green_creds()
    return {
        "green_api_url": api_url,
        "green_id_instance": id_instance,
        "has_token": bool(api_token),
    }


@app.post("/api/settings/whatsapp")
def save_whatsapp_settings(req: WhatsAppSettingsRequest):
    payload: dict[str, str] = {
        "green_api_url": (req.green_api_url.strip().rstrip("/") or "https://api.green-api.com"),
        "green_id_instance": req.green_id_instance.strip(),
    }
    if req.green_api_token.strip():
        payload["green_api_token"] = req.green_api_token.strip()
    db.set_settings(payload)
    return {"ok": True}


def _call_green_check_whatsapp(digits: str) -> bool | None:
    api_url, id_instance, api_token = _get_green_creds()
    if not id_instance or not api_token:
        return None
    endpoint = f"{api_url}/waInstance{id_instance}/checkWhatsapp/{api_token}"
    body = json.dumps({"phoneNumber": int(digits)}).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return bool(data.get("existsWhatsapp"))


@app.post("/api/leads/{lead_id}/check-whatsapp")
def check_lead_whatsapp(lead_id: int):
    lead = db.get_lead(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")

    digits = _normalize_phone_digits(lead.get("phone", ""))
    if not digits:
        raise HTTPException(status_code=400, detail="У лида нет корректного номера телефона")

    try:
        exists = _call_green_check_whatsapp(digits)
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="ignore")
        raise HTTPException(status_code=502, detail=f"Green-API ({exc.code}): {err_text[:180]}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка запроса к Green-API: {exc}")

    if exists is None:
        raise HTTPException(
            status_code=400,
            detail="Сначала укажи Green-API idInstance и apiTokenInstance в настройках",
        )

    wa_status = "yes" if exists else "no"
    db.update_lead_wa_status(lead_id, wa_status)
    return {"ok": True, "wa_status": wa_status, "exists_whatsapp": exists}


@app.get("/api/leads/export")
def export_csv(
    site_filter: str = Query("targets"),
    lead_status: str = Query("all"),
    search: str = Query(""),
):
    rows = db.list_leads(site_filter=site_filter, lead_status=lead_status, search=search)
    csv_bytes = db.export_leads_csv(rows)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ymaps_leads.csv"'},
    )
