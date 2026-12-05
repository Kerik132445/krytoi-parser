"""Add qualification, website analysis, scoring explanation, and notifications.

Revision ID: 0002_qualification_and_crm_v2
Revises: 0001_initial_modular_schema
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.core.database import Base
import app.models  # noqa: F401


revision: str = "0002_qualification_and_crm_v2"
down_revision: Union[str, None] = "0001_initial_modular_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ensure_column(conn: sa.Connection, table: str, column: str, ddl_type: str) -> None:
    rows = conn.execute(sa.text(f"PRAGMA table_info({table})")).fetchall()
    if not any(r[1] == column for r in rows):
        conn.execute(sa.text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)

    for col, ddl in (
        ("description", "TEXT NOT NULL DEFAULT ''"),
        ("services_text", "TEXT NOT NULL DEFAULT ''"),
        ("priority", "VARCHAR(16) NOT NULL DEFAULT 'medium'"),
        ("data_hash", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("last_checked_at", "DATETIME"),
        ("confidence", "FLOAT NOT NULL DEFAULT 0.7"),
    ):
        _ensure_column(bind, "companies", col, ddl)

    for col, ddl in (
        ("priority", "VARCHAR(16) NOT NULL DEFAULT 'medium'"),
        ("technologies_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("deadline_text", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("is_actual", "BOOLEAN NOT NULL DEFAULT 1"),
        ("data_hash", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("last_checked_at", "DATETIME"),
        ("confidence", "FLOAT NOT NULL DEFAULT 0.8"),
    ):
        _ensure_column(bind, "orders", col, ddl)

    for col, ddl in (
        ("confidence", "FLOAT NOT NULL DEFAULT 0.75"),
        ("reasoning", "TEXT NOT NULL DEFAULT ''"),
        ("source_urls_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("analysis_level", "VARCHAR(16) NOT NULL DEFAULT 'rule'"),
        ("offer_variants_json", "TEXT NOT NULL DEFAULT '[]'"),
    ):
        _ensure_column(bind, "opportunities", col, ddl)

    for col, ddl in (
        ("has_contacts", "BOOLEAN"),
        ("has_form", "BOOLEAN"),
        ("has_services_page", "BOOLEAN"),
        ("has_booking", "BOOLEAN"),
        ("is_mobile_friendly", "BOOLEAN"),
        ("response_time_ms", "INTEGER"),
    ):
        _ensure_column(bind, "analysis_results", col, ddl)

    _ensure_column(bind, "scores", "explanation", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(bind, "scheduled_searches", "task_kind", "VARCHAR(32) NOT NULL DEFAULT 'search'")

    # Ensure 'integrations' service exists alongside crm_integration
    exists = bind.execute(sa.text("SELECT id FROM services WHERE code = 'integrations'")).fetchone()
    if not exists:
        bind.execute(
            sa.text(
                "INSERT INTO services (code, name, category, description, default_pitch, keywords_json, enabled) "
                "VALUES ('integrations', 'Интеграции', 'CRM Integration', 'Связка сайтов, 1С, платежей, мессенджеров и API.', '', '[]', 1)"
            )
        )


def downgrade() -> None:
    pass
