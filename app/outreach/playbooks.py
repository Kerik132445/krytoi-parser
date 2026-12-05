from dataclasses import dataclass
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
        audience_pain="клиентки перед записью почти всегда ищут работы мастеров и понятный прайс, а без своего сайта часть заявок уходит конкурентам и агрегаторам",
        offer="аккуратный сайт с портфолио работ, прайсом и записью в 2 клика",
        cta="Скинуть пару примеров?",
    ),
    "coffee": NichePlaybook(
        code="coffee",
        label="Кофейни / еда",
        keywords=(
            "кофе", "кофейн", "кафе", "пекар", "кондитер", "ресторан",
            "пицц", "суши", "достав", "кулинар", "бистро",
        ),
        audience_pain="гости с телефона хотят за 5 секунд глянуть меню с ценами, фотки и кнопку предзаказа/брони, а не искать посты в соцсетях",
        offer="лёгкий мобильный сайт-меню с кнопкой предзаказа или брони стола",
        cta="Скинуть 2–3 примера?",
    ),
    "auto_service": NichePlaybook(
        code="auto_service",
        label="Автосервисы / СТО",
        keywords=(
            "автосервис", "авторемонт", "шино", "детейлинг", "мойк",
            "кузов", "ремонт авто", "гараж", "тюнинг", "автомастер",
        ),
        audience_pain="в автосервисе клиенту важно быстро понять вилку цен по своей проблеме и занять окно без долгих созвонов, а без сайта трафик из поиска забирают конкуренты",
        offer="понятный сайт с прайсом по услугам и быстрой записью / оценкой по фото",
        cta="Показать пару похожих проектов?",
    ),
    "medical": NichePlaybook(
        code="medical",
        label="Медцентры / стоматологии",
        keywords=(
            "мед", "клиник", "стоматолог", "дента", "врач", "здоров",
            "анализ", "диагност", "остеопат", "терап",
        ),
        audience_pain="в медицине пациенты перед звонком почти всегда проверяют врачей, лицензии и цены на конкретные услуги, и без полноценного сайта часть первичных обращений уходит в другие клиники",
        offer="аккуратный сайт с карточками врачей, понятным прайсом и онлайн-записью",
        cta="Отправить пару примеров?",
    ),
}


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
        return f" (рейтинг {rating} и {rev_cnt} отзывов — клиенты вас явно любят)"
    if rev_cnt >= 15:
        return f" (вижу {rev_cnt} отзывов — точка живая)"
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
    """Compose a niche-targeted outreach draft using pain + site situation + social proof."""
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
            f"вместо сайта стоит ссылка на {domain or 'сервис записи'}"
            if has_website == "micro_site"
            else "вместо сайта стоит заглушка Яндекса"
            if has_website == "clients.site"
            else "своего сайта пока нет"
        )
        return (
            f"Добрый день! Нашёл «{clean_name}» на Яндекс.Картах — вижу, что {gap}. "
            "Подскажите, вообще рассматриваете запуск нормального сайта под заявки или сейчас хватает карт?"
        )

    pb = PLAYBOOKS.get(niche_code)
    if not pb:
        gap = (
            f"стоит мини-страница ({domain or 'Taplink/Dikidi'})"
            if has_website == "micro_site"
            else "стоит стандартная заглушка Яндекса"
            if has_website == "clients.site"
            else "своего сайта в профиле пока нет"
        )
        return (
            f"Добрый день! Увидел «{clean_name}» на Яндекс.Картах{proof}, но {gap}. "
            "Занимаюсь разработкой быстрых сайтов и ботов для заявок без агентских накруток. Интересно глянуть пару примеров?"
        )

    if has_website == "micro_site":
        if "dikidi" in dom_low or "yclients" in dom_low:
            micro_note = (
                f"сейчас у вас указана только ссылка на {domain or 'Dikidi'}. "
                f"Для записи постоянных клиентов это удобно, но {pb.audience_pain}"
            )
        else:
            micro_note = (
                f"сейчас вместо полноценного сайта стоит мини-страница ({domain or 'Taplink'}). "
                f"Для соцсетей это норм, но {pb.audience_pain}"
            )
        return f"Привет! Увидел «{clean_name}» на Яндекс.Картах{proof} — {micro_note}. Могу сделать {pb.offer}. {pb.cta}"

    if has_website == "clients.site":
        return (
            f"Привет! Нашёл «{clean_name}» на Яндекс.Картах{proof} — вместо нормального сайта сейчас стоит стандартная заглушка Яндекса. "
            f"При этом {pb.audience_pain}. Могу собрать {pb.offer}. {pb.cta}"
        )

    if has_website == "yes":
        issue = analysis_summary or "есть точки роста по мобильной версии и скорости приёма заявок"
        return (
            f"Привет! Заглянул на сайт «{clean_name}»{proof} — {issue}. "
            f"В вашей нише важно не терять мобильный трафик: могу докрутить {pb.offer}. {pb.cta}"
        )

    return (
        f"Привет! Нашёл «{clean_name}» на Яндекс.Картах{proof} — своего сайта пока нет. "
        f"А в вашей сфере {pb.audience_pain}. Могу собрать {pb.offer}. {pb.cta}"
    )


def list_playbooks_meta() -> list[dict[str, Any]]:
    return [
        {"code": pb.code, "label": pb.label, "offer": pb.offer}
        for pb in PLAYBOOKS.values()
    ]
