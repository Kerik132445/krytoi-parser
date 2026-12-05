from difflib import SequenceMatcher
import re
from urllib.parse import urlparse


LEGAL_FORMS_RE = re.compile(
    r"\b(ооо|ип|ао|пао|зао|оао|нко|ано|тк|ск|гк|чп|llc|ltd|inc)\b",
    re.IGNORECASE,
)

ADDRESS_STOPWORDS_RE = re.compile(
    r"\b(ул|улица|пр|проспект|пр-т|пер|переулок|д|дом|стр|строение|корп|корпус|оф|офис|г|город|обл|область|р-н|район)\b",
    re.IGNORECASE,
)


def normalize_text(value: str) -> str:
    """Lowercase text, strip punctuation, collapse whitespace."""
    cleaned = re.sub(r"[^\w\s]", " ", (value or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_company_name(value: str) -> str:
    """Normalize company name removing quotes, legal forms, and extra punctuation."""
    raw = (value or "").lower()
    raw = re.sub(r"[«»\"'`„“]", " ", raw)
    raw = LEGAL_FORMS_RE.sub(" ", raw)
    return normalize_text(raw)


def normalize_phone(value: str) -> str:
    """Normalize Russian phone numbers to 7XXXXXXXXXX format."""
    first = (value or "").split(";")[0]
    digits = re.sub(r"\D", "", first)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return digits if len(digits) >= 10 else ""


def extract_phones(value: str) -> list[str]:
    """Split semicolon-separated phones and return unique non-empty raw values."""
    parts = [p.strip() for p in re.split(r"[;,]", value or "") if p.strip()]
    seen: set[str] = set()
    result: list[str] = []
    for part in parts:
        norm = normalize_phone(part) or part
        if norm not in seen:
            seen.add(norm)
            result.append(part)
    return result


def normalize_domain(value: str) -> str:
    """Extract normalized host/domain without scheme or www."""
    s = (value or "").strip().lower()
    if not s:
        return ""
    first = s.split(";")[0].strip()
    if not first:
        return ""
    if "://" not in first:
        first = "https://" + first
    try:
        host = urlparse(first).netloc.lower()
    except Exception:
        return ""
    host = host.split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_address(value: str) -> str:
    """Normalize street address for comparison."""
    first = (value or "").split(" | ")[0]
    cleaned = ADDRESS_STOPWORDS_RE.sub(" ", first.lower())
    return normalize_text(cleaned)


def normalize_social(value: str) -> str:
    """Normalize Telegram/WhatsApp/VK URLs for deduplication."""
    s = (value or "").strip().lower()
    if not s:
        return ""
    s = re.sub(r"^https?://(www\.)?", "", s)
    return s.split("?")[0].rstrip("/")


def fuzzy_similarity(a: str, b: str) -> float:
    """Compute similarity [0.0, 1.0] combining SequenceMatcher and token overlap."""
    na, nb = normalize_company_name(a), normalize_company_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq_ratio = SequenceMatcher(None, na, nb).ratio()
    tokens_a = set(na.split())
    tokens_b = set(nb.split())
    if not tokens_a or not tokens_b:
        return seq_ratio
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    return round(0.65 * seq_ratio + 0.35 * jaccard, 4)


MICRO_SITE_DOMAINS = (
    "taplink.cc",
    "taplink.ru",
    "mssg.me",
    "hipolink.net",
    "hipolink.ru",
    "linktr.ee",
    "vk.link",
    "tilda.ws",
    "wixsite.com",
    "nethouse.ru",
    "lpmotor.ru",
    "bitrix24.site",
    "dikidi.net",
    "dikidi.ru",
    "dikidi.online",
    "dikidi.app",
    "yclients.com",
    "tb.ru",
    "business.site",
)


def classify_website_status(websites: list[str] | str) -> str:
    """Classify website presence: 'no', 'clients.site', 'micro_site', or 'yes'."""
    if isinstance(websites, str):
        items = [w.strip() for w in websites.split(";") if w.strip()]
    else:
        items = [w.strip() for w in websites if w and w.strip()]
    if not items:
        return "no"

    domains = [normalize_domain(w) for w in items]
    domains = [d for d in domains if d]
    if not domains:
        return "no"

    if all("clients.site" in d for d in domains):
        return "clients.site"

    if all(any(d == ms or d.endswith("." + ms) for ms in MICRO_SITE_DOMAINS) for d in domains):
        return "micro_site"

    return "yes"
