import csv
import io
import re
import sqlite3
from pathlib import Path
from typing import Any


DB_PATH = Path(__file__).resolve().parent / "leads.db"


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query TEXT NOT NULL,
                city TEXT NOT NULL,
                target_limit INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                found_urls INTEGER NOT NULL DEFAULT 0,
                processed INTEGER NOT NULL DEFAULT 0,
                saved_leads INTEGER NOT NULL DEFAULT 0,
                error TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                finished_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER,
                query TEXT DEFAULT '',
                city TEXT DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                category TEXT DEFAULT '',
                rating TEXT DEFAULT '',
                reviews TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                website TEXT DEFAULT '',
                has_website TEXT NOT NULL DEFAULT 'no',
                telegram TEXT DEFAULT '',
                whatsapp TEXT DEFAULT '',
                vk TEXT DEFAULT '',
                address TEXT DEFAULT '',
                yandex_url TEXT NOT NULL UNIQUE,
                lead_status TEXT NOT NULL DEFAULT 'new',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY(job_id) REFERENCES jobs(id)
            );
            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                old_status TEXT DEFAULT '',
                new_status TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY(lead_id) REFERENCES leads(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS blacklist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                yandex_url TEXT DEFAULT '',
                phone_norm TEXT DEFAULT '',
                name_norm TEXT DEFAULT '',
                city_norm TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
            """
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(leads)").fetchall()}
        if "wa_status" not in cols:
            conn.execute("ALTER TABLE leads ADD COLUMN wa_status TEXT NOT NULL DEFAULT ''")
        if "last_reply" not in cols:
            conn.execute("ALTER TABLE leads ADD COLUMN last_reply TEXT NOT NULL DEFAULT ''")
        deduplicate_existing_leads(conn)


def create_job(query: str, city: str, target_limit: int, db_path: Path = DB_PATH) -> int:
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO jobs (query, city, target_limit, status) VALUES (?, ?, ?, 'running')",
            (query, city, target_limit),
        )
        return int(cur.lastrowid)


def update_job(
    job_id: int,
    *,
    status: str | None = None,
    found_urls: int | None = None,
    processed: int | None = None,
    saved_leads: int | None = None,
    error: str | None = None,
    finished: bool = False,
    db_path: Path = DB_PATH,
) -> None:
    fields: list[str] = []
    values: list[Any] = []
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if found_urls is not None:
        fields.append("found_urls = ?")
        values.append(found_urls)
    if processed is not None:
        fields.append("processed = ?")
        values.append(processed)
    if saved_leads is not None:
        fields.append("saved_leads = ?")
        values.append(saved_leads)
    if error is not None:
        fields.append("error = ?")
        values.append(error)
    if finished:
        fields.append("finished_at = datetime('now', 'localtime')")
    if not fields:
        return
    values.append(job_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", values)


def _norm_text(value: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", (value or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _norm_phone(value: str) -> str:
    first = (value or "").split(";")[0]
    digits = re.sub(r"\D", "", first)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return digits if len(digits) >= 10 else ""


def _norm_social(value: str) -> str:
    s = (value or "").strip().lower()
    if not s:
        return ""
    s = re.sub(r"^https?://(www\.)?", "", s)
    return s.split("?")[0].rstrip("/")


def _merge_addresses(existing_addr: str, new_addr: str) -> str:
    parts = [p.strip() for p in (existing_addr or "").split(" | ") if p.strip()]
    cand = (new_addr or "").strip()
    if cand and cand not in parts:
        parts.append(cand)
    return " | ".join(parts)


def _leads_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.get("yandex_url") and a.get("yandex_url") == b.get("yandex_url"):
        return True
    pa, pb = _norm_phone(a.get("phone", "")), _norm_phone(b.get("phone", ""))
    if pa and pb and pa == pb:
        return True
    for field in ("telegram", "vk", "whatsapp"):
        sa, sb = _norm_social(a.get(field, "")), _norm_social(b.get(field, ""))
        if sa and sb and sa == sb:
            return True
    na, nb = _norm_text(a.get("name", "")), _norm_text(b.get("name", ""))
    ca, cb = _norm_text(a.get("city", "")), _norm_text(b.get("city", ""))
    if na and nb and na == nb and (not ca or not cb or ca == cb):
        return True
    return False


def _merge_lead_into(conn: sqlite3.Connection, target: dict[str, Any], incoming: dict[str, Any]) -> None:
    merged_addr = _merge_addresses(target.get("address", ""), incoming.get("address", ""))
    merged_phone = target.get("phone") or incoming.get("phone", "")
    merged_tg = target.get("telegram") or incoming.get("telegram", "")
    merged_wa = target.get("whatsapp") or incoming.get("whatsapp", "")
    merged_vk = target.get("vk") or incoming.get("vk", "")
    merged_site = target.get("website") or incoming.get("website", "")
    merged_wa_status = target.get("wa_status") or incoming.get("wa_status", "")
    merged_notes = target.get("notes") or incoming.get("notes", "")
    if target.get("notes") and incoming.get("notes") and incoming["notes"] not in target["notes"]:
        merged_notes = f"{target['notes']}; {incoming['notes']}"

    conn.execute(
        """
        UPDATE leads SET
            phone = ?,
            telegram = ?,
            whatsapp = ?,
            vk = ?,
            website = ?,
            address = ?,
            wa_status = ?,
            notes = ?,
            updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (
            merged_phone,
            merged_tg,
            merged_wa,
            merged_vk,
            merged_site,
            merged_addr,
            merged_wa_status,
            merged_notes,
            target["id"],
        ),
    )
    target["phone"] = merged_phone
    target["telegram"] = merged_tg
    target["whatsapp"] = merged_wa
    target["vk"] = merged_vk
    target["website"] = merged_site
    target["address"] = merged_addr
    target["wa_status"] = merged_wa_status
    target["notes"] = merged_notes


def deduplicate_existing_leads(conn: sqlite3.Connection) -> int:
    """Merge existing branch duplicates in leads table, keeping active CRM status."""
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM leads
            ORDER BY
                CASE WHEN lead_status != 'new' THEN 0 ELSE 1 END,
                CASE WHEN notes != '' THEN 0 ELSE 1 END,
                id ASC
            """
        ).fetchall()
    ]
    kept: list[dict[str, Any]] = []
    merged_count = 0
    for row in rows:
        match = next((k for k in kept if _leads_match(k, row)), None)
        if match:
            _merge_lead_into(conn, match, row)
            conn.execute(
                "UPDATE activity_log SET lead_id = ? WHERE lead_id = ?",
                (match["id"], row["id"]),
            )
            conn.execute("DELETE FROM leads WHERE id = ?", (row["id"],))
            merged_count += 1
        else:
            kept.append(row)
    return merged_count


def is_blacklisted(conn: sqlite3.Connection, card: dict[str, Any], city: str = "") -> bool:
    y_url = card.get("yandex_url", "")
    phone_n = _norm_phone(card.get("phone", ""))
    name_n = _norm_text(card.get("name", ""))
    city_n = _norm_text(city or card.get("city", ""))

    for row in conn.execute("SELECT yandex_url, phone_norm, name_norm, city_norm FROM blacklist").fetchall():
        if y_url and row["yandex_url"] and y_url == row["yandex_url"]:
            return True
        if phone_n and row["phone_norm"] and phone_n == row["phone_norm"]:
            return True
        if name_n and row["name_norm"] and name_n == row["name_norm"]:
            if not row["city_norm"] or not city_n or row["city_norm"] == city_n:
                return True
    return False


def upsert_lead(
    card: dict[str, str],
    *,
    job_id: int | None = None,
    query: str = "",
    city: str = "",
    db_path: Path = DB_PATH,
) -> tuple[int | None, str]:
    incoming = {
        "city": city,
        "name": card.get("name", ""),
        "category": card.get("category", ""),
        "rating": card.get("rating", ""),
        "reviews": card.get("reviews", ""),
        "phone": card.get("phone", ""),
        "website": card.get("website", ""),
        "has_website": card.get("has_website", "no"),
        "telegram": card.get("telegram", ""),
        "whatsapp": card.get("whatsapp", ""),
        "vk": card.get("vk", ""),
        "address": card.get("address", ""),
        "yandex_url": card["yandex_url"],
    }
    with get_conn(db_path) as conn:
        if is_blacklisted(conn, incoming, city):
            return None, ""

        existing_rows = [dict(r) for r in conn.execute("SELECT * FROM leads ORDER BY id ASC").fetchall()]
        match = next((r for r in existing_rows if _leads_match(r, incoming)), None)
        if match:
            _merge_lead_into(conn, match, incoming)
            return int(match["id"]), str(match.get("wa_status") or "")

        cur = conn.execute(
            """
            INSERT INTO leads (
                job_id, query, city, name, category, rating, reviews,
                phone, website, has_website, telegram, whatsapp, vk, address, yandex_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                query,
                city,
                incoming["name"],
                incoming["category"],
                incoming["rating"],
                incoming["reviews"],
                incoming["phone"],
                incoming["website"],
                incoming["has_website"],
                incoming["telegram"],
                incoming["whatsapp"],
                incoming["vk"],
                incoming["address"],
                incoming["yandex_url"],
            ),
        )
        return int(cur.lastrowid), ""


def list_leads(
    *,
    site_filter: str = "targets",
    lead_status: str = "all",
    search: str = "",
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if site_filter == "targets":
        clauses.append("has_website IN ('no', 'clients.site')")
    elif site_filter == "no":
        clauses.append("has_website = 'no'")
    elif site_filter == "clients.site":
        clauses.append("has_website = 'clients.site'")

    if lead_status and lead_status != "all":
        clauses.append("lead_status = ?")
        params.append(lead_status)

    if search.strip():
        like = f"%{search.strip()}%"
        clauses.append("(name LIKE ? OR category LIKE ? OR city LIKE ? OR query LIKE ? OR address LIKE ? OR phone LIKE ?)")
        params.extend([like, like, like, like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM leads {where_sql} ORDER BY id DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def update_lead_crm(
    lead_id: int,
    *,
    lead_status: str | None = None,
    notes: str | None = None,
    db_path: Path = DB_PATH,
) -> bool:
    fields: list[str] = []
    values: list[Any] = []
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT lead_status FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if not row:
            return False
        old_status = row["lead_status"]

        if lead_status is not None:
            fields.append("lead_status = ?")
            values.append(lead_status)
        if notes is not None:
            fields.append("notes = ?")
            values.append(notes)
        if not fields:
            return False

        fields.append("updated_at = datetime('now', 'localtime')")
        values.append(lead_id)
        cur = conn.execute(f"UPDATE leads SET {', '.join(fields)} WHERE id = ?", values)

        if lead_status is not None and lead_status != old_status:
            conn.execute(
                "INSERT INTO activity_log (lead_id, old_status, new_status) VALUES (?, ?, ?)",
                (lead_id, old_status, lead_status),
            )
        return cur.rowcount > 0


def get_dashboard_stats(daily_goal: int = 20, db_path: Path = DB_PATH) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        today_touches = conn.execute(
            """
            SELECT COUNT(DISTINCT lead_id) AS cnt
            FROM activity_log
            WHERE date(created_at) = date('now', 'localtime')
              AND new_status IN ('contacted', 'waiting', 'interested', 'client')
            """
        ).fetchone()["cnt"]

        status_rows = conn.execute(
            "SELECT lead_status, COUNT(*) AS cnt FROM leads GROUP BY lead_status"
        ).fetchall()
        counts_by_status = {r["lead_status"]: r["cnt"] for r in status_rows}

        week_rows = conn.execute(
            """
            SELECT new_status, COUNT(DISTINCT lead_id) AS cnt
            FROM activity_log
            WHERE created_at >= datetime('now', 'localtime', '-7 days')
            GROUP BY new_status
            """
        ).fetchall()
        week_stats = {r["new_status"]: r["cnt"] for r in week_rows}

        recent = conn.execute(
            """
            SELECT a.id, a.lead_id, a.old_status, a.new_status, a.created_at, l.name, l.city
            FROM activity_log a
            JOIN leads l ON l.id = a.lead_id
            ORDER BY a.id DESC
            LIMIT 12
            """
        ).fetchall()

    return {
        "daily_goal": daily_goal,
        "today_touches": today_touches,
        "counts_by_status": counts_by_status,
        "week_stats": week_stats,
        "recent_activity": [dict(r) for r in recent],
    }


def delete_lead(lead_id: int, db_path: Path = DB_PATH) -> bool:
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT yandex_url, phone, name, city FROM leads WHERE id = ?",
            (lead_id,),
        ).fetchone()
        if not row:
            return False
        conn.execute(
            """
            INSERT INTO blacklist (yandex_url, phone_norm, name_norm, city_norm)
            VALUES (?, ?, ?, ?)
            """,
            (
                row["yandex_url"] or "",
                _norm_phone(row["phone"] or ""),
                _norm_text(row["name"] or ""),
                _norm_text(row["city"] or ""),
            ),
        )
        cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
        return cur.rowcount > 0


def get_lead(lead_id: int, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return dict(row) if row else None


def update_lead_wa_status(lead_id: int, wa_status: str, db_path: Path = DB_PATH) -> bool:
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "UPDATE leads SET wa_status = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
            (wa_status, lead_id),
        )
        return cur.rowcount > 0


def sync_incoming_wa_replies(
    incoming_by_phone: dict[str, str],
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    """Match incoming WhatsApp messages by normalized phone and promote contacted/waiting leads."""
    if not incoming_by_phone:
        return []
    updated_leads: list[dict[str, Any]] = []
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT id, name, phone, lead_status, last_reply FROM leads").fetchall()
        for row in rows:
            phone_n = _norm_phone(row["phone"] or "")
            if not phone_n or phone_n not in incoming_by_phone:
                continue
            reply_text = incoming_by_phone[phone_n]
            old_status = row["lead_status"]
            new_status = "interested" if old_status in ("contacted", "waiting") else old_status
            if reply_text == (row["last_reply"] or "") and new_status == old_status:
                continue

            conn.execute(
                """
                UPDATE leads
                SET lead_status = ?, last_reply = ?, wa_status = 'yes', updated_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (new_status, reply_text, row["id"]),
            )
            if new_status != old_status:
                conn.execute(
                    "INSERT INTO activity_log (lead_id, old_status, new_status) VALUES (?, ?, ?)",
                    (row["id"], old_status, new_status),
                )
            updated_leads.append({"id": row["id"], "name": row["name"], "new_status": new_status})
    return updated_leads


def get_settings(keys: list[str], db_path: Path = DB_PATH) -> dict[str, str]:
    if not keys:
        return {}
    placeholders = ",".join("?" for _ in keys)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({placeholders})",
            keys,
        ).fetchall()
        result = {k: "" for k in keys}
        for r in rows:
            result[r["key"]] = r["value"]
        return result


def set_settings(values: dict[str, str], db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        for k, v in values.items():
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (k, v),
            )


def list_jobs(limit: int = 10, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def export_leads_csv(rows: list[dict[str, Any]]) -> bytes:
    fieldnames = [
        "id",
        "city",
        "query",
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
        "lead_status",
        "notes",
        "yandex_url",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, delimiter=";", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")
