import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.http_client import request_with_retry
from app.core.logging import get_logger
from app.deduplication.normalizer import classify_website_status, normalize_domain
from app.models.entities import Company

logger = get_logger("enrichment.vk")

IGNORED_VK_DOMAINS = (
    "vk.com",
    "vk.ru",
    "vk.me",
    "vkvideo.ru",
    "userapi.com",
    "vk-cdn.net",
    "t.me",
    "telegram.me",
    "wa.me",
    "api.whatsapp.com",
    "ok.ru",
    "dzen.ru",
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "yandex.ru",
    "google.com",
    "apps.apple.com",
    "play.google.com",
)

URL_IN_TEXT_RE = re.compile(r"https?://[^\s\"'<>()]+", re.IGNORECASE)
VK_SITE_JSON_RE = re.compile(r'"site"\s*:\s*"((?:[^"\\]|\\.)+)"')
VK_DESC_JSON_RE = re.compile(r'"description"\s*:\s*"((?:[^"\\]|\\.){10,600})"')
MICRO_URL_RE = re.compile(
    r"(?:https?://)?(?:taplink\.(?:cc|ru)|dikidi\.(?:net|ru|online|app)|mssg\.me|hipolink\.(?:net|ru)|linktr\.ee|vk\.link|[a-z0-9-]+\.tilda\.ws|[a-z0-9-]+\.clients\.site|[a-z0-9-]+\.yclients\.com)(?:/[^\s\"'<>()\\]*)?",
    re.IGNORECASE,
)


def _unwrap_vk_link(href: str) -> str:
    raw = (href or "").strip()
    if not raw:
        return ""
    if "away.php" in raw:
        try:
            qs = parse_qs(urlparse(raw).query)
            to_vals = qs.get("to")
            if to_vals:
                return unquote(to_vals[0]).strip()
        except Exception:
            return ""
    return raw


def _is_external_website(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    dom = normalize_domain(url)
    if not dom:
        return False
    return not any(dom == ig or dom.endswith("." + ig) for ig in IGNORED_VK_DOMAINS)


def _normalize_candidate_url(raw: str) -> str:
    cleaned = (raw or "").replace("\\/", "/").strip()
    if not cleaned:
        return ""
    cleaned = cleaned.split()[0].rstrip(".,;)")
    if not cleaned.startswith(("http://", "https://")):
        if "." in cleaned.split("/")[0]:
            cleaned = "https://" + cleaned
    return cleaned


def inspect_vk_group_html(html: str) -> dict[str, Any]:
    """Extract public external website and description from a VK community page HTML."""
    low = (html or "").lower()
    if "login.vk.com" in low or ("войдите" in low and "чтобы продолжить" in low):
        return {"blocked_by_auth": True, "websites": [], "description": ""}

    websites: list[str] = []

    def _add_candidate(raw_url: str) -> None:
        unwrapped = _unwrap_vk_link(_normalize_candidate_url(raw_url))
        if _is_external_website(unwrapped) and unwrapped not in websites:
            websites.append(unwrapped)

    # 1. Explicit "site" field in VK embedded JSON state (highest priority)
    for m in VK_SITE_JSON_RE.finditer(html):
        raw_site = m.group(1)
        try:
            decoded = json.loads(f'"{raw_site}"')
        except Exception:
            decoded = raw_site
        _add_candidate(decoded)

    # 2. Anchor links and meta description
    soup = BeautifulSoup(html[:350000], "html.parser")
    for a in soup.find_all("a", href=True):
        _add_candidate(str(a.get("href") or ""))

    desc = ""
    og_desc = soup.select_one('meta[property="og:description"]') or soup.select_one('meta[name="description"]')
    if og_desc and og_desc.get("content"):
        desc = str(og_desc.get("content")).strip()[:500]
        for m in URL_IN_TEXT_RE.findall(desc):
            _add_candidate(m)

    if not desc:
        dm = VK_DESC_JSON_RE.search(html)
        if dm:
            try:
                desc = json.loads(f'"{dm.group(1)}"').strip()[:500]
            except Exception:
                desc = dm.group(1).replace("\\n", " ").strip()[:500]

    # 3. Fallback: micro-site / booking URLs mentioned in JSON/HTML text
    if not websites:
        unescaped = html.replace("\\/", "/")
        for m in MICRO_URL_RE.findall(unescaped):
            _add_candidate(m)

    return {
        "blocked_by_auth": False,
        "websites": websites,
        "description": desc,
    }


def enrich_company_from_vk(db: Session, company: Company) -> bool:
    """Check public VK community page for a website if company has no website yet."""
    vk_url = (company.vk or "").strip()
    if not vk_url or company.website:
        return False
    if not vk_url.startswith(("http://", "https://")):
        vk_url = "https://" + vk_url

    try:
        resp = request_with_retry("GET", vk_url, timeout=12.0, max_retries=2)
        if resp.status_code >= 400:
            logger.info("VK page %s returned HTTP %s", vk_url, resp.status_code)
            return False
        parsed = inspect_vk_group_html(resp.text)
        if parsed["blocked_by_auth"]:
            logger.info("VK page %s requires auth, skipping", vk_url)
            return False
        if parsed["description"] and not company.description:
            company.description = parsed["description"]
        if parsed["websites"]:
            found_site = parsed["websites"][0]
            company.website = found_site
            company.domain = normalize_domain(found_site)
            company.has_website = classify_website_status(found_site)
            logger.info("VK enrichment found site %s (%s) for company #%d", found_site, company.has_website, company.id)
            return True
    except Exception as exc:
        logger.warning("VK enrichment failed for %s: %s", vk_url, exc)
    return False
