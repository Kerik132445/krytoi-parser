import json
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deduplication.normalizer import (
    classify_website_status,
    extract_phones,
    fuzzy_similarity,
    normalize_address,
    normalize_company_name,
    normalize_domain,
    normalize_phone,
    normalize_social,
    normalize_text,
)
from app.models.entities import (
    BlacklistEntry,
    Company,
    Contact,
    DuplicateCandidate,
    Evidence,
    Interaction,
    Opportunity,
    Order,
    Score,
    Source,
    SourceRecord,
    Task,
)

logger = get_logger("deduplication")

SHARED_DOMAINS = {
    "clients.site",
    "t.me",
    "telegram.me",
    "vk.com",
    "vk.ru",
    "wa.me",
    "api.whatsapp.com",
    "taplink.cc",
    "instagram.com",
    "ok.ru",
    "dzen.ru",
    "youtube.com",
    "avito.ru",
}


def _is_unique_domain(domain: str) -> bool:
    if not domain:
        return False
    return not any(domain == sd or domain.endswith("." + sd) for sd in SHARED_DOMAINS)


def _merge_addresses(existing_addr: str, new_addr: str) -> str:
    parts = [p.strip() for p in (existing_addr or "").split(" | ") if p.strip()]
    cand = (new_addr or "").strip()
    if cand and cand not in parts:
        parts.append(cand)
    return " | ".join(parts)


def is_company_blacklisted(db: Session, payload: dict[str, Any], city: str = "") -> bool:
    y_url = (payload.get("primary_url") or payload.get("yandex_url") or "").strip()
    phone_n = normalize_phone(payload.get("phone", ""))
    name_n = normalize_company_name(payload.get("name", ""))
    city_n = normalize_text(city or payload.get("city", ""))
    domain_n = normalize_domain(payload.get("website", ""))

    entries = db.scalars(select(BlacklistEntry)).all()
    for row in entries:
        if y_url and row.yandex_url and y_url == row.yandex_url:
            return True
        if phone_n and row.phone_norm and phone_n == row.phone_norm:
            return True
        if _is_unique_domain(domain_n) and row.domain_norm and domain_n == row.domain_norm:
            return True
        if name_n and row.name_norm and name_n == row.name_norm:
            if not row.city_norm or not city_n or row.city_norm == city_n:
                return True
    return False


def _sync_company_contacts(db: Session, company: Company) -> None:
    existing = {
        (c.kind, c.normalized_value or c.raw_value)
        for c in db.scalars(select(Contact).where(Contact.company_id == company.id)).all()
    }
    to_add: list[tuple[str, str, str, bool]] = []

    for idx, raw_phone in enumerate(extract_phones(company.phone)):
        norm = normalize_phone(raw_phone) or raw_phone
        to_add.append(("phone", raw_phone, norm, idx == 0))
    if company.website:
        for site in [s.strip() for s in company.website.split(";") if s.strip()]:
            to_add.append(("website", site, normalize_domain(site) or site, False))
    for kind, val in (
        ("telegram", company.telegram),
        ("whatsapp", company.whatsapp),
        ("vk", company.vk),
        ("email", company.email),
    ):
        if val and val.strip():
            norm = normalize_social(val) if kind != "email" else val.strip().lower()
            to_add.append((kind, val.strip(), norm, False))

    for kind, raw_val, norm_val, is_primary in to_add:
        key = (kind, norm_val or raw_val)
        if key not in existing:
            existing.add(key)
            db.add(
                Contact(
                    company_id=company.id,
                    kind=kind,
                    raw_value=raw_val,
                    normalized_value=norm_val,
                    is_primary=is_primary,
                )
            )


def _record_source(
    db: Session,
    *,
    source_code: str,
    external_url: str,
    external_id: str = "",
    raw_payload: dict[str, Any] | None = None,
    company_id: int | None = None,
    order_id: int | None = None,
) -> None:
    if not external_url:
        return
    source = db.scalar(select(Source).where(Source.code == source_code))
    if not source:
        return
    exists = db.scalar(
        select(SourceRecord).where(
            SourceRecord.source_id == source.id,
            SourceRecord.external_url == external_url,
        )
    )
    if exists:
        return
    db.add(
        SourceRecord(
            source_id=source.id,
            company_id=company_id,
            order_id=order_id,
            external_id=external_id or external_url.rstrip("/").split("/")[-1],
            external_url=external_url,
            raw_payload_json=json.dumps(raw_payload or {}, ensure_ascii=False),
        )
    )


def find_exact_company_match(db: Session, payload: dict[str, Any], city: str = "") -> Company | None:
    ext_url = (payload.get("primary_url") or payload.get("yandex_url") or "").strip()
    if ext_url:
        rec = db.scalar(
            select(SourceRecord).where(
                SourceRecord.external_url == ext_url,
                SourceRecord.company_id.is_not(None),
            )
        )
        if rec and rec.company_id:
            comp = db.get(Company, rec.company_id)
            if comp:
                return comp
        comp = db.scalar(select(Company).where(Company.primary_url == ext_url))
        if comp:
            return comp

    phone_n = normalize_phone(payload.get("phone", ""))
    if phone_n:
        comp = db.scalar(select(Company).where(Company.phone_norm == phone_n))
        if comp:
            return comp

    domain = normalize_domain(payload.get("website", ""))
    if _is_unique_domain(domain):
        comp = db.scalar(select(Company).where(Company.domain == domain))
        if comp:
            return comp

    for kind in ("telegram", "whatsapp", "vk", "email"):
        val = (payload.get(kind) or "").strip()
        if not val:
            continue
        norm_v = normalize_social(val) if kind != "email" else val.lower()
        if norm_v:
            contact = db.scalar(
                select(Contact).where(
                    Contact.kind == kind,
                    Contact.normalized_value == norm_v,
                    Contact.company_id.is_not(None),
                )
            )
            if contact and contact.company_id:
                comp = db.get(Company, contact.company_id)
                if comp:
                    return comp

    name_n = normalize_company_name(payload.get("name", ""))
    city_n = normalize_text(city or payload.get("city", ""))
    if name_n:
        stmt = select(Company).where(Company.name_norm == name_n)
        if city_n:
            stmt = stmt.where(or_(Company.city_norm == city_n, Company.city_norm == ""))
        comp = db.scalar(stmt)
        if comp:
            return comp

    return None


def detect_ambiguous_duplicates(db: Session, company: Company) -> int:
    """Detect probable (fuzzy) duplicates in the same city without auto-merging."""
    if not company.name_norm:
        return 0
    stmt = select(Company).where(Company.id != company.id)
    if company.city_norm:
        stmt = stmt.where(or_(Company.city_norm == company.city_norm, Company.city_norm == ""))
    candidates = db.scalars(stmt.limit(300)).all()
    created = 0
    for other in candidates:
        sim = fuzzy_similarity(company.name, other.name)
        addr_sim = (
            fuzzy_similarity(company.address_norm, other.address_norm)
            if company.address_norm and other.address_norm
            else 0.0
        )
        if sim >= 0.72 or (sim >= 0.55 and addr_sim >= 0.8):
            a_id, b_id = min(company.id, other.id), max(company.id, other.id)
            exists = db.scalar(
                select(DuplicateCandidate).where(
                    DuplicateCandidate.company_a_id == a_id,
                    DuplicateCandidate.company_b_id == b_id,
                )
            )
            if not exists:
                reason = f"Схожесть названия: {int(sim * 100)}%"
                if addr_sim >= 0.75:
                    reason += f", адреса: {int(addr_sim * 100)}%"
                db.add(
                    DuplicateCandidate(
                        company_a_id=a_id,
                        company_b_id=b_id,
                        similarity=round(max(sim, addr_sim), 3),
                        reason=reason,
                        status="pending",
                    )
                )
                created += 1
    if created:
        db.flush()
    return created


def upsert_company_with_source(
    db: Session,
    payload: dict[str, Any],
    *,
    source_code: str = "yandex_maps",
    search_job_id: int | None = None,
    query: str = "",
    city: str = "",
) -> tuple[Company | None, bool, int]:
    """Insert or merge a company, record its source, and flag ambiguous duplicates."""
    effective_city = city or payload.get("city", "")
    if is_company_blacklisted(db, payload, effective_city):
        return None, False, 0

    ext_url = (payload.get("primary_url") or payload.get("yandex_url") or "").strip()
    existing = find_exact_company_match(db, payload, effective_city)

    if existing:
        existing.address = _merge_addresses(existing.address, payload.get("address", ""))
        existing.address_norm = normalize_address(existing.address)
        existing.phone = existing.phone or payload.get("phone", "")
        existing.phone_norm = existing.phone_norm or normalize_phone(existing.phone)
        existing.telegram = existing.telegram or payload.get("telegram", "")
        existing.whatsapp = existing.whatsapp or payload.get("whatsapp", "")
        existing.vk = existing.vk or payload.get("vk", "")
        existing.email = existing.email or payload.get("email", "")
        if not existing.website and payload.get("website"):
            existing.website = payload.get("website", "")
            existing.domain = normalize_domain(existing.website)
            existing.has_website = payload.get("has_website", existing.has_website)
        if not existing.rating and payload.get("rating"):
            existing.rating = payload.get("rating", "")
        if not existing.reviews and payload.get("reviews"):
            existing.reviews = payload.get("reviews", "")
        db.flush()
        _sync_company_contacts(db, existing)
        _record_source(
            db,
            source_code=source_code,
            external_url=ext_url,
            external_id=str(payload.get("external_id", "")),
            raw_payload=payload,
            company_id=existing.id,
        )
        return existing, False, 0

    name = (payload.get("name") or "").strip()
    phone = (payload.get("phone") or "").strip()
    website = (payload.get("website") or "").strip()
    address = (payload.get("address") or "").strip()

    company = Company(
        search_job_id=search_job_id,
        name=name,
        name_norm=normalize_company_name(name),
        category=(payload.get("category") or "").strip(),
        query=query or payload.get("query", ""),
        city=effective_city,
        city_norm=normalize_text(effective_city),
        address=address,
        address_norm=normalize_address(address),
        rating=(payload.get("rating") or "").strip(),
        reviews=(payload.get("reviews") or "").strip(),
        phone=phone,
        phone_norm=normalize_phone(phone),
        website=website,
        domain=normalize_domain(website),
        has_website=classify_website_status(website) if website else (payload.get("has_website") or "no").strip(),
        telegram=(payload.get("telegram") or "").strip(),
        whatsapp=(payload.get("whatsapp") or "").strip(),
        vk=(payload.get("vk") or "").strip(),
        email=(payload.get("email") or "").strip(),
        primary_url=ext_url,
        lead_status="new",
    )
    db.add(company)
    db.flush()
    _sync_company_contacts(db, company)
    _record_source(
        db,
        source_code=source_code,
        external_url=ext_url,
        external_id=str(payload.get("external_id", "")),
        raw_payload=payload,
        company_id=company.id,
    )
    dup_count = detect_ambiguous_duplicates(db, company)
    return company, True, dup_count


def merge_companies(db: Session, target_id: int, source_id: int) -> Company:
    """Manually merge source_id company into target_id company."""
    target = db.get(Company, target_id)
    source = db.get(Company, source_id)
    if not target or not source or target.id == source.id:
        raise ValueError("Некорректные компании для слияния")

    target.address = _merge_addresses(target.address, source.address)
    target.address_norm = normalize_address(target.address)
    target.phone = target.phone or source.phone
    target.phone_norm = target.phone_norm or source.phone_norm
    target.website = target.website or source.website
    target.domain = target.domain or source.domain
    if target.has_website == "no" and source.has_website != "no":
        target.has_website = source.has_website
    target.telegram = target.telegram or source.telegram
    target.whatsapp = target.whatsapp or source.whatsapp
    target.vk = target.vk or source.vk
    target.email = target.email or source.email
    target.wa_status = target.wa_status or source.wa_status
    if source.notes and source.notes not in target.notes:
        target.notes = f"{target.notes}; {source.notes}".strip("; ")

    for model in (Contact, Opportunity, Evidence, Interaction, Task, Score):
        rows = db.scalars(select(model).where(model.company_id == source.id)).all()
        for row in rows:
            row.company_id = target.id

    src_records = db.scalars(select(SourceRecord).where(SourceRecord.company_id == source.id)).all()
    for rec in src_records:
        dup_rec = db.scalar(
            select(SourceRecord).where(
                SourceRecord.source_id == rec.source_id,
                SourceRecord.external_url == rec.external_url,
                SourceRecord.company_id == target.id,
            )
        )
        if dup_rec:
            db.delete(rec)
        else:
            rec.company_id = target.id

    pairs = db.scalars(
        select(DuplicateCandidate).where(
            or_(
                DuplicateCandidate.company_a_id == source.id,
                DuplicateCandidate.company_b_id == source.id,
            )
        )
    ).all()
    for p in pairs:
        if {p.company_a_id, p.company_b_id} == {target.id, source.id}:
            p.status = "merged"
        else:
            db.delete(p)

    db.delete(source)
    db.flush()
    _sync_company_contacts(db, target)
    return target


def upsert_order_with_source(
    db: Session,
    payload: dict[str, Any],
    *,
    source_code: str,
    search_job_id: int | None = None,
) -> tuple[Order, bool]:
    """Insert or update an IT service order deduplicated by external_url."""
    ext_url = (payload.get("external_url") or "").strip()
    if not ext_url:
        raise ValueError("Order external_url is required")

    source = db.scalar(select(Source).where(Source.code == source_code))
    existing = db.scalar(select(Order).where(Order.external_url == ext_url))
    if existing:
        if not existing.description and payload.get("description"):
            existing.description = payload["description"]
        if not existing.budget_text and payload.get("budget_text"):
            existing.budget_text = payload["budget_text"]
        if not existing.budget_amount and payload.get("budget_amount"):
            existing.budget_amount = payload["budget_amount"]
        _record_source(
            db,
            source_code=source_code,
            external_url=ext_url,
            external_id=str(payload.get("external_id", "")),
            raw_payload=payload,
            order_id=existing.id,
        )
        return existing, False

    order = Order(
        search_job_id=search_job_id,
        source_id=source.id if source else None,
        title=(payload.get("title") or "Заказ без заголовка")[:300],
        description=payload.get("description") or "",
        category=payload.get("category") or "web_development",
        budget_text=payload.get("budget_text") or "",
        budget_amount=payload.get("budget_amount"),
        currency=payload.get("currency") or "RUB",
        city=payload.get("city") or "",
        client_name=payload.get("client_name") or "",
        contact_info=payload.get("contact_info") or "",
        external_id=str(payload.get("external_id") or ext_url.rstrip("/").split("/")[-1]),
        external_url=ext_url,
        published_at=payload.get("published_at"),
        tags_json=json.dumps(payload.get("tags") or [], ensure_ascii=False),
        status="new",
    )
    db.add(order)
    db.flush()

    if order.contact_info:
        db.add(
            Contact(
                order_id=order.id,
                kind="other",
                raw_value=order.contact_info,
                normalized_value=order.contact_info.lower(),
                is_primary=True,
            )
        )

    _record_source(
        db,
        source_code=source_code,
        external_url=ext_url,
        external_id=order.external_id,
        raw_payload=payload,
        order_id=order.id,
    )
    return order, True
