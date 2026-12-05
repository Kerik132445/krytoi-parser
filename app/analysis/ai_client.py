from datetime import datetime
import json
import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.http_client import request_with_retry
from app.core.logging import get_logger
from app.models.entities import Setting

logger = get_logger("analysis.ai")

SYSTEM_PROMPT = (
    "Ты — технический аналитик IT-проектов. Проанализируй переданные факты о компании или заказе "
    "и верни строго JSON-объект вида: "
    '{"opportunities": [{"service_code": "...", "title": "...", "problem": "...", "reasoning": "...", "confidence": 0.0-1.0}], "uncertainty": "..."}. '
    "Доступные service_code: web_development, backend_development, telegram_bots, automation, "
    "ai_assistants, crm_integration, integrations, data_processing, tech_support, project_refinement. "
    "ПРАВИЛА: НЕ выдумывай факты, контакты, бюджеты или проблемы, которых нет во входных данных. "
    "Если доказательств недостаточно, явно напиши об этом в поле uncertainty и поставь низкий confidence (<= 0.4)."
)


def get_ai_config(db: Session) -> dict[str, Any]:
    keys = ["ai_api_url", "ai_api_key", "ai_model", "ai_daily_limit", "ai_usage_date", "ai_usage_count"]
    rows = {r.key: r.value for r in db.scalars(select(Setting).where(Setting.key.in_(keys))).all()}
    return {
        "api_url": (rows.get("ai_api_url") or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").strip().rstrip("/"),
        "api_key": (rows.get("ai_api_key") or os.getenv("OPENAI_API_KEY") or "").strip(),
        "model": (rows.get("ai_model") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip(),
        "daily_limit": int(rows.get("ai_daily_limit") or os.getenv("AI_DAILY_LIMIT") or 30),
        "usage_date": rows.get("ai_usage_date") or "",
        "usage_count": int(rows.get("ai_usage_count") or 0),
    }


def _increment_ai_usage(db: Session, cfg: dict[str, Any]) -> bool:
    today = datetime.now().strftime("%Y-%m-%d")
    count = cfg["usage_count"] if cfg["usage_date"] == today else 0
    if count >= cfg["daily_limit"]:
        return False
    count += 1
    for k, v in (("ai_usage_date", today), ("ai_usage_count", str(count))):
        row = db.get(Setting, k)
        if row:
            row.value = v
        else:
            db.add(Setting(key=k, value=v))
    db.flush()
    return True


def analyze_facts_with_ai(db: Session, facts: dict[str, Any]) -> dict[str, Any] | None:
    """Run Level-2 AI interpretation over verified facts with strict rate limit and no hallucination rules."""
    cfg = get_ai_config(db)
    if not cfg["api_key"]:
        return None
    if not _increment_ai_usage(db, cfg):
        logger.warning("AI daily limit (%d) reached; skipping AI analysis", cfg["daily_limit"])
        return None

    endpoint = f"{cfg['api_url']}/chat/completions"
    payload = {
        "model": cfg["model"],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
        ],
    }
    try:
        resp = request_with_retry(
            "POST",
            endpoint,
            headers={"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"},
            json_body=payload,
            timeout=25.0,
            max_retries=2,
            rate_limit=False,
        )
        if resp.status_code >= 400:
            logger.warning("AI endpoint returned HTTP %s: %s", resp.status_code, resp.text[:200])
            return None
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        if not isinstance(parsed, dict):
            return None
        return parsed
    except Exception as exc:
        logger.warning("AI analysis failed safely: %s", exc)
        return None
