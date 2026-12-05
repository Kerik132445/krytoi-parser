import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.http_client import request_with_retry
from app.core.logging import get_logger
from app.deduplication.normalizer import normalize_phone
from app.models.entities import Setting

logger = get_logger("enrichment.whatsapp")


def get_green_credentials(db: Session) -> tuple[str, str, str]:
    rows = {
        r.key: r.value
        for r in db.scalars(
            select(Setting).where(
                Setting.key.in_(["green_api_url", "green_id_instance", "green_api_token"])
            )
        ).all()
    }
    api_url = (rows.get("green_api_url") or os.getenv("GREEN_API_URL") or "https://api.green-api.com").strip().rstrip("/")
    id_instance = (rows.get("green_id_instance") or os.getenv("GREEN_ID_INSTANCE") or "").strip()
    api_token = (rows.get("green_api_token") or os.getenv("GREEN_API_TOKEN") or "").strip()
    return api_url, id_instance, api_token


def check_whatsapp_exists(db: Session, phone: str) -> bool | None:
    digits = normalize_phone(phone)
    if not digits:
        return None
    api_url, id_instance, api_token = get_green_credentials(db)
    if not id_instance or not api_token:
        return None

    endpoint = f"{api_url}/waInstance{id_instance}/checkWhatsapp/{api_token}"
    resp = request_with_retry(
        "POST",
        endpoint,
        json_body={"phoneNumber": int(digits)},
        timeout=15.0,
        max_retries=2,
        rate_limit=False,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Green-API ({resp.status_code}): {resp.text[:180]}")
    data = resp.json()
    return bool(data.get("existsWhatsapp"))
