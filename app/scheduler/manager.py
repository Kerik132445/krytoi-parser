from datetime import datetime
import json

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from app.analysis.analyzer import analyze_company, analyze_order
from app.core.database import session_scope
from app.core.logging import get_logger
from app.discovery.runner import create_and_start_job
from app.enrichment.service import enrich_company, enrich_order
from app.models.entities import Company, Notification, Order, ScheduledSearch
from app.scoring.scorer import score_company, score_order

logger = get_logger("scheduler")

_scheduler: BackgroundScheduler | None = None


def run_recheck_companies(limit: int = 20) -> int:
    """Re-enrich & re-analyze companies only if their data changed."""
    updated = 0
    with session_scope() as db:
        companies = db.scalars(
            select(Company).where(Company.website != "").order_by(Company.last_checked_at.asc()).limit(limit)
        ).all()
        for comp in companies:
            analysis, changed = enrich_company(db, comp, force=False)
            if not changed:
                continue
            opps = analyze_company(db, comp, analysis=analysis)
            sc = score_company(db, comp)
            if sc.tier == "hot" and opps:
                db.add(
                    Notification(
                        title=f"Обновление лида: {comp.name}",
                        message=sc.explanation,
                        opportunity_id=opps[0].id,
                    )
                )
            updated += 1
    return updated


def run_recheck_orders(limit: int = 30) -> int:
    """Re-check orders and re-score only changed items."""
    updated = 0
    with session_scope() as db:
        orders = db.scalars(
            select(Order).where(Order.is_actual.is_(True)).order_by(Order.last_checked_at.asc()).limit(limit)
        ).all()
        for order in orders:
            changed = enrich_order(db, order, force=False)
            if not changed:
                continue
            analyze_order(db, order)
            score_order(db, order)
            updated += 1
    return updated


def _run_scheduled_search(schedule_id: int) -> None:
    try:
        with session_scope() as db:
            item = db.get(ScheduledSearch, schedule_id)
            if not item or not item.enabled:
                return
            task_kind = item.task_kind
            kind = item.kind
            source_code = item.source_code
            query = item.query
            city = item.city
            category = item.category
            limit = item.target_limit
            filters = json.loads(item.filters_json or "{}")
            item.last_run_at = datetime.now()

        if task_kind == "recheck_companies":
            cnt = run_recheck_companies(limit=limit)
            logger.info("Scheduled recheck_companies #%d updated %d companies", schedule_id, cnt)
            return
        if task_kind == "recheck_orders":
            cnt = run_recheck_orders(limit=limit)
            logger.info("Scheduled recheck_orders #%d updated %d orders", schedule_id, cnt)
            return

        create_and_start_job(
            kind=kind,
            source_code=source_code,
            query=query,
            city=city,
            category=category,
            limit=limit,
            filters=filters,
        )
        logger.info("Scheduled search #%d started", schedule_id)
    except Exception as exc:
        logger.warning("Scheduled task #%d skipped: %s", schedule_id, exc)


def sync_scheduler_jobs() -> None:
    if _scheduler is None:
        return
    for job in _scheduler.get_jobs():
        if job.id.startswith("sched_"):
            job.remove()

    with session_scope() as db:
        items = db.scalars(select(ScheduledSearch).where(ScheduledSearch.enabled.is_(True))).all()
        for item in items:
            _scheduler.add_job(
                _run_scheduled_search,
                "interval",
                minutes=max(5, item.interval_minutes),
                args=[item.id],
                id=f"sched_{item.id}",
                replace_existing=True,
            )


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler()
    _scheduler.start()
    sync_scheduler_jobs()
    logger.info("APScheduler started")


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("APScheduler stopped")
