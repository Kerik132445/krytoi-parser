from datetime import datetime
import json
import threading
from typing import Any

from sqlalchemy import select

from app.analysis.analyzer import analyze_company, analyze_order
from app.core.database import session_scope
from app.core.logging import get_logger
from app.deduplication.normalizer import normalize_text
from app.deduplication.service import upsert_company_with_source, upsert_order_with_source
from app.enrichment.service import enrich_company, enrich_order
from app.enrichment.whatsapp import check_whatsapp_exists
from app.models.entities import Notification, SearchJob
from app.scoring.scorer import score_company, score_order
from app.sources.base import BusinessSearchRequest, OrderSearchRequest
from app.sources.registry import get_business_adapter, get_order_adapter

logger = get_logger("discovery.runner")

_browser_lock = threading.Lock()


def compute_job_fingerprint(
    kind: str,
    source_code: str,
    query: str,
    city: str,
    category: str,
) -> str:
    return f"{kind}:{source_code}:{normalize_text(city)}:{normalize_text(category)}:{normalize_text(query)}"


def recover_stuck_jobs() -> int:
    """Mark any jobs left in 'running' or 'queued' state after restart as errored."""
    with session_scope() as db:
        stuck = db.scalars(
            select(SearchJob).where(SearchJob.status.in_(["running", "queued"]))
        ).all()
        for job in stuck:
            job.status = "error"
            job.stage = "interrupted"
            job.error = "Задача прервана перезапуском сервера. Нажми «Повторить»."
            job.finished_at = datetime.now()
        return len(stuck)


def _update_job_fields(job_id: int, **kwargs: Any) -> None:
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        if not job:
            return
        for k, v in kwargs.items():
            setattr(job, k, v)


def _execute_business_job(job_id: int, params: dict[str, Any]) -> None:
    if not _browser_lock.acquire(blocking=False):
        _update_job_fields(
            job_id,
            status="error",
            stage="blocked",
            error="Браузерный парсер уже занят другой задачей.",
            finished_at=datetime.now(),
        )
        return

    saved_count = 0
    dup_candidates_count = 0
    try:
        _update_job_fields(job_id, status="running", stage="collecting")
        adapter = get_business_adapter(params["source_code"])
        req = BusinessSearchRequest(
            query=params["query"],
            city=params["city"],
            limit=params["limit"],
            include_all=params.get("include_all", False),
            headless=params.get("headless", True),
            require_contacts=params.get("require_contacts", False),
            site_filter=params.get("site_filter", "all"),
        )
        check_wa = bool(params.get("check_whatsapp", True))
        enrich_site = bool(params.get("enrich_website", False))
        use_ai = bool(params.get("use_ai", False))

        def on_found_total(total: int) -> None:
            _update_job_fields(job_id, found_urls=total)

        def on_item(idx: int, card: dict[str, Any] | None, kept: bool) -> None:
            nonlocal saved_count, dup_candidates_count
            if card and kept:
                if req.require_contacts and not any(
                    card.get(k) for k in ("phone", "telegram", "whatsapp", "vk", "email")
                ):
                    _update_job_fields(job_id, processed=idx, stage="collecting")
                    return
                with session_scope() as db:
                    payload = dict(card)
                    payload["primary_url"] = card.get("yandex_url", "")
                    company, created, dups = upsert_company_with_source(
                        db,
                        payload,
                        source_code=params["source_code"],
                        search_job_id=job_id,
                        query=params["query"],
                        city=params["city"],
                    )
                    if company is not None:
                        if check_wa and not company.wa_status and company.phone:
                            try:
                                exists = check_whatsapp_exists(db, company.phone)
                                if exists is not None:
                                    company.wa_status = "yes" if exists else "no"
                            except Exception as exc:
                                logger.warning("Green-API check skipped: %s", exc)
                        analysis = None
                        if enrich_site:
                            analysis, _changed = enrich_company(db, company)
                        opps = analyze_company(db, company, analysis=analysis, use_ai=use_ai)
                        sc = score_company(db, company)
                        if sc.tier == "hot" and opps:
                            exists_notif = db.scalar(
                                select(Notification).where(Notification.opportunity_id == opps[0].id)
                            )
                            if not exists_notif:
                                db.add(
                                    Notification(
                                        title=f"Перспективный лид: {company.name}",
                                        message=sc.explanation,
                                        opportunity_id=opps[0].id,
                                    )
                                )
                        saved_count += 1
                        dup_candidates_count += dups
            _update_job_fields(
                job_id,
                processed=idx,
                saved_leads=saved_count,
                duplicate_count=dup_candidates_count,
                stage="analyzing",
            )

        adapter.search(req, on_found_total=on_found_total, on_item=on_item)
        _update_job_fields(
            job_id,
            status="done",
            stage="done",
            saved_leads=saved_count,
            duplicate_count=dup_candidates_count,
            finished_at=datetime.now(),
        )
    except Exception as exc:
        logger.exception("Business job %d failed", job_id)
        _update_job_fields(
            job_id,
            status="error",
            stage="error",
            error=str(exc)[:1000],
            finished_at=datetime.now(),
        )
    finally:
        _browser_lock.release()


def _execute_opportunity_job(job_id: int, params: dict[str, Any]) -> None:
    saved_count = 0
    try:
        _update_job_fields(job_id, status="running", stage="collecting")
        adapter = get_order_adapter(params["source_code"])
        req = OrderSearchRequest(
            query=params.get("query", ""),
            category=params.get("category", ""),
            limit=params.get("limit", 25),
            feed_url=params.get("feed_url", ""),
        )

        def on_found_total(total: int) -> None:
            _update_job_fields(job_id, found_urls=total)

        items = adapter.search(req, on_found_total=on_found_total)
        _update_job_fields(job_id, found_urls=len(items), stage="analyzing")

        for idx, item in enumerate(items, start=1):
            with session_scope() as db:
                order, _created = upsert_order_with_source(
                    db,
                    item,
                    source_code=params["source_code"],
                    search_job_id=job_id,
                )
                enrich_order(db, order)
                opp = analyze_order(db, order, use_ai=bool(params.get("use_ai", False)))
                sc = score_order(db, order)
                if sc.tier == "hot":
                    exists_notif = db.scalar(
                        select(Notification).where(Notification.opportunity_id == opp.id)
                    )
                    if not exists_notif:
                        db.add(
                            Notification(
                                title=f"Перспективный заказ: {order.title[:120]}",
                                message=sc.explanation,
                                opportunity_id=opp.id,
                            )
                        )
                saved_count += 1
            _update_job_fields(job_id, processed=idx, saved_leads=saved_count)

        _update_job_fields(
            job_id,
            status="done",
            stage="done",
            saved_leads=saved_count,
            finished_at=datetime.now(),
        )
    except Exception as exc:
        logger.exception("Opportunity job %d failed", job_id)
        _update_job_fields(
            job_id,
            status="error",
            stage="error",
            error=str(exc)[:1000],
            finished_at=datetime.now(),
        )


def create_and_start_job(
    *,
    kind: str,
    source_code: str,
    query: str,
    city: str = "",
    category: str = "",
    limit: int = 25,
    filters: dict[str, Any] | None = None,
    retry_of_job_id: int | None = None,
) -> SearchJob:
    """Create a SearchJob with duplicate-run protection and start it in a background thread."""
    filters = filters or {}
    fp = compute_job_fingerprint(kind, source_code, query, city, category)

    with session_scope() as db:
        active_same = db.scalar(
            select(SearchJob).where(
                SearchJob.fingerprint == fp,
                SearchJob.status.in_(["queued", "running"]),
            )
        )
        if active_same:
            raise ValueError(f"Идентичная задача #{active_same.id} уже выполняется.")

        if kind == "business" and source_code == "yandex_maps" and _browser_lock.locked():
            raise ValueError("Браузерный парсер уже выполняет задачу, дождись окончания.")

        job = SearchJob(
            kind=kind,
            source_code=source_code,
            query=query.strip() or (category or "all"),
            city=city.strip(),
            category=category.strip(),
            target_limit=limit,
            filters_json=json.dumps(filters, ensure_ascii=False),
            fingerprint=fp,
            status="running",
            stage="queued",
            retry_of_job_id=retry_of_job_id,
        )
        db.add(job)
        db.flush()
        job_id = job.id

    params = {
        "source_code": source_code,
        "query": query.strip(),
        "city": city.strip(),
        "category": category.strip(),
        "limit": limit,
        **filters,
    }
    target_fn = _execute_business_job if kind == "business" else _execute_opportunity_job
    thread = threading.Thread(target=target_fn, args=(job_id, params), daemon=True)
    thread.start()

    with session_scope() as db:
        return db.get(SearchJob, job_id)  # type: ignore[return-value]


def retry_job(job_id: int) -> SearchJob:
    with session_scope() as db:
        old = db.get(SearchJob, job_id)
        if not old:
            raise LookupError("Задача не найдена")
        filters = json.loads(old.filters_json or "{}")
        kind = old.kind
        source_code = old.source_code
        query = old.query
        city = old.city
        category = old.category
        limit = old.target_limit

    return create_and_start_job(
        kind=kind,
        source_code=source_code,
        query=query,
        city=city,
        category=category,
        limit=limit,
        filters=filters,
        retry_of_job_id=job_id,
    )
