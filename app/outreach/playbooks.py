from dataclasses import dataclass
from datetime import datetime
import re
from typing import Any


@dataclass(frozen=True)
class NichePlaybook:
    code: str
    label: str
    keywords: tuple[str, ...]
    audience_pain: str
    offer: str
    cta: str


PLAYBOOKS: dict[str, NichePlaybook] = {
    "beauty": NichePlaybook(
        code="beauty",
        label="Салоны красоты / бьюти",
        keywords=(
            "салон", "красот", "маникюр", "педикюр", "ногт", "nail",
            "барбер", "парикмах", "бров", "ресниц", "эпиляц", "косметолог", "студи",
        ),
        audience_pain="девушки перед записью почти всегда хотят посмотреть работы мастеров и прайс, а без своего сайта часть заявок уходит конкурентам",
        offer="аккуратный сайт с фото работ, прайсом и записью в пару кликов",
        cta="Скинуть 2-3 примера?",
    ),
    "coffee": NichePlaybook(
        code="coffee",
        label="Кофейни / еда",
        keywords=(
            "кофе", "кофейн", "кафе", "пекар", "кондитер", "ресторан",
            "пицц", "суши", "достав", "кулинар", "бистро",
        ),
        audience_pain="гости с телефона хотят за пару секунд посмотреть меню с ценами, фото и сразу забронировать стол или сделать предзаказ, а не листать посты в соцсетях",
        offer="лёгкий мобильный сайт-меню с кнопкой заказа или брони",
        cta="Показать пару примеров?",
    ),
    "auto_service": NichePlaybook(
        code="auto_service",
        label="Автосервисы / СТО",
        keywords=(
            "автосервис", "авторемонт", "шино", "детейлинг", "мойк",
            "кузов", "ремонт авто", "гараж", "тюнинг", "автомастер",
        ),
        audience_pain="водителям важно быстро понять примерную цену по их проблеме и занять свободное время без долгих звонков, иначе заявки забирают конкуренты из поиска",
        offer="понятный сайт с прайсом по услугам и быстрой записью или оценкой по фото",
        cta="Скинуть пару похожих работ?",
    ),
    "medical": NichePlaybook(
        code="medical",
        label="Медцентры / стоматологии",
        keywords=(
            "мед", "клиник", "стоматолог", "дента", "врач", "здоров",
            "анализ", "диагност", "остеопат", "терап",
        ),
        audience_pain="в медицине люди перед записью почти всегда проверяют врачей, лицензии и цены на услуги, и без полноценного сайта часть обращений уходит в другие клиники",
        offer="аккуратный сайт с карточками врачей, понятным прайсом и онлайн-записью",
        cta="Отправить пару примеров?",
    ),
}


def get_time_greeting(now: datetime | None = None) -> str:
    """Return polite Russian greeting based on local time of day."""
    hour = (now or datetime.now()).hour
    if 5 <= hour < 12:
        return "Доброе утро!"
    if 12 <= hour < 18:
        return "Добрый день!"
    if 18 <= hour < 23:
        return "Добрый вечер!"
    return "Здравствуйте!"


def detect_niche_code(text: str) -> str:
    low = (text or "").lower()
    if re.search(r"\bсто\b", low):
        return "auto_service"
    for code, pb in PLAYBOOKS.items():
        if any(kw in low for kw in pb.keywords):
            return code
    return "universal"


def _parse_reviews_num(reviews_raw: str) -> int:
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", str(reviews_raw or ""))
    m = re.search(r"\d+", cleaned)
    return int(m.group(0)) if m else 0


def _social_proof_phrase(rating: str, reviews: str) -> str:
    rev_cnt = _parse_reviews_num(reviews)
    try:
        r_val = float(str(rating or "0").replace(",", "."))
    except ValueError:
        r_val = 0.0
    if r_val >= 4.2 and rev_cnt >= 20:
        return f" (рейтинг {rating}, {rev_cnt} отзывов)"
    if rev_cnt >= 15:
        return f" ({rev_cnt} отзывов)"
    return ""


def compose_company_outreach(
    *,
    name: str,
    category: str = "",
    query: str = "",
    has_website: str = "no",
    website: str = "",
    domain: str = "",
    rating: str = "",
    reviews: str = "",
    analysis_summary: str = "",
    niche_override: str = "auto",
) -> str:
    """Compose a natural, plain-text outreach draft without em-dashes or AI-slop."""
    greeting = get_time_greeting()
    clean_name = (name or "вас").replace("*", "").strip()
    niche_code = (
        detect_niche_code(f"{category} {query} {name}")
        if niche_override in ("auto", "")
        else niche_override
    )
    proof = _social_proof_phrase(rating, reviews)
    dom_low = (domain or website or "").lower()

    if niche_code == "direct":
        gap = (
            f"вместо сайта указана только ссылка на {domain or 'сервис записи'}"
            if has_website == "micro_site"
            else "вместо сайта стоит стандартная заглушка Яндекса"
            if has_website == "clients.site"
            else "своего сайта пока нет"
        )
        return (
            f"{greeting} Нашёл «{clean_name}» на Яндекс Картах, вижу, что {gap}. "
            "Подскажите, рассматриваете запуск нормального сайта под заявки или сейчас хватает карт?"
        )

    pb = PLAYBOOKS.get(niche_code)
    if not pb:
        gap = (
            f"сейчас вместо сайта стоит мини-страница ({domain or 'Taplink/Dikidi'})"
            if has_website == "micro_site"
            else "сейчас стоит стандартная заглушка Яндекса"
            if has_website == "clients.site"
            else "своего сайта в профиле пока нет"
        )
        return (
            f"{greeting} Увидел «{clean_name}» на Яндекс Картах{proof}, заметил, что {gap}. "
            "Я делаю быстрые сайты и ботов для приёма заявок без лишних накруток. Интересно посмотреть пару примеров?"
        )

    if has_website == "micro_site":
        if "dikidi" in dom_low or "yclients" in dom_low:
            micro_note = (
                f"Заметил, что вместо сайта у вас стоит только ссылка на {domain or 'Dikidi'}. "
                f"Для постоянных клиентов это удобно, но {pb.audience_pain}."
            )
        else:
            micro_note = (
                f"Заметил, что вместо полноценного сайта стоит мини-страница ({domain or 'Taplink'}). "
                f"Для соцсетей это нормально, но {pb.audience_pain}."
            )
        return f"{greeting} Увидел «{clean_name}» на Яндекс Картах{proof}. {micro_note} Могу сделать {pb.offer}. {pb.cta}"

    if has_website == "clients.site":
        return (
            f"{greeting} Нашёл «{clean_name}» на Яндекс Картах{proof}. Вместо нормального сайта сейчас стоит стандартная заглушка Яндекса, "
            f"хотя {pb.audience_pain}. Могу собрать {pb.offer}. {pb.cta}"
        )

    if has_website == "yes":
        issue = (analysis_summary or "есть что улучшить по мобильной версии и приёму заявок").replace("—", "-")
        return (
            f"{greeting} Зашёл на сайт «{clean_name}»{proof}, {issue}. "
            f"В вашей сфере важно не терять людей с телефона. Могу доделать {pb.offer}. {pb.cta}"
        )

    return (
        f"{greeting} Нашёл «{clean_name}» на Яндекс Картах{proof}. Вижу, что своего сайта пока нет, "
        f"а {pb.audience_pain}. Могу сделать {pb.offer}. {pb.cta}"
    )


def list_playbooks_meta() -> list[dict[str, Any]]:
    return [
        {"code": pb.code, "label": pb.label, "offer": pb.offer}
        for pb in PLAYBOOKS.values()
    ]
