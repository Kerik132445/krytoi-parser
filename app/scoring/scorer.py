import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Company, Evidence, Opportunity, Order, Score, Setting

DEFAULT_COMPANY_WEIGHTS: dict[str, int] = {
    "confirmed_need": 25,
    "skill_match": 12,
    "public_contacts": 20,
    "evidence_strength": 10,
    "business_activity": 25,
    "opportunities_bonus": 8,
}

DEFAULT_ORDER_WEIGHTS: dict[str, int] = {
    "skill_match": 25,
    "tz_completeness": 20,
    "budget_presence": 25,
    "deadline_realism": 10,
    "actuality": 10,
    "contactability": 10,
}


def get_scoring_weights(db: Session) -> dict[str, dict[str, int]]:
    row = db.get(Setting, "scoring_weights_json")
    custom: dict[str, Any] = {}
    if row and row.value:
        try:
            custom = json.loads(row.value)
        except Exception:
            custom = {}
    return {
        "company": {**DEFAULT_COMPANY_WEIGHTS, **(custom.get("company") or {})},
        "order": {**DEFAULT_ORDER_WEIGHTS, **(custom.get("order") or {})},
    }


def save_scoring_weights(db: Session, weights: dict[str, Any]) -> dict[str, dict[str, int]]:
    merged = {
        "company": {**DEFAULT_COMPANY_WEIGHTS, **(weights.get("company") or {})},
        "order": {**DEFAULT_ORDER_WEIGHTS, **(weights.get("order") or {})},
    }
    row = db.get(Setting, "scoring_weights_json")
    serialized = json.dumps(merged, ensure_ascii=False)
    if row:
        row.value = serialized
    else:
        db.add(Setting(key="scoring_weights_json", value=serialized))
    db.flush()
    return merged


def _parse_reviews_count(reviews_raw: str) -> int:
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", str(reviews_raw or ""))
    m = re.search(r"\d+", cleaned)
    return int(m.group(0)) if m else 0


def _tier(total: int) -> str:
    if total >= 70:
        return "hot"
    if total >= 45:
        return "warm"
    return "cold"


def score_company(db: Session, company: Company) -> Score:
    """Compute configurable prospect score (0..100) with transparent explanation."""
    w = get_scoring_weights(db)["company"]
    breakdown: dict[str, int] = {}
    reasons: list[str] = []

    if company.has_website == "no":
        breakdown["confirmed_need"] = w["confirmed_need"]
        reasons.append(f"нет сайта (+{breakdown['confirmed_need']})")
    elif company.has_website == "clients.site":
        breakdown["confirmed_need"] = int(w["confirmed_need"] * 0.9)
        reasons.append(f"заглушка clients.site (+{breakdown['confirmed_need']})")
    elif company.has_website == "micro_site":
        breakdown["confirmed_need"] = int(w["confirmed_need"] * 0.85)
        reasons.append(f"мини-сайт / Taplink (+{breakdown['confirmed_need']})")
    else:
        breakdown["confirmed_need"] = int(w["confirmed_need"] * 0.35)
        reasons.append(f"есть сайт с точками роста (+{breakdown['confirmed_need']})")

    opps = db.scalars(select(Opportunity).where(Opportunity.company_id == company.id)).all()
    breakdown["skill_match"] = w["skill_match"] if opps else int(w["skill_match"] * 0.5)

    contact_ratio = 0.0
    if company.phone:
        contact_ratio += 0.45
    if company.whatsapp or company.wa_status == "yes":
        contact_ratio += 0.3
    if company.telegram:
        contact_ratio += 0.25
    if company.vk or company.email:
        contact_ratio += 0.15
    breakdown["public_contacts"] = min(w["public_contacts"], int(w["public_contacts"] * min(1.0, contact_ratio)))
    if breakdown["public_contacts"] > 0:
        reasons.append(f"публичные контакты (+{breakdown['public_contacts']})")

    evs = db.scalars(select(Evidence).where(Evidence.company_id == company.id)).all()
    breakdown["evidence_strength"] = min(w["evidence_strength"], len(evs) * 5)

    max_act = w["business_activity"]
    rating_share = int(round(max_act * 0.28))
    reviews_share = max_act - rating_share

    reviews_cnt = _parse_reviews_count(company.reviews)
    if reviews_cnt >= 100:
        reviews_pts = reviews_share
    elif reviews_cnt >= 50:
        reviews_pts = int(round(reviews_share * 0.85))
    elif reviews_cnt >= 20:
        reviews_pts = int(round(reviews_share * 0.6))
    elif reviews_cnt >= 5:
        reviews_pts = int(round(reviews_share * 0.35))
    elif reviews_cnt >= 1:
        reviews_pts = max(1, int(round(reviews_share * 0.15)))
    else:
        reviews_pts = 0

    rating_pts = 0
    if reviews_cnt > 0:
        try:
            r = float(str(company.rating or "0").replace(",", "."))
            if r >= 4.4:
                rating_pts = rating_share
            elif r >= 3.8:
                rating_pts = int(round(rating_share * 0.7))
            elif r > 0:
                rating_pts = int(round(rating_share * 0.4))
            # Avoid inflating score for 1-4 reviews with a lucky 5.0
            if reviews_cnt < 5:
                rating_pts = int(round(rating_pts * 0.5))
        except ValueError:
            pass

    breakdown["business_activity"] = min(max_act, rating_pts + reviews_pts)
    if breakdown["business_activity"] > 0:
        reasons.append(f"активность (+{breakdown['business_activity']}, {reviews_cnt} отз.)")
    else:
        reasons.append("нет отзывов (+0)")

    breakdown["opportunities_bonus"] = min(w["opportunities_bonus"], len(opps) * 5)
    if opps:
        reasons.append(f"{len(opps)} возм. (+{breakdown['opportunities_bonus']})")

    total = max(0, min(100, sum(breakdown.values())))
    tier = _tier(total)
    explanation = f"Оценка качества лида {total}/100 ({tier}): " + (", ".join(reasons) or "базовый профиль") + "."

    existing = db.scalar(select(Score).where(Score.company_id == company.id, Score.opportunity_id.is_(None)))
    if existing:
        existing.total_score = total
        existing.tier = tier
        existing.breakdown_json = json.dumps(breakdown, ensure_ascii=False)
        existing.explanation = explanation
        return existing

    score = Score(
        company_id=company.id,
        total_score=total,
        tier=tier,
        breakdown_json=json.dumps(breakdown, ensure_ascii=False),
        explanation=explanation,
    )
    db.add(score)
    return score


def score_order(db: Session, order: Order) -> Score:
    """Compute configurable quality/fit score (0..100) for a published order."""
    w = get_scoring_weights(db)["order"]
    breakdown: dict[str, int] = {}
    reasons: list[str] = []

    breakdown["skill_match"] = w["skill_match"]
    desc_len = len(order.description or "")
    breakdown["tz_completeness"] = w["tz_completeness"] if desc_len >= 120 else (int(w["tz_completeness"] * 0.6) if desc_len >= 40 else int(w["tz_completeness"] * 0.25))
    reasons.append(f"ТЗ (+{breakdown['tz_completeness']})")

    budget = order.budget_amount or 0
    if budget >= 40000:
        breakdown["budget_presence"] = w["budget_presence"]
    elif budget >= 10000:
        breakdown["budget_presence"] = int(w["budget_presence"] * 0.7)
    elif order.budget_text:
        breakdown["budget_presence"] = int(w["budget_presence"] * 0.5)
    else:
        breakdown["budget_presence"] = int(w["budget_presence"] * 0.2)
    reasons.append(f"бюджет (+{breakdown['budget_presence']})")

    breakdown["deadline_realism"] = w["deadline_realism"] if not order.deadline_text or "сегодня" not in order.deadline_text.lower() else int(w["deadline_realism"] * 0.4)
    breakdown["actuality"] = w["actuality"] if order.is_actual else 0
    breakdown["contactability"] = w["contactability"] if (order.contact_info or order.external_url) else 0

    total = max(0, min(100, sum(breakdown.values())))
    tier = _tier(total)
    explanation = f"Оценка качества заказа {total}/100 ({tier}): " + ", ".join(reasons) + "."

    existing = db.scalar(select(Score).where(Score.order_id == order.id, Score.opportunity_id.is_(None)))
    if existing:
        existing.total_score = total
        existing.tier = tier
        existing.breakdown_json = json.dumps(breakdown, ensure_ascii=False)
        existing.explanation = explanation
        return existing

    score = Score(
        order_id=order.id,
        total_score=total,
        tier=tier,
        breakdown_json=json.dumps(breakdown, ensure_ascii=False),
        explanation=explanation,
    )
    db.add(score)
    return score
