import random
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from scrapling.fetchers import StealthySession

from app.core.config import WA_PROFILE_DIR
from app.core.logging import get_logger
from app.deduplication.normalizer import normalize_phone

logger = get_logger("enrichment.wa_web")
wa_lock = threading.Lock()


def is_wa_profile_ready() -> bool:
    p = Path(WA_PROFILE_DIR)
    return p.exists() and any(p.iterdir())


def _is_logged_in(pw_page: Any) -> bool:
    try:
        return bool(
            pw_page.locator('#side, div[aria-label*="Список чатов"], div[aria-label*="Chat list"]').count() > 0
        )
    except Exception:
        return False


def _has_invalid_phone_popup(pw_page: Any) -> bool:
    try:
        body_text = (pw_page.locator("body").inner_text(timeout=1500) or "").lower()
        return (
            "недействителен" in body_text
            or "shared via url is invalid" in body_text
            or "isn't on whatsapp" in body_text
            or "не зарегистрирован в whatsapp" in body_text
        )
    except Exception:
        return False


def _has_chat_composer(pw_page: Any) -> bool:
    try:
        return bool(pw_page.locator('#main footer div[contenteditable="true"]').count() > 0)
    except Exception:
        return False


def _wait_chat_or_invalid(pw_page: Any, timeout_sec: float = 25.0) -> str:
    """Wait until chat composer loads, invalid phone popup appears, or QR screen shows."""
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _has_invalid_phone_popup(pw_page):
            return "invalid"
        if _has_chat_composer(pw_page):
            return "ready"
        if pw_page.locator('canvas[aria-label*="Scan"], div[data-ref]').count() > 0:
            return "qr_required"
        pw_page.wait_for_timeout(600)
    return "timeout"


def open_wa_login(timeout_sec: int = 120) -> bool:
    """Open visible browser window for one-time WhatsApp Web QR scan."""
    if not wa_lock.acquire(blocking=False):
        raise RuntimeError("WhatsApp Web уже занят другой операцией, подожди пару секунд.")
    try:
        result = {"logged_in": False}

        def action(pw_page: Any) -> None:
            deadline = time.time() + timeout_sec
            while time.time() < deadline:
                if _is_logged_in(pw_page):
                    pw_page.wait_for_timeout(1500)
                    result["logged_in"] = True
                    return
                pw_page.wait_for_timeout(1000)

        with StealthySession(
            headless=False,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            user_data_dir=WA_PROFILE_DIR,
            timeout=45000,
        ) as session:
            session.fetch("https://web.whatsapp.com/", page_action=action, network_idle=False)

        return result["logged_in"]
    finally:
        wa_lock.release()


def check_wa_number_web(phone: str) -> bool:
    digits = normalize_phone(phone)
    if not digits:
        raise ValueError("Некорректный номер телефона")
    if not wa_lock.acquire(timeout=30):
        raise RuntimeError("WhatsApp Web занят, попробуй чуть позже.")
    try:
        outcome = {"state": "timeout"}

        def action(pw_page: Any) -> None:
            outcome["state"] = _wait_chat_or_invalid(pw_page, timeout_sec=25.0)

        with StealthySession(
            headless=True,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            user_data_dir=WA_PROFILE_DIR,
            timeout=35000,
        ) as session:
            session.fetch(
                f"https://web.whatsapp.com/send?phone={digits}",
                page_action=action,
                network_idle=False,
            )

        if outcome["state"] == "qr_required":
            raise RuntimeError("Нужно авторизоваться в WhatsApp Web (нажми «Подключить по QR»)")
        if outcome["state"] == "invalid":
            return False
        if outcome["state"] == "ready":
            return True
        raise RuntimeError("Не дождались ответа от WhatsApp Web (попробуй переподключить QR)")
    finally:
        wa_lock.release()


def send_wa_message_web(phone: str, message: str) -> None:
    digits = normalize_phone(phone)
    if not digits:
        raise ValueError("Некорректный номер телефона")
    if not wa_lock.acquire(timeout=30):
        raise RuntimeError("WhatsApp Web занят, попробуй чуть позже.")
    try:
        outcome = {"state": "timeout", "sent": False}
        url = f"https://web.whatsapp.com/send?phone={digits}&text={quote(message.strip())}"

        def action(pw_page: Any) -> None:
            st = _wait_chat_or_invalid(pw_page, timeout_sec=28.0)
            outcome["state"] = st
            if st != "ready":
                return

            pw_page.wait_for_timeout(800)
            send_btn = pw_page.locator(
                '#main footer button[aria-label*="Отправить"], '
                '#main footer button[aria-label*="Send"], '
                '#main footer span[data-icon="send"]'
            ).first
            if send_btn.count() > 0:
                send_btn.click()
            else:
                composer = pw_page.locator('#main footer div[contenteditable="true"]').first
                composer.press("Enter")
            pw_page.wait_for_timeout(2000)
            outcome["sent"] = True

        with StealthySession(
            headless=True,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            user_data_dir=WA_PROFILE_DIR,
            timeout=40000,
        ) as session:
            session.fetch(url, page_action=action, network_idle=False)

        if outcome["state"] == "qr_required":
            raise RuntimeError("Нужно авторизоваться в WhatsApp Web (нажми «Подключить по QR»)")
        if outcome["state"] == "invalid":
            raise ValueError("Этого номера нет в WhatsApp")
        if not outcome["sent"]:
            raise RuntimeError("Не удалось отправить сообщение через WhatsApp Web")
    finally:
        wa_lock.release()


def sync_wa_chats_web(targets: list[tuple[int, str]]) -> dict[int, dict[str, Any]]:
    """
    Check read receipts and incoming replies for a list of (company_id, phone_norm).
    Returns {company_id: {"read": bool, "reply": str}}.
    """
    if not targets:
        return {}
    if not wa_lock.acquire(timeout=10):
        raise RuntimeError("WhatsApp Web сейчас занят другой задачей.")
    try:
        results: dict[int, dict[str, Any]] = {}

        def check_all(pw_page: Any) -> None:
            # First ensure WA Web is logged in
            deadline = time.time() + 25.0
            while time.time() < deadline:
                if _is_logged_in(pw_page):
                    break
                if pw_page.locator('canvas[aria-label*="Scan"], div[data-ref]').count() > 0:
                    raise RuntimeError("Нужно авторизоваться в WhatsApp Web (нажми «Подключить по QR»)")
                pw_page.wait_for_timeout(700)

            for comp_id, digits in targets[:15]:
                if not digits:
                    continue
                pw_page.goto(f"https://web.whatsapp.com/send?phone={digits}", wait_until="domcontentloaded")
                st = _wait_chat_or_invalid(pw_page, timeout_sec=18.0)
                if st != "ready":
                    continue

                pw_page.wait_for_timeout(900)
                info = pw_page.evaluate(
                    """() => {
                        const rows = Array.from(document.querySelectorAll('#main div.message-in, #main div.message-out'));
                        if (!rows.length) return { read: false, reply: '' };
                        const last = rows[rows.length - 1];
                        if (last.classList.contains('message-in')) {
                            const txtEl = last.querySelector('span.selectable-text');
                            return { read: true, reply: (txtEl ? txtEl.innerText : '[сообщение]').trim() };
                        }
                        const dbl = last.querySelector('span[data-icon="msg-dblcheck"]');
                        const label = dbl ? (dbl.getAttribute('aria-label') || '') : '';
                        const color = dbl ? getComputedStyle(dbl).color : '';
                        const isRead = /прочитано|read/i.test(label) || /53,\\s*186|\\b83,\\s*189\\b/i.test(color);
                        return { read: isRead, reply: '' };
                    }"""
                )
                results[comp_id] = {
                    "read": bool(info.get("read")),
                    "reply": str(info.get("reply") or "")[:400],
                }
                pw_page.wait_for_timeout(int(random.uniform(1400, 2400)))

        with StealthySession(
            headless=True,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            user_data_dir=WA_PROFILE_DIR,
            timeout=45000,
        ) as session:
            session.fetch("https://web.whatsapp.com/", page_action=check_all, network_idle=False)

        return results
    finally:
        wa_lock.release()
