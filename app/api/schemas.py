from typing import Literal
from pydantic import BaseModel, Field

CRM_STATUS = Literal[
    "new",
    "needs_review",
    "qualified",
    "proposal_ready",
    "contacted",
    "replied",
    "negotiation",
    "won",
    "rejected",
    "irrelevant",
    "waiting",
    "interested",
    "client",
]
PRIORITY_LEVEL = Literal["high", "medium", "low"]


class JobCreateRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=120)
    city: str = Field(default="Москва", min_length=1, max_length=80)
    limit: int = Field(default=25, ge=1, le=200)
    include_all: bool = False
    headless: bool = True
    check_whatsapp: bool = True


class SearchJobCreateRequest(BaseModel):
    kind: Literal["business", "opportunity"] = "business"
    source_code: str = Field(default="yandex_maps", max_length=64)
    query: str = Field(default="", max_length=200)
    city: str = Field(default="Москва", max_length=80)
    category: str = Field(default="", max_length=80)
    limit: int = Field(default=25, ge=1, le=200)
    include_all: bool = False
    headless: bool = True
    check_whatsapp: bool = True
    require_contacts: bool = False
    enrich_website: bool = False
    use_ai: bool = False
    site_filter: str = "all"
    feed_url: str = Field(default="", max_length=500)


class LeadUpdateRequest(BaseModel):
    lead_status: CRM_STATUS | None = None
    priority: PRIORITY_LEVEL | None = None
    notes: str | None = None


class SendWhatsAppRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


class OrderUpdateRequest(BaseModel):
    status: CRM_STATUS | None = None
    priority: PRIORITY_LEVEL | None = None
    notes: str | None = None


class OrderManualCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=300)
    description: str = Field(default="", max_length=4000)
    category: str = Field(default="web_development", max_length=64)
    budget_text: str = Field(default="", max_length=120)
    budget_amount: int | None = None
    external_url: str = Field(..., min_length=4, max_length=600)
    contact_info: str = Field(default="", max_length=255)


class OpportunityUpdateRequest(BaseModel):
    status: CRM_STATUS | None = None
    priority: Literal["high", "medium", "low"] | None = None
    notes: str | None = None
    outreach_draft: str | None = None


class TaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=2000)
    company_id: int | None = None
    order_id: int | None = None
    opportunity_id: int | None = None


class TaskUpdateRequest(BaseModel):
    status: Literal["open", "done", "cancelled"] | None = None
    title: str | None = None


class InteractionCreateRequest(BaseModel):
    company_id: int | None = None
    order_id: int | None = None
    opportunity_id: int | None = None
    channel: str = Field(default="crm", max_length=32)
    kind: str = Field(default="note", max_length=32)
    content: str = Field(..., min_length=1, max_length=4000)


class ScheduleCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    task_kind: Literal["search", "recheck_companies", "recheck_orders"] = "search"
    kind: Literal["business", "opportunity"] = "opportunity"
    source_code: str = Field(default="habr_freelance", max_length=64)
    query: str = Field(default="", max_length=200)
    city: str = Field(default="", max_length=80)
    category: str = Field(default="", max_length=80)
    target_limit: int = Field(default=20, ge=1, le=200)
    interval_minutes: int = Field(default=360, ge=5, le=10080)
    feed_url: str = Field(default="", max_length=500)


class ScoringWeightsRequest(BaseModel):
    company: dict[str, int] = Field(default_factory=dict)
    order: dict[str, int] = Field(default_factory=dict)


class AiSettingsRequest(BaseModel):
    ai_api_url: str = Field(default="https://api.openai.com/v1", max_length=200)
    ai_api_key: str = Field(default="", max_length=300)
    ai_model: str = Field(default="gpt-4o-mini", max_length=80)
    ai_daily_limit: int = Field(default=30, ge=1, le=500)


class WhatsAppSettingsRequest(BaseModel):
    green_api_url: str = Field(default="https://api.green-api.com", max_length=200)
    green_id_instance: str = Field(default="", max_length=60)
    green_api_token: str = Field(default="", max_length=200)
