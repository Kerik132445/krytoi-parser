from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now()


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # business | opportunity
    adapter_type: Mapped[str] = mapped_column(String(64), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    rate_limit_sec: Mapped[float] = mapped_column(Float, default=1.5, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    records: Mapped[list["SourceRecord"]] = relationship(back_populates="source")


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    default_pitch: Mapped[str] = mapped_column(Text, default="", nullable=False)
    keywords_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="service")


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        Index("ix_companies_name_norm", "name_norm"),
        Index("ix_companies_phone_norm", "phone_norm"),
        Index("ix_companies_domain", "domain"),
        Index("ix_companies_city_norm", "city_norm"),
        Index("ix_companies_lead_status", "lead_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    legacy_lead_id: Mapped[Optional[int]] = mapped_column(Integer, unique=True, nullable=True)
    search_job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("search_jobs.id", ondelete="SET NULL"), nullable=True)

    name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    name_norm: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    query: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    city: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    city_norm: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    address: Mapped[str] = mapped_column(Text, default="", nullable=False)
    address_norm: Mapped[str] = mapped_column(Text, default="", nullable=False)

    rating: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    reviews: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    phone: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    phone_norm: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    website: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    domain: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    has_website: Mapped[str] = mapped_column(String(32), default="no", nullable=False)  # no | clients.site | yes
    telegram: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    whatsapp: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    vk: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    wa_status: Mapped[str] = mapped_column(String(16), default="", nullable=False)

    primary_url: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    services_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    data_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    lead_status: Mapped[str] = mapped_column(String(32), default="new", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )

    contacts: Mapped[list["Contact"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    source_records: Mapped[list["SourceRecord"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    evidences: Mapped[list["Evidence"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    scores: Mapped[list["Score"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    analysis_results: Mapped[list["AnalysisResult"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    interactions: Mapped[list["Interaction"]] = relationship(back_populates="company", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="company", cascade="all, delete-orphan")


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_category", "category"),
        Index("ix_orders_status", "status"),
        Index("ix_orders_external_url", "external_url"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    search_job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("search_jobs.id", ondelete="SET NULL"), nullable=True)
    source_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="web_development", nullable=False)
    budget_text: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    budget_amount: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(16), default="RUB", nullable=False)
    city: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    client_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    contact_info: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    external_url: Mapped[str] = mapped_column(String(600), unique=True, nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    status: Mapped[str] = mapped_column(String(32), default="new", nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    technologies_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    deadline_text: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_actual: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    data_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )

    contacts: Mapped[list["Contact"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    source_records: Mapped[list["SourceRecord"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    evidences: Mapped[list["Evidence"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    scores: Mapped[list["Score"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    analysis_results: Mapped[list["AnalysisResult"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    interactions: Mapped[list["Interaction"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="order", cascade="all, delete-orphan")


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (
        Index("ix_contacts_norm_value", "kind", "normalized_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)

    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # phone | email | telegram | whatsapp | vk | website
    raw_value: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_value: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    label: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verified_status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    company: Mapped[Optional["Company"]] = relationship(back_populates="contacts")
    order: Mapped[Optional["Order"]] = relationship(back_populates="contacts")


class SourceRecord(Base):
    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint("source_id", "external_url", name="uq_source_record_url"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), nullable=False)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)

    external_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    external_url: Mapped[str] = mapped_column(String(600), nullable=False)
    raw_payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    source: Mapped["Source"] = relationship(back_populates="records")
    company: Mapped[Optional["Company"]] = relationship(back_populates="source_records")
    order: Mapped[Optional["Order"]] = relationship(back_populates="source_records")


class Opportunity(Base):
    __tablename__ = "opportunities"
    __table_args__ = (
        Index("ix_opportunities_status", "status"),
        Index("ix_opportunities_kind", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)
    service_id: Mapped[Optional[int]] = mapped_column(ForeignKey("services.id", ondelete="SET NULL"), nullable=True)

    kind: Mapped[str] = mapped_column(String(32), default="business_need", nullable=False)  # business_need | published_order
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="new", nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)  # high | medium | low
    estimated_budget: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.75, nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_urls_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    analysis_level: Mapped[str] = mapped_column(String(16), default="rule", nullable=False)
    offer_variants_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    outreach_draft: Mapped[str] = mapped_column(Text, default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )

    company: Mapped[Optional["Company"]] = relationship(back_populates="opportunities")
    order: Mapped[Optional["Order"]] = relationship(back_populates="opportunities")
    service: Mapped[Optional["Service"]] = relationship(back_populates="opportunities")
    evidences: Mapped[list["Evidence"]] = relationship(back_populates="opportunity", cascade="all, delete-orphan")
    scores: Mapped[list["Score"]] = relationship(back_populates="opportunity", cascade="all, delete-orphan")
    interactions: Mapped[list["Interaction"]] = relationship(back_populates="opportunity", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="opportunity", cascade="all, delete-orphan")


class Evidence(Base):
    __tablename__ = "evidences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)
    opportunity_id: Mapped[Optional[int]] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True)

    code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="info", nullable=False)  # high | medium | info
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    company: Mapped[Optional["Company"]] = relationship(back_populates="evidences")
    order: Mapped[Optional["Order"]] = relationship(back_populates="evidences")
    opportunity: Mapped[Optional["Opportunity"]] = relationship(back_populates="evidences")


class Score(Base):
    __tablename__ = "scores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)
    opportunity_id: Mapped[Optional[int]] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True)

    total_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tier: Mapped[str] = mapped_column(String(16), default="cold", nullable=False)  # hot | warm | cold
    breakdown_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    company: Mapped[Optional["Company"]] = relationship(back_populates="scores")
    order: Mapped[Optional["Order"]] = relationship(back_populates="scores")
    opportunity: Mapped[Optional["Opportunity"]] = relationship(back_populates="scores")


class AnalysisResult(Base):
    __tablename__ = "analysis_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)

    target_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    has_https: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    page_title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    detected_tech: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    has_contacts: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    has_form: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    has_services_page: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    has_booking: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    is_mobile_friendly: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    signals_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    company: Mapped[Optional["Company"]] = relationship(back_populates="analysis_results")
    order: Mapped[Optional["Order"]] = relationship(back_populates="analysis_results")


class Interaction(Base):
    __tablename__ = "interactions"
    __table_args__ = (
        Index("ix_interactions_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)
    opportunity_id: Mapped[Optional[int]] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True)

    channel: Mapped[str] = mapped_column(String(32), default="crm", nullable=False)  # crm | whatsapp | telegram | phone | email
    kind: Mapped[str] = mapped_column(String(32), default="status_change", nullable=False)  # status_change | message | call | note
    old_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())

    company: Mapped[Optional["Company"]] = relationship(back_populates="interactions")
    order: Mapped[Optional["Order"]] = relationship(back_populates="interactions")
    opportunity: Mapped[Optional["Opportunity"]] = relationship(back_populates="interactions")


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=True)
    opportunity_id: Mapped[Optional[int]] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)  # open | done | cancelled
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    company: Mapped[Optional["Company"]] = relationship(back_populates="tasks")
    order: Mapped[Optional["Order"]] = relationship(back_populates="tasks")
    opportunity: Mapped[Optional["Opportunity"]] = relationship(back_populates="tasks")


class SearchJob(Base):
    __tablename__ = "search_jobs"
    __table_args__ = (
        Index("ix_search_jobs_status", "status"),
        Index("ix_search_jobs_fingerprint", "fingerprint"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    legacy_job_id: Mapped[Optional[int]] = mapped_column(Integer, unique=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(32), default="business", nullable=False)  # business | opportunity
    source_code: Mapped[str] = mapped_column(String(64), default="yandex_maps", nullable=False)
    query: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    target_limit: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    filters_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(128), default="", nullable=False)

    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)  # queued | running | done | error | cancelled
    stage: Mapped[str] = mapped_column(String(64), default="queued", nullable=False)
    found_urls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    saved_leads: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    retry_of_job_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class DuplicateCandidate(Base):
    __tablename__ = "duplicate_candidates"
    __table_args__ = (
        UniqueConstraint("company_a_id", "company_b_id", name="uq_dup_pair"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_a_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    company_b_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    similarity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)  # pending | merged | dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())


class ScheduledSearch(Base):
    __tablename__ = "scheduled_searches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    task_kind: Mapped[str] = mapped_column(String(32), default="search", nullable=False)  # search | recheck_companies | recheck_orders
    kind: Mapped[str] = mapped_column(String(32), default="opportunity", nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    query: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    city: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    target_limit: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=360, nullable=False)
    filters_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)


class BlacklistEntry(Base):
    __tablename__ = "blacklist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    yandex_url: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    phone_norm: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    name_norm: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    city_norm: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    domain_norm: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    opportunity_id: Mapped[Optional[int]] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, server_default=func.now())
