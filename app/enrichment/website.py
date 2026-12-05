from datetime import datetime
import json
import re
import time
from typing import Any

from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.http_client import request_with_retry
from app.core.logging import get_logger
from app.models.entities import AnalysisResult, Company

logger = get_logger("enrichment.website")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
TG_RE = re.compile(r"https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_]+", re.I)
VK_RE = re.compile(r"https?://(?:vk\.com|vk\.ru)/[A-Za-z0-9_.]+", re.I)
WA_RE = re.compile(r"https?://(?:wa\.me|api\.whatsapp\.com)/[^\s\"'<>]+", re.I)

_WEBSITE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
CACHE_TTL_SEC = 1800.0


def detect_tech_from_html(html: str) -> str:
    low = html.lower()
    if "tilda" in low or "tildacdn" in low:
        return "Tilda"
    if "bitrix" in low:
        return "1C-Bitrix"
    if "wp-content" in low or "wordpress" in low:
        return "WordPress"
    if "wix.com" in low or "wixstatic" in low:
        return "Wix"
    if "opencart" in low:
        return "OpenCart"
    if "insales" in low:
        return "inSales"
    if "next.js" in low or "__next" in low:
        return "Next.js"
    return ""


def inspect_website_html(
    url: str,
    html: str,
    *,
    http_status: int,
    has_https: bool,
    response_time_ms: int,
) -> dict[str, Any]:
    """Pure parser for website technical & functional signals."""
    snippet = html[:250000]
    low = snippet.lower()
    soup = BeautifulSoup(snippet, "html.parser")

    title = soup.title.string.strip()[:280] if soup.title and soup.title.string else ""
    meta_desc = ""
    desc_tag = soup.select_one('meta[name="description"]')
    if desc_tag and desc_tag.get("content"):
        meta_desc = str(desc_tag.get("content")).strip()[:500]

    tech = detect_tech_from_html(snippet)
    is_mobile = bool(soup.select_one('meta[name="viewport"]'))
    has_form = bool(soup.find("form"))

    hrefs = [str(a.get("href") or "") for a in soup.find_all("a", href=True)]
    hrefs_text = " ".join(hrefs).lower()
    has_contacts = (
        "tel:" in hrefs_text
        or "mailto:" in hrefs_text
        or "контакт" in low
        or bool(EMAIL_RE.search(snippet[:100000]))
    )
    has_services_page = any(
        k in hrefs_text or k in low
        for k in ("услуг", "прайс", "цены", "services", "price", "catalog", "каталог")
    )
    has_booking = any(
        k in low or k in hrefs_text
        for k in ("онлайн-запис", "онлайн запис", "записаться", "yclients", "dikidi", "бронир", "корзин", "личный кабинет")
    )

    emails = [e for e in EMAIL_RE.findall(snippet[:100000]) if not e.endswith((".png", ".jpg", ".svg", ".webp"))]
    tg_match = TG_RE.search(snippet[:150000])
    vk_match = VK_RE.search(snippet[:150000])
    wa_match = WA_RE.search(snippet[:150000])

    signals: list[str] = []
    if "clients.site" in url.lower():
        signals.append("yandex_stub_site")
    if not has_https:
        signals.append("no_https")
    if http_status >= 400:
        signals.append("http_error")
    if not is_mobile:
        signals.append("not_mobile_friendly")
    if not has_form:
        signals.append("no_lead_form")
    if not has_contacts:
        signals.append("weak_contacts_on_site")
    if not has_services_page:
        signals.append("no_services_page")
    if not has_booking:
        signals.append("no_online_booking")
    if response_time_ms > 2500:
        signals.append("slow_response")

    return {
        "http_status": http_status,
        "has_https": has_https,
        "response_time_ms": response_time_ms,
        "page_title": title,
        "meta_description": meta_desc,
        "detected_tech": tech,
        "has_contacts": has_contacts,
        "has_form": has_form,
        "has_services_page": has_services_page,
        "has_booking": has_booking,
        "is_mobile_friendly": is_mobile,
        "signals": signals,
        "email": emails[0] if emails else "",
        "telegram": tg_match.group(0) if tg_match else "",
        "vk": vk_match.group(0) if vk_match else "",
        "whatsapp": wa_match.group(0) if wa_match else "",
    }


def enrich_company_website(db: Session, company: Company, *, use_cache: bool = True) -> AnalysisResult:
    """Inspect company website via httpx with TTL cache and store AnalysisResult."""
    raw_url = (company.website or "").split(";")[0].strip()
    if not raw_url:
        res = AnalysisResult(
            company_id=company.id,
            target_url="",
            http_status=None,
            has_https=False,
            signals_json=json.dumps(["no_website"], ensure_ascii=False),
            summary="У компании отсутствует собственный сайт.",
        )
        db.add(res)
        return res

    target_url = raw_url if raw_url.startswith(("http://", "https://")) else f"https://{raw_url}"
    now_ts = time.monotonic()

    parsed: dict[str, Any] | None = None
    if use_cache and target_url in _WEBSITE_CACHE:
        ts, cached = _WEBSITE_CACHE[target_url]
        if now_ts - ts < CACHE_TTL_SEC:
            parsed = cached

    error = ""
    if parsed is None:
        t0 = time.monotonic()
        try:
            resp = request_with_retry("GET", target_url, timeout=10.0, max_retries=2)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code >= 400:
                parsed = {
                    "http_status": resp.status_code,
                    "has_https": str(resp.url).startswith("https://"),
                    "response_time_ms": elapsed_ms,
                    "page_title": "",
                    "meta_description": "",
                    "detected_tech": "",
                    "has_contacts": None,
                    "has_form": None,
                    "has_services_page": None,
                    "has_booking": None,
                    "is_mobile_friendly": None,
                    "signals": ["http_error"],
                }
            else:
                parsed = inspect_website_html(
                    target_url,
                    resp.text,
                    http_status=resp.status_code,
                    has_https=str(resp.url).startswith("https://"),
                    response_time_ms=elapsed_ms,
                )
            if use_cache:
                _WEBSITE_CACHE[target_url] = (now_ts, parsed)
        except Exception as exc:
            error = str(exc)[:300]
            logger.warning("Website enrichment failed for %s: %s", target_url, exc)
            parsed = {
                "http_status": None,
                "has_https": target_url.startswith("https://"),
                "response_time_ms": int((time.monotonic() - t0) * 1000),
                "page_title": "",
                "meta_description": "",
                "detected_tech": "",
                "has_contacts": None,
                "has_form": None,
                "has_services_page": None,
                "has_booking": None,
                "is_mobile_friendly": None,
                "signals": ["site_unreachable"],
            }

    if parsed.get("email") and not company.email:
        company.email = parsed["email"]
    if parsed.get("telegram") and not company.telegram:
        company.telegram = parsed["telegram"]
    if parsed.get("vk") and not company.vk:
        company.vk = parsed["vk"]
    if parsed.get("whatsapp") and not company.whatsapp:
        company.whatsapp = parsed["whatsapp"]
    if parsed.get("meta_description") and not company.description:
        company.description = parsed["meta_description"]

    signals = parsed.get("signals", [])
    summary_parts = []
    if parsed.get("detected_tech"):
        summary_parts.append(f"Платформа: {parsed['detected_tech']}")
    if parsed.get("http_status"):
        summary_parts.append(f"HTTP {parsed['http_status']} ({parsed.get('response_time_ms', 0)} мс)")
    if signals:
        summary_parts.append("Сигналы: " + ", ".join(signals))
    if error:
        summary_parts.append(f"Ошибка: {error}")

    company.last_checked_at = datetime.now()
    res = AnalysisResult(
        company_id=company.id,
        target_url=target_url,
        http_status=parsed.get("http_status"),
        has_https=parsed.get("has_https"),
        page_title=parsed.get("page_title", ""),
        detected_tech=parsed.get("detected_tech", ""),
        has_contacts=parsed.get("has_contacts"),
        has_form=parsed.get("has_form"),
        has_services_page=parsed.get("has_services_page"),
        has_booking=parsed.get("has_booking"),
        is_mobile_friendly=parsed.get("is_mobile_friendly"),
        response_time_ms=parsed.get("response_time_ms"),
        signals_json=json.dumps(signals, ensure_ascii=False),
        summary="; ".join(summary_parts) or "Сайт проверен.",
        error=error,
    )
    db.add(res)
    return res
