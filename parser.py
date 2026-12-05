import argparse
import csv
import random
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from scrapling.fetchers import StealthySession

from app.deduplication.normalizer import classify_website_status


ORG_URL_RE = re.compile(r"^https?://yandex\.[a-z.]+/maps/org/[^/]+/\d+/?$")

SOCIAL_PATTERNS = {
    "telegram": re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]+)", re.I),
    "whatsapp": re.compile(r"(?:https?://)?(?:wa\.me|api\.whatsapp\.com)/([^\s\"'<>]+)", re.I),
    "vk": re.compile(r"(?:https?://)?(?:vk\.com|vk\.ru)/([A-Za-z0-9_.]+)", re.I),
}

YANDEX_OWN_HANDLES = {"mapsyandex", "yandex", "yandex.maps", "yandexmaps"}


def is_captcha_page(url: str, html: str) -> bool:
    """Detect Yandex SmartCaptcha page without attempting any bypass."""
    lower_html = html.lower()
    return (
        "showcaptcha" in url.lower()
        or "smartcaptcha" in lower_html
        or "подтвердите, что запросы отправляли вы" in lower_html
    )


def wait_if_captcha(pw_page: Any, headless: bool) -> None:
    """Pause and let the user manually solve a captcha if one appears."""
    if not is_captcha_page(pw_page.url, pw_page.content()):
        return

    if headless:
        raise RuntimeError(
            "Яндекс выкатил SmartCaptcha в headless-режиме. "
            "Запусти без --headless, чтобы можно было пройти проверку руками."
        )

    print("\n[!] Яндекс показал SmartCaptcha. Пройди проверку руками в окне браузера и нажми Enter здесь...")
    input()
    pw_page.wait_for_timeout(1500)


def collect_org_urls(
    session: StealthySession,
    query: str,
    city: str,
    limit: int,
    headless: bool,
) -> list[str]:
    """Open Yandex Maps search, scroll the results sidebar, and collect /org/ URLs."""
    search_text = f"{city} {query}".strip()
    search_url = f"https://yandex.ru/maps/?text={quote(search_text)}"
    collected_urls: list[str] = []

    def scroll_and_collect(pw_page: Any) -> None:
        wait_if_captcha(pw_page, headless)

        # Wait for search results list to appear
        try:
            pw_page.wait_for_selector('a[href*="/org/"]', timeout=15000)
        except Exception:
            wait_if_captcha(pw_page, headless)
            pw_page.wait_for_selector('a[href*="/org/"]', timeout=10000)

        seen: set[str] = set()
        stagnant_rounds = 0

        while len(collected_urls) < limit and stagnant_rounds < 6:
            links = pw_page.eval_on_selector_all(
                'a[href*="/org/"]',
                "els => els.map(e => e.href.split('?')[0])",
            )
            before = len(collected_urls)
            for href in links:
                clean = href.rstrip("/") + "/"
                if ORG_URL_RE.match(clean) and clean not in seen:
                    seen.add(clean)
                    collected_urls.append(clean)
                    if len(collected_urls) >= limit:
                        break

            if len(collected_urls) == before:
                stagnant_rounds += 1
            else:
                stagnant_rounds = 0

            # Scroll the sidebar container (or fallback to mouse wheel over the list)
            scrolled = pw_page.evaluate(
                """() => {
                    const list = document.querySelector('.scroll__container')
                        || document.querySelector('.search-list-view__list')
                        || document.querySelector('[role="list"]');
                    if (list) {
                        list.scrollBy(0, 900);
                        return true;
                    }
                    return false;
                }"""
            )
            if not scrolled:
                pw_page.mouse.move(250, 450)
                pw_page.mouse.wheel(0, 900)

            pw_page.wait_for_timeout(1000 + random.randint(200, 600))
            wait_if_captcha(pw_page, headless)

    print(f"[*] Ищу на Яндекс.Картах: «{search_text}» (цель: до {limit} карточек)...")
    session.fetch(
        search_url,
        network_idle=False,
        wait=2500,
        page_action=scroll_and_collect,
    )
    print(f"[+] Собрал ссылок на карточки: {len(collected_urls)}")
    return collected_urls[:limit]


def first_text(page: Any, selectors: list[str], auto_save: bool = False) -> str:
    """Return the first non-empty stripped text matching any CSS selector."""
    for sel in selectors:
        try:
            el = page.css(sel, auto_save=auto_save)
            if el:
                txt = el.first.text.strip()
                if txt:
                    return txt
        except Exception:
            continue
    return ""


def parse_org_card(
    session: StealthySession,
    org_url: str,
    headless: bool,
) -> dict[str, str]:
    """Fetch a single organization card and extract contacts & website presence."""

    def check_page(pw_page: Any) -> None:
        wait_if_captcha(pw_page, headless)
        try:
            pw_page.wait_for_selector("h1", timeout=10000)
        except Exception:
            wait_if_captcha(pw_page, headless)

    page = session.fetch(
        org_url,
        network_idle=False,
        wait=1200,
        page_action=check_page,
    )

    name = first_text(
        page,
        ["h1.orgpage-header-view__header", "h1.card-title-view__title", "h1"],
        auto_save=True,
    )
    category = first_text(
        page,
        [
            ".orgpage-header-view__categories",
            "a.business-categories-view__category",
            "a[href*='/category/']",
        ],
    )
    address = first_text(
        page,
        [".business-contacts-view__address-link", '[itemprop="address"]', ".orgpage-header-view__address"],
        auto_save=True,
    )
    rating = first_text(
        page,
        [".business-rating-badge-view__rating-text", ".business-header-rating-view__text"],
    )
    reviews = first_text(
        page,
        [".business-rating-amount-view", ".business-header-rating-view__count"],
    )

    # Phone numbers
    phones: list[str] = []
    for a in page.css('a[href^="tel:"]'):
        href = a.attrib.get("href", "")
        num = href.replace("tel:", "").strip() or a.text.strip()
        if num and num not in phones:
            phones.append(num)
    if not phones:
        phone_txt = first_text(page, [".orgpage-phones-view__phone-number", ".card-phones-view__number"])
        if phone_txt:
            phones.append(phone_txt)

    # Website & social links
    websites: list[str] = []
    for a in page.css('.business-urls-view__link, .business-urls-view a[href^="http"]'):
        href = a.attrib.get("href", "").strip()
        text = a.text.strip()
        candidate = href or text
        if candidate and "yandex." not in candidate.lower() and candidate not in websites:
            websites.append(candidate)

    # Check external links on the card for messengers / socials (skipping Yandex's own accounts)
    all_hrefs = [a.attrib.get("href", "") for a in page.css("a[href]")]
    socials: dict[str, str] = {}
    for key, pattern in SOCIAL_PATTERNS.items():
        for href in all_hrefs:
            match = pattern.search(href)
            if match:
                handle = match.group(1).lower().strip("/")
                if handle not in YANDEX_OWN_HANDLES and not handle.startswith("yandex"):
                    socials[key] = match.group(0)
                    break

    # Filter out social-only links from websites if Yandex put VK/TG into URL block
    real_websites = [
        w for w in websites
        if not any(s in w.lower() for s in ("t.me/", "telegram.me/", "vk.com/", "vk.ru/", "wa.me/", "whatsapp.com/"))
    ]

    site_status = classify_website_status(real_websites)

    return {
        "name": name,
        "category": category,
        "rating": rating,
        "reviews": reviews,
        "phone": "; ".join(phones),
        "website": "; ".join(real_websites),
        "has_website": site_status,
        "telegram": socials.get("telegram", ""),
        "whatsapp": socials.get("whatsapp", ""),
        "vk": socials.get("vk", ""),
        "address": address,
        "yandex_url": org_url,
    }


def save_csv(rows: list[dict[str, str]], output_path: Path) -> None:
    """Save parsed leads to a UTF-8-SIG CSV file for clean Excel import."""
    fieldnames = [
        "name",
        "category",
        "rating",
        "reviews",
        "phone",
        "website",
        "has_website",
        "telegram",
        "whatsapp",
        "vk",
        "address",
        "yandex_url",
    ]
    with output_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def run_scrape(
    *,
    query: str,
    city: str = "Москва",
    limit: int = 30,
    include_all: bool = False,
    headless: bool = False,
    delay: float = 1.5,
    profile_dir: str = ".chrome_profile",
    on_urls_found: Any = None,
    on_card_parsed: Any = None,
) -> list[dict[str, str]]:
    """Run Yandex Maps scraping and optionally stream results via callbacks."""
    results: list[dict[str, str]] = []

    with StealthySession(
        headless=headless,
        locale="ru-RU",
        timezone_id="Europe/Moscow",
        user_data_dir=profile_dir,
        selector_config={"adaptive": True},
        timeout=30000,
    ) as session:
        org_urls = collect_org_urls(session, query, city, limit, headless)
        if on_urls_found:
            on_urls_found(len(org_urls))

        if not org_urls:
            print("[!] Ничего не нашлось. Проверь запрос или посмотри, что открылось в браузере.")
            return results

        for idx, url in enumerate(org_urls, start=1):
            print(f"[{idx}/{len(org_urls)}] Парсю: {url}")
            try:
                card = parse_org_card(session, url, headless)
            except Exception as exc:
                print(f"    [!] Ошибка на карточке: {exc}")
                if on_card_parsed:
                    on_card_parsed(idx, None, False)
                continue

            is_target = card["has_website"] in ("no", "clients.site", "micro_site")
            kept = include_all or is_target
            if kept:
                results.append(card)
                if card["has_website"] == "no":
                    status = "БЕЗ САЙТА"
                elif card["has_website"] == "clients.site":
                    status = f"ЗАГЛУШКА ЯНДЕКСА ({card['website']})"
                elif card["has_website"] == "micro_site":
                    status = f"МИНИ-САЙТ / TAPLINK ({card['website']})"
                else:
                    status = f"сайт: {card['website']}"
                print(f"    -> {card['name'] or 'Без названия'} | {status} | тел: {card['phone'] or '-'}")
            else:
                print(f"    -> {card['name'] or 'Без названия'} (пропущен, сайт есть: {card['website']})")

            if on_card_parsed:
                on_card_parsed(idx, card, kept)

            time.sleep(delay + random.uniform(0.3, 1.0))

    return results


def main() -> None:
    ap = argparse.ArgumentParser(description="Парсер организаций с Яндекс.Карт на Scrapling")
    ap.add_argument("--query", required=True, help="Ниша, например: кофейня, шиномонтаж")
    ap.add_argument("--city", default="Москва", help="Город, например: Казань")
    ap.add_argument("--limit", type=int, default=30, help="Сколько карточек проверить (по умолчанию 30)")
    ap.add_argument("--output", default="leads.csv", help="Путь к итоговому CSV")
    ap.add_argument("--all", action="store_true", help="Сохранять все карточки, а не только без сайта")
    ap.add_argument("--headless", action="store_true", help="Запуск без окна браузера")
    ap.add_argument("--delay", type=float, default=1.5, help="Базовая пауза между карточками в секундах")
    ap.add_argument("--profile-dir", default=".chrome_profile", help="Папка профиля для сохранения кук")
    args = ap.parse_args()

    results = run_scrape(
        query=args.query,
        city=args.city,
        limit=args.limit,
        include_all=args.all,
        headless=args.headless,
        delay=args.delay,
        profile_dir=args.profile_dir,
    )
    if not results:
        return

    output_path = Path(args.output)
    save_csv(results, output_path)
    print(f"\n[✓] Готово! Сохранено лидов: {len(results)} -> {output_path.resolve()}")


if __name__ == "__main__":
    main()
