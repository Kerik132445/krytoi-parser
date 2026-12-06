from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.analysis.ai_client import analyze_facts_with_ai
from app.analysis.analyzer import analyze_company, analyze_order
from app.core.database import Base, create_db_engine, get_db
from app.crm.service import delete_company_with_blacklist
from app.deduplication.normalizer import (
    classify_website_status,
    fuzzy_similarity,
    normalize_address,
    normalize_company_name,
    normalize_domain,
    normalize_phone,
)
from app.deduplication.service import (
    merge_companies,
    upsert_company_with_source,
    upsert_order_with_source,
)
from app.enrichment.service import enrich_company, enrich_order
from app.enrichment.vk import inspect_vk_group_html
from app.enrichment.website import inspect_website_html
from app.models.entities import DuplicateCandidate, Service, Setting, Source
from app.outreach.generator import generate_outreach_message, prepare_outreach_package
from app.scoring.scorer import save_scoring_weights, score_company, score_order
from app.sources.base import OrderSearchRequest
from app.sources.habr_freelance import HabrFreelanceSource, classify_order_category
from app.sources.rss_generic import parse_rss_items
import server


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test_leads.db"
    eng = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(bind=eng)
    SessionTesting = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    session = SessionTesting()

    session.add_all(
        [
            Source(code="yandex_maps", name="Яндекс.Карты", kind="business", adapter_type="yandex_maps"),
            Source(code="habr_freelance", name="Хабр", kind="opportunity", adapter_type="habr_freelance"),
            Source(code="manual", name="Manual", kind="business", adapter_type="manual"),
        ]
    )
    session.add_all(
        [
            Service(code="web_development", name="Веб-разработка", category="Web Development"),
            Service(code="telegram_bots", name="Telegram-боты", category="Telegram Bots"),
            Service(code="project_refinement", name="Доработка", category="Web Development"),
        ]
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        eng.dispose()


def test_normalizers():
    assert normalize_phone("+7 (999) 123-45-67") == "79991234567"
    assert normalize_phone("8-999-123-45-67") == "79991234567"
    assert normalize_phone("9991234567") == "79991234567"
    assert normalize_company_name('ООО «Ромашка Плюс»') == "ромашка плюс"
    assert normalize_domain("https://www.Example.RU/contacts?a=1") == "example.ru"
    assert normalize_address("г. Москва, ул. Ленина, д. 10") == "москва ленина 10"
    assert fuzzy_similarity('ООО "Улыбка"', "Стоматология Улыбка") >= 0.4


def test_dedup_exact_ambiguous_merge_and_blacklist(db_session):
    c1, created1, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Стоматология Дента",
            "city": "Москва",
            "phone": "+7 999 111-22-33",
            "address": "ул. Тверская, 1",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/denta/100/",
        },
        source_code="yandex_maps",
    )
    assert created1 is True

    # Exact phone match merges without creating second company
    c2, created2, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Дента Клиник",
            "city": "Москва",
            "phone": "8 (999) 111-22-33",
            "address": "ул. Тверская, 1, оф. 2",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/denta/200/",
        },
        source_code="yandex_maps",
    )
    assert created2 is False
    assert c2.id == c1.id
    assert "оф. 2" in c2.address

    # Ambiguous fuzzy match creates pending DuplicateCandidate instead of auto-merging
    c3, created3, dups = upsert_company_with_source(
        db_session,
        {
            "name": "Стоматология Дента Профи",
            "city": "Москва",
            "phone": "+7 999 555-66-77",
            "address": "ул. Тверская, 5",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/denta/300/",
        },
        source_code="yandex_maps",
    )
    assert created3 is True
    assert dups >= 1
    cand = db_session.query(DuplicateCandidate).filter_by(status="pending").first()
    assert cand is not None

    merged = merge_companies(db_session, c1.id, c3.id)
    assert merged.id == c1.id
    assert cand.status == "merged"

    # Blacklist prevents re-adding
    assert delete_company_with_blacklist(db_session, c1.id) is True
    db_session.flush()
    c4, created4, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Стоматология Дента",
            "city": "Москва",
            "phone": "+7 999 111-22-33",
            "primary_url": "https://yandex.ru/maps/org/denta/100/",
        },
        source_code="yandex_maps",
    )
    assert c4 is None and created4 is False


def test_analysis_scoring_and_outreach(db_session):
    comp, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Автосервис Мотор",
            "category": "Автосервис",
            "city": "Казань",
            "phone": "+7 917 000-11-22",
            "rating": "4.8",
            "reviews": "120 оценок",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/motor/555/",
        },
    )
    opps = analyze_company(db_session, comp)
    assert len(opps) >= 2  # website + telegram bot
    sc = score_company(db_session, comp)
    assert sc.total_score >= 70
    assert sc.tier == "hot"

    msg = generate_outreach_message(company=comp, opportunity=opps[0])
    assert "Автосервис Мотор" in msg


def test_rss_order_parsing_and_scoring(db_session):
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Нужен Telegram бот для записи в клинику</title>
        <link>https://example.com/orders/42</link>
        <description>Интеграция с CRM, бюджет 45000 руб. Подробное ТЗ готово.</description>
      </item>
    </channel></rss>"""
    items = parse_rss_items(xml, query="бот", limit=10)
    assert len(items) == 1
    assert items[0]["category"] == "telegram_bots"
    assert items[0]["budget_amount"] == 45000

    order, created = upsert_order_with_source(db_session, items[0], source_code="habr_freelance")
    assert created is True
    opp = analyze_order(db_session, order)
    assert opp.kind == "published_order"
    sc = score_order(db_session, order)
    assert sc.total_score >= 60
    assert classify_order_category("Настроить интеграцию AmoCRM и 1С") == "crm_integration"


def test_api_endpoints_integration(db_session):
    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    server.app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(server.app)
        assert client.get("/").status_code == 200
        assert client.get("/api/stats").status_code == 200
        assert client.get("/api/sources").status_code == 200
        assert client.get("/api/services").status_code == 200

        res = client.post(
            "/api/orders",
            json={
                "title": "Сделать FastAPI бэкенд",
                "category": "backend_development",
                "budget_text": "60 000 ₽",
                "budget_amount": 60000,
                "external_url": "https://example.com/orders/999",
            },
        )
        assert res.status_code == 200
        assert len(client.get("/api/orders").json()["orders"]) == 1
        assert len(client.get("/api/opportunities").json()["opportunities"]) == 1

        task_res = client.post("/api/crm/tasks", json={"title": "Проверить отклик"})
        assert task_res.status_code == 200
        assert len(client.get("/api/crm/tasks").json()["tasks"]) == 1
    finally:
        server.app.dependency_overrides.clear()


def test_website_analyzer_and_enrichment_hash_skip(db_session):
    html = """
    <html><head>
      <title>Стоматология Улыбка</title>
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <meta name="description" content="Лечение и имплантация зубов">
    </head><body>
      <a href="/uslugi">Наши услуги и цены</a>
      <a href="tel:+79990001122">Позвонить</a>
      <a href="https://t.me/ulybka_clinic">TG</a>
      <p>Email: info@ulybka.ru</p>
      <form><input type="text"></form>
    </body></html>
    """
    parsed = inspect_website_html(
        "https://ulybka.ru",
        html,
        http_status=200,
        has_https=True,
        response_time_ms=120,
    )
    assert parsed["has_https"] is True
    assert parsed["is_mobile_friendly"] is True
    assert parsed["has_form"] is True
    assert parsed["has_contacts"] is True
    assert parsed["has_services_page"] is True
    assert parsed["has_booking"] is False
    assert "no_online_booking" in parsed["signals"]
    assert parsed["email"] == "info@ulybka.ru"

    comp, _, _ = upsert_company_with_source(
        db_session,
        {"name": "Улыбка", "city": "Москва", "has_website": "no", "primary_url": "https://yandex.ru/maps/org/u/1/"},
    )
    _, changed1 = enrich_company(db_session, comp)
    _, changed2 = enrich_company(db_session, comp)
    assert changed1 is True
    assert changed2 is False  # Hash unchanged -> skipped re-check


def test_ai_analysis_mock_and_error_handling(db_session, monkeypatch):
    db_session.add(Setting(key="ai_api_key", value="test-key"))
    db_session.commit()

    class _FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    # 1. Valid AI response
    monkeypatch.setattr(
        "app.analysis.ai_client.request_with_retry",
        lambda *a, **kw: _FakeResp(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"opportunities": [{"service_code": "telegram_bots", "title": "Бот записи", "problem": "Нет онлайн-записи", "reasoning": "По данным карточки нет TG", "confidence": 0.72}], "uncertainty": "Неизвестна текущая загрузка администратора"}'
                        }
                    }
                ]
            },
        ),
    )
    res_ok = analyze_facts_with_ai(db_session, {"name": "Тест"})
    assert res_ok is not None
    assert res_ok["opportunities"][0]["service_code"] == "telegram_bots"

    # 2. AI endpoint failure handled safely without exception
    monkeypatch.setattr(
        "app.analysis.ai_client.request_with_retry",
        lambda *a, **kw: _FakeResp(500, {"error": "server error"}),
    )
    res_err = analyze_facts_with_ai(db_session, {"name": "Тест"})
    assert res_err is None


def test_configurable_scoring_and_outreach_package(db_session):
    save_scoring_weights(db_session, {"company": {"confirmed_need": 40}, "order": {"budget_presence": 35}})
    comp, _, _ = upsert_company_with_source(
        db_session,
        {"name": "Клиника Альфа", "city": "Казань", "phone": "+7 999 888-77-66", "has_website": "no", "primary_url": "https://yandex.ru/maps/org/a/2/"},
    )
    opps = analyze_company(db_session, comp)
    sc = score_company(db_session, comp)
    assert sc.total_score >= 40
    assert "вероятност" not in sc.explanation.lower()

    pkg = prepare_outreach_package(db_session, opps[0])
    assert pkg["draft"]
    assert len(pkg["offer_variants"]) == 3
    assert opps[0].status == "proposal_ready"


def test_source_unavailable_handling(monkeypatch):
    class _FailResp:
        status_code = 503
        text = "Service Unavailable"

        def raise_for_status(self):
            raise RuntimeError("HTTP 503")

    monkeypatch.setattr("app.sources.habr_freelance.request_with_retry", lambda *a, **kw: _FailResp())
    src = HabrFreelanceSource()
    with pytest.raises(RuntimeError):
        src.search(OrderSearchRequest(query="python", limit=5))


def test_micro_site_classification_and_outreach(db_session):
    assert classify_website_status("https://taplink.cc/bloom_nailstudio") == "micro_site"
    assert classify_website_status("https://dikidi.net/123456") == "micro_site"
    assert classify_website_status("https://dikidi.ru/ru/profile/test") == "micro_site"
    assert classify_website_status("https://bloom.clients.site") == "clients.site"
    assert classify_website_status("https://bloom-salon.ru") == "yes"
    assert classify_website_status("") == "no"

    comp, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Салоны красоты Bloom",
            "city": "Москва",
            "website": "https://taplink.cc/bloom_nailstudio",
            "primary_url": "https://yandex.ru/maps/org/bloom/777/",
        },
    )
    assert comp.has_website == "micro_site"
    opps = analyze_company(db_session, comp)
    assert any("мини-страницы" in o.title for o in opps)
    msg = generate_outreach_message(company=comp, opportunity=opps[0])
    assert "taplink.cc" in msg.lower()

    comp_dikidi, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Студия Маникюра",
            "city": "Москва",
            "website": "https://dikidi.net/98765",
            "primary_url": "https://yandex.ru/maps/org/dikidi_test/888/",
        },
    )
    assert comp_dikidi.has_website == "micro_site"
    msg_dikidi = generate_outreach_message(company=comp_dikidi)
    assert "dikidi.net" in msg_dikidi.lower()


def test_vk_group_website_extraction(db_session, monkeypatch):
    vk_html = """
    <html><head>
      <meta property="og:description" content="Салон красоты Bloom. Онлайн-запись и прайс!" />
    </head><body>
      <a href="/away.php?to=https%3A%2F%2Ftaplink.cc%2Fbloom_nailstudio&h=abc">Сайт</a>
      <a href="https://vk.com/bloom_nail">Группа</a>
    </body></html>
    """
    parsed = inspect_vk_group_html(vk_html)
    assert parsed["blocked_by_auth"] is False
    assert parsed["websites"] == ["https://taplink.cc/bloom_nailstudio"]

    class _FakeVkResp:
        status_code = 200
        text = vk_html

    monkeypatch.setattr("app.enrichment.vk.request_with_retry", lambda *a, **kw: _FakeVkResp())
    monkeypatch.setattr(
        "app.enrichment.website.request_with_retry",
        lambda *a, **kw: type("R", (), {"status_code": 200, "url": "https://taplink.cc/bloom_nailstudio", "text": "<html><title>Bloom</title></html>"})(),
    )

    comp, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Bloom",
            "city": "Москва",
            "vk": "https://vk.com/bloom_nail",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/bloom_vk/999/",
        },
    )
    analysis, changed = enrich_company(db_session, comp)
    assert changed is True
    assert comp.website == "https://taplink.cc/bloom_nailstudio"
    assert comp.has_website == "micro_site"
    assert analysis is not None


def test_reviews_count_affects_company_score(db_session):
    low_rev, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Точка Мало Отзывов",
            "city": "Москва",
            "rating": "4.9",
            "reviews": "2 отзыва",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/low/1001/",
        },
    )
    high_rev, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Точка Много Отзывов",
            "city": "Москва",
            "rating": "4.9",
            "reviews": "145 оценок",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/high/1002/",
        },
    )
    sc_low = score_company(db_session, low_rev)
    sc_high = score_company(db_session, high_rev)
    assert sc_high.total_score > sc_low.total_score
    assert "145 отз." in sc_high.explanation


def test_niche_playbooks_for_priority_verticals(db_session):
    from app.outreach.playbooks import compose_company_outreach, detect_niche_code

    assert detect_niche_code("Салон красоты Блум") == "beauty"
    assert detect_niche_code("Кофейня Зерно") == "coffee"
    assert detect_niche_code("Автосервис Мотор") == "auto_service"
    assert detect_niche_code("Стоматология Дента") == "medical"

    msg_beauty = compose_company_outreach(
        name="Nail Room",
        category="Салон красоты",
        has_website="micro_site",
        domain="dikidi.net",
        rating="4.9",
        reviews="85 оценок",
    )
    assert "dikidi.net" in msg_beauty
    assert "работы мастеров" in msg_beauty
    assert "—" not in msg_beauty
    assert "–" not in msg_beauty
    assert "Привет" not in msg_beauty

    msg_coffee = compose_company_outreach(name="Кофейня Утро", category="Кофейня", has_website="no")
    assert "меню" in msg_coffee
    assert "—" not in msg_coffee

    msg_auto = compose_company_outreach(name="СТО Гараж", category="Автосервис", has_website="no")
    assert "примерную цену" in msg_auto
    assert "—" not in msg_auto

    msg_med = compose_company_outreach(name="Клиника Плюс", category="Медцентр", has_website="clients.site")
    assert "врачей" in msg_med
    assert "—" not in msg_med


def test_status_sync_between_company_and_opportunities(db_session):
    from app.crm.service import update_company_crm, update_opportunity_crm

    comp, _, _ = upsert_company_with_source(
        db_session,
        {
            "name": "Салон Синхрон",
            "category": "Салон красоты",
            "city": "Москва",
            "has_website": "no",
            "primary_url": "https://yandex.ru/maps/org/sync/1111/",
        },
    )
    opps = analyze_company(db_session, comp)
    assert len(opps) >= 2

    # 1. Updating opportunity status syncs company and sibling opportunities
    update_opportunity_crm(db_session, opps[0].id, status="contacted")
    db_session.flush()
    assert comp.lead_status == "contacted"
    assert opps[1].status == "contacted"

    # 2. Updating company status syncs all linked opportunities
    update_company_crm(db_session, comp.id, lead_status="replied")
    db_session.flush()
    assert opps[0].status == "replied"
    assert opps[1].status == "replied"
