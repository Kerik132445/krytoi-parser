"""Initial modular schema and legacy data migration.

Revision ID: 0001_initial_modular_schema
Revises:
Create Date: 2026-12-05
"""

import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.core.database import Base
from app.deduplication.normalizer import (
    normalize_address,
    normalize_company_name,
    normalize_domain,
    normalize_phone,
    normalize_social,
    normalize_text,
)
import app.models  # noqa: F401


revision: str = "0001_initial_modular_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn: sa.Connection, name: str) -> bool:
    row = conn.execute(
        sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name=:n"),
        {"n": name},
    ).fetchone()
    return row is not None


def _column_exists(conn: sa.Connection, table: str, column: str) -> bool:
    rows = conn.execute(sa.text(f"PRAGMA table_info({table})")).fetchall()
    return any(r[1] == column for r in rows)


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)

    if _table_exists(bind, "blacklist") and not _column_exists(bind, "blacklist", "domain_norm"):
        bind.execute(sa.text("ALTER TABLE blacklist ADD COLUMN domain_norm VARCHAR(255) NOT NULL DEFAULT ''"))

    # Seed default sources
    default_sources = [
        ("yandex_maps", "Яндекс.Карты", "business", "yandex_maps", "https://yandex.ru/maps", 1.5),
        ("habr_freelance", "Хабр Фриланс (публичные заказы)", "opportunity", "habr_freelance", "https://freelance.habr.com/tasks", 1.5),
        ("fl_ru", "FL.ru (публичный RSS)", "opportunity", "fl_ru", "https://www.fl.ru/rss/all.xml", 1.5),
        ("rss_custom", "Пользовательский RSS / Atom", "opportunity", "rss_generic", "", 1.0),
        ("manual", "Ручной ввод / Импорт", "business", "manual", "", 0.0),
    ]
    for code, name, kind, adapter_type, base_url, rate_limit in default_sources:
        exists = bind.execute(sa.text("SELECT id FROM sources WHERE code = :c"), {"c": code}).fetchone()
        if not exists:
            bind.execute(
                sa.text(
                    "INSERT INTO sources (code, name, kind, adapter_type, base_url, config_json, enabled, rate_limit_sec) "
                    "VALUES (:code, :name, :kind, :adapter_type, :base_url, '{}', 1, :rate)"
                ),
                {
                    "code": code,
                    "name": name,
                    "kind": kind,
                    "adapter_type": adapter_type,
                    "base_url": base_url,
                    "rate": rate_limit,
                },
            )

    # Seed 9 IT services
    default_services = [
        ("web_development", "Разработка сайтов и веб-приложений", "Web Development", "Лендинги, корпоративные сайты, веб-сервисы и каталоги."),
        ("backend_development", "Backend-разработка", "Backend Development", "API, микросервисы, базы данных, высоконагруженные бэкенды."),
        ("telegram_bots", "Telegram-боты", "Telegram Bots", "Боты для приёма заявок, записи, оплаты, уведомлений и Mini Apps."),
        ("automation", "Автоматизация бизнес-процессов", "Automation", "Скрипты, связка сервисов, автоматические отчёты и рутина."),
        ("crm_integration", "CRM и интеграции", "CRM Integration", "Внедрение CRM, интеграция телефонии, мессенджеров и 1С."),
        ("ai_assistants", "AI-ассистенты", "AI Development", "Умные боты-консультанты, RAG по базе знаний, обработка заявок."),
        ("data_processing", "Парсеры и обработка данных", "Data Processing", "Сбор каталогов, мониторинг цен, ETL и аналитика."),
        ("tech_support", "Техническая поддержка", "Technical Support", "Сопровождение серверов, исправление багов, мониторинг."),
        ("project_refinement", "Доработка существующих проектов", "Web Development", "Ускорение, редизайн, добавление нового функционала."),
    ]
    for code, name, category, desc in default_services:
        exists = bind.execute(sa.text("SELECT id FROM services WHERE code = :c"), {"c": code}).fetchone()
        if not exists:
            bind.execute(
                sa.text(
                    "INSERT INTO services (code, name, category, description, default_pitch, keywords_json, enabled) "
                    "VALUES (:code, :name, :category, :desc, '', '[]', 1)"
                ),
                {"code": code, "name": name, "category": category, "desc": desc},
            )

    ymaps_source_row = bind.execute(sa.text("SELECT id FROM sources WHERE code = 'yandex_maps'")).fetchone()
    ymaps_source_id = ymaps_source_row[0] if ymaps_source_row else None

    # Migrate legacy jobs -> search_jobs
    job_id_map: dict[int, int] = {}
    if _table_exists(bind, "jobs"):
        legacy_jobs = bind.execute(
            sa.text("SELECT id, query, city, target_limit, status, found_urls, processed, saved_leads, error, created_at, finished_at FROM jobs")
        ).fetchall()
        for row in legacy_jobs:
            existing = bind.execute(
                sa.text("SELECT id FROM search_jobs WHERE legacy_job_id = :lid"),
                {"lid": row[0]},
            ).fetchone()
            if existing:
                job_id_map[row[0]] = existing[0]
                continue
            finished_at = row[10] if row[10] else None
            bind.execute(
                sa.text(
                    """
                    INSERT INTO search_jobs (
                        legacy_job_id, kind, source_code, query, city, category, target_limit,
                        filters_json, fingerprint, status, stage, found_urls, processed, saved_leads,
                        duplicate_count, error, created_at, finished_at
                    ) VALUES (
                        :lid, 'business', 'yandex_maps', :query, :city, '', :limit,
                        '{}', :fp, :status, :stage, :found_urls, :processed, :saved_leads,
                        0, :error, :created_at, :finished_at
                    )
                    """
                ),
                {
                    "lid": row[0],
                    "query": row[1],
                    "city": row[2],
                    "limit": row[3],
                    "fp": f"business:yandex_maps:{normalize_text(row[2])}:{normalize_text(row[1])}",
                    "status": row[4],
                    "stage": row[4],
                    "found_urls": row[5],
                    "processed": row[6],
                    "saved_leads": row[7],
                    "error": row[8] or "",
                    "created_at": row[9],
                    "finished_at": finished_at,
                },
            )
            new_jid = bind.execute(sa.text("SELECT last_insert_rowid()")).fetchone()[0]
            job_id_map[row[0]] = new_jid

    # Migrate legacy leads -> companies + contacts + source_records
    lead_id_map: dict[int, int] = {}
    if _table_exists(bind, "leads"):
        legacy_leads = bind.execute(
            sa.text(
                "SELECT id, job_id, query, city, name, category, rating, reviews, phone, website, "
                "has_website, telegram, whatsapp, vk, address, yandex_url, lead_status, notes, "
                "wa_status, created_at, updated_at FROM leads"
            )
        ).fetchall()
        for r in legacy_leads:
            lid = r[0]
            existing = bind.execute(
                sa.text("SELECT id FROM companies WHERE legacy_lead_id = :lid"),
                {"lid": lid},
            ).fetchone()
            if existing:
                lead_id_map[lid] = existing[0]
                continue

            name = r[4] or ""
            city = r[3] or ""
            phone = r[8] or ""
            website = r[9] or ""
            address = r[14] or ""
            yandex_url = r[15] or ""
            mapped_job_id = job_id_map.get(r[1]) if r[1] else None

            bind.execute(
                sa.text(
                    """
                    INSERT INTO companies (
                        legacy_lead_id, search_job_id, name, name_norm, category, query,
                        city, city_norm, address, address_norm, rating, reviews,
                        phone, phone_norm, website, domain, has_website,
                        telegram, whatsapp, vk, email, wa_status, primary_url,
                        lead_status, notes, created_at, updated_at
                    ) VALUES (
                        :lid, :job_id, :name, :name_norm, :category, :query,
                        :city, :city_norm, :address, :address_norm, :rating, :reviews,
                        :phone, :phone_norm, :website, :domain, :has_website,
                        :telegram, :whatsapp, :vk, '', :wa_status, :primary_url,
                        :lead_status, :notes, :created_at, :updated_at
                    )
                    """
                ),
                {
                    "lid": lid,
                    "job_id": mapped_job_id,
                    "name": name,
                    "name_norm": normalize_company_name(name),
                    "category": r[5] or "",
                    "query": r[2] or "",
                    "city": city,
                    "city_norm": normalize_text(city),
                    "address": address,
                    "address_norm": normalize_address(address),
                    "rating": r[6] or "",
                    "reviews": r[7] or "",
                    "phone": phone,
                    "phone_norm": normalize_phone(phone),
                    "website": website,
                    "domain": normalize_domain(website),
                    "has_website": r[10] or "no",
                    "telegram": r[11] or "",
                    "whatsapp": r[12] or "",
                    "vk": r[13] or "",
                    "wa_status": r[18] or "",
                    "primary_url": yandex_url,
                    "lead_status": r[16] or "new",
                    "notes": r[17] or "",
                    "created_at": r[19],
                    "updated_at": r[20],
                },
            )
            company_id = bind.execute(sa.text("SELECT last_insert_rowid()")).fetchone()[0]
            lead_id_map[lid] = company_id

            # Contacts
            contact_items = [
                ("phone", phone, normalize_phone(phone)),
                ("website", website, normalize_domain(website)),
                ("telegram", r[11] or "", normalize_social(r[11] or "")),
                ("whatsapp", r[12] or "", normalize_social(r[12] or "")),
                ("vk", r[13] or "", normalize_social(r[13] or "")),
            ]
            for idx, (ckind, raw_v, norm_v) in enumerate(contact_items):
                if raw_v.strip():
                    bind.execute(
                        sa.text(
                            "INSERT INTO contacts (company_id, kind, raw_value, normalized_value, label, is_primary, verified_status) "
                            "VALUES (:cid, :kind, :raw, :norm, '', :prim, :ver)"
                        ),
                        {
                            "cid": company_id,
                            "kind": ckind,
                            "raw": raw_v.strip(),
                            "norm": norm_v,
                            "prim": 1 if idx == 0 else 0,
                            "ver": (r[18] or "unknown") if ckind == "phone" and r[18] else "unknown",
                        },
                    )

            # SourceRecord
            if ymaps_source_id and yandex_url:
                bind.execute(
                    sa.text(
                        "INSERT OR IGNORE INTO source_records (source_id, company_id, external_id, external_url, raw_payload_json) "
                        "VALUES (:sid, :cid, :ext_id, :ext_url, :payload)"
                    ),
                    {
                        "sid": ymaps_source_id,
                        "cid": company_id,
                        "ext_id": yandex_url.rstrip("/").split("/")[-1],
                        "ext_url": yandex_url,
                        "payload": json.dumps({"name": name, "city": city, "yandex_url": yandex_url}, ensure_ascii=False),
                    },
                )

    # Migrate legacy activity_log -> interactions
    if _table_exists(bind, "activity_log"):
        existing_int = bind.execute(sa.text("SELECT COUNT(*) FROM interactions")).fetchone()[0]
        if existing_int == 0:
            rows = bind.execute(
                sa.text("SELECT lead_id, old_status, new_status, created_at FROM activity_log ORDER BY id ASC")
            ).fetchall()
            for r in rows:
                cid = lead_id_map.get(r[0])
                if cid:
                    bind.execute(
                        sa.text(
                            "INSERT INTO interactions (company_id, channel, kind, old_status, new_status, content, created_at) "
                            "VALUES (:cid, 'crm', 'status_change', :old_s, :new_s, '', :created_at)"
                        ),
                        {"cid": cid, "old_s": r[1] or "", "new_s": r[2], "created_at": r[3]},
                    )


def downgrade() -> None:
    pass
