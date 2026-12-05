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
    mode_row = db.get(Setting, "wa_mode")
    if mode_row and mode_row.value == "web":
        from app.enrichment.wa_web import check_wa_number_web, is_wa_profile_ready

        if not is_wa_profile_ready():
            return None
        return check_wa_number_web(phone)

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


def send_whatsapp_message(db: Session, phone: str, message: str) -> dict | None:
    digits = normalize_phone(phone)
    if not digits:
        raise ValueError("Некорректный номер телефона")
    api_url, id_instance, api_token = get_green_credentials(db)
    if not id_instance or not api_token:
        return None

    endpoint = f"{api_url}/waInstance{id_instance}/sendMessage/{api_token}"
    resp = request_with_retry(
        "POST",
        endpoint,
        json_body={"chatId": f"{digits}@c.us", "message": message.strip()},
        timeout=15.0,
        max_retries=1,
        rate_limit=False,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Green-API ({resp.status_code}): {resp.text[:180]}")
    return resp.json()


def fetch_last_incoming_whatsapp(db: Session, minutes: int = 1440) -> dict[str, str] | None:
    api_url, id_instance, api_token = get_green_credentials(db)
    if not id_instance or not api_token:
        return None

    endpoint = f"{api_url}/waInstance{id_instance}/lastIncomingMessages/{api_token}?minutes={minutes}"
    resp = request_with_retry(
        "GET",
        endpoint,
        timeout=15.0,
        max_retries=1,
        rate_limit=False,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Green-API ({resp.status_code}): {resp.text[:180]}")

    messages = resp.json()
    incoming_by_phone: dict[str, str] = {}
    if isinstance(messages, list):
        for msg in sorted(messages, key=lambda m: m.get("timestamp", 0)):
            chat_id = str(msg.get("chatId") or msg.get("senderId") or "")
            if not chat_id.endswith("@c.us"):
                continue
            phone_n = normalize_phone(chat_id.split("@")[0])
            text = str(msg.get("textMessage") or msg.get("caption") or "[медиа/сообщение]").strip()
            if phone_n and text:
                incoming_by_phone[phone_n] = text[:400]
    return incoming_by_phone


def fetch_last_outgoing_whatsapp(db: Session, minutes: int = 1440) -> dict[str, str] | None:
    api_url, id_instance, api_token = get_green_credentials(db)
    if not id_instance or not api_token:
        return None

    endpoint = f"{api_url}/waInstance{id_instance}/lastOutgoingMessages/{api_token}?minutes={minutes}"
    resp = request_with_retry(
        "GET",
        endpoint,
        timeout=15.0,
        max_retries=1,
        rate_limit=False,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Green-API ({resp.status_code}): {resp.text[:180]}")

    messages = resp.json()
    outgoing_by_phone: dict[str, str] = {}
    if isinstance(messages, list):
        for msg in sorted(messages, key=lambda m: m.get("timestamp", 0)):
            chat_id = str(msg.get("chatId") or "")
            if not chat_id.endswith("@c.us"):
                continue
            phone_n = normalize_phone(chat_id.split("@")[0])
            status_msg = str(msg.get("statusMessage") or "").strip()
            if phone_n and status_msg:
                outgoing_by_phone[phone_n] = status_msg
    return outgoing_by_phone
