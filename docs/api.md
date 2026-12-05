# REST API LeadHunter

Сервер FastAPI предоставляет интерактивную документацию:
- **Swagger UI**: `http://127.0.0.1:8000/docs`
- **ReDoc**: `http://127.0.0.1:8000/redoc`

Все эндпоинты имеют префикс `/api` и делятся на актуальные (`app/api/routes_v2.py`) и совместимые legacy-маршруты (`app/api/routes_legacy.py`). Авторизация на уровне API отсутствует (локальная персональная платформа).

---

## 1. Поисковые задачи (Discovery)

### `POST /api/search-jobs`
Создаёт и запускает фоновую задачу поиска компаний или заказов.

**Тело запроса (`SearchJobCreateRequest`):**
```json
{
  "kind": "opportunity",
  "source_code": "habr_freelance",
  "query": "telegram бот",
  "city": "Москва",
  "category": "",
  "limit": 25,
  "include_all": false,
  "headless": true,
  "check_whatsapp": true,
  "require_contacts": false,
  "enrich_website": false,
  "use_ai": false,
  "site_filter": "all",
  "feed_url": ""
}
```
- Для `kind: "business"` поле `query` обязательно (иначе `400`).
- При попытке запустить дублирующую активную задачу (`fingerprint`) возвращается `409 Conflict`.

**Ответ (`200 OK`):**
```json
{
  "job_id": 12,
  "status": "queued"
}
```

### `POST /api/search-jobs/{job_id}/retry`
Повторный запуск задачи (например, после ошибки или перезапуска сервера).
- `404` — задача не найдена; `409` — уже выполняется аналогичная задача.
- **Ответ**: `{"job_id": 13, "status": "queued"}`.

### `GET /api/jobs`
Возвращает последние 15 поисковых задач (`SearchJob`), отсортированных по убыванию `id`.

**Ответ:**
```json
{
  "jobs": [
    {
      "id": 12,
      "kind": "opportunity",
      "source_code": "habr_freelance",
      "query": "telegram бот",
      "city": "Москва",
      "category": "",
      "target_limit": 25,
      "status": "done",
      "stage": "done",
      "found_urls": 10,
      "processed": 10,
      "saved_leads": 10,
      "duplicate_count": 0,
      "error": "",
      "created_at": "2026-12-05 13:10:00",
      "finished_at": "2026-12-05 13:10:05"
    }
  ]
}
```

### `POST /api/jobs` *(legacy)*
Упрощённый запуск задачи поиска компаний в `yandex_maps` (`JobCreateRequest`: `query`, `city`, `limit`, `include_all`, `headless`, `check_whatsapp`).

---

## 2. Компании (Companies / Leads)

### `GET /api/companies`
Список компаний с фильтрацией и сортировкой.
- **Query-параметры**:
  - `site_filter`: `all` | `targets` (`no`, `clients.site`, `micro_site`) | `no` | `clients.site` | `micro_site` | `yes`
  - `lead_status`: `all` или конкретный CRM-статус
  - `priority`: `all` | `high` | `medium` | `low`
  - `source_code`: `all` или код источника (`yandex_maps` и др.)
  - `service_code`: `all` или код услуги (`web_development`, `telegram_bots` и др.)
  - `sort_by`: `id_desc` | `score_desc` | `priority`
  - `search`: поиск по названию, категории, городу, запросу, адресу, телефону, домену
  - `city`: фильтр по городу
- **Ответ**: `{"companies": [...], "total": 42}`.

### `GET /api/companies/{company_id}`
Подробная карточка компании: профиль, `opportunities`, `evidences`, `sources`, `website_analysis`, последние 15 `interactions`, `tasks`, `score`, `tier`, `score_explanation`.

### `PATCH /api/companies/{company_id}`
Обновление CRM-полей компании (`LeadUpdateRequest`: `lead_status`, `priority`, `notes`). При изменении `lead_status` автоматически создаётся запись `Interaction`.
- **Ответ**: `{"ok": true}`.

### `POST /api/companies/{company_id}/analyze`
Запускает принудительное обогащение (`enrich_company(..., force=True)`), анализ (`analyze_company`) и скоринг (`score_company`).
- **Query-параметр**: `use_ai` (`bool`, по умолчанию `false`).
- **Ответ**:
```json
{
  "ok": true,
  "score": 82,
  "tier": "hot",
  "score_explanation": "Оценка качества лида 82/100 (hot): нет сайта (+30), публичные контакты (+15), 1 возм. (+5).",
  "opportunities_created": 1,
  "analysis_summary": "Нет сайта для HTTP-проверки"
}
```

### Legacy-маршруты для компаний
- `GET /api/leads` — аналог `/api/companies` (по умолчанию `site_filter=targets`), возвращает `{"leads": [...], "total": ...}`.
- `GET /api/leads/export` — экспорт отфильтрованных компаний в CSV (`;`-разделитель, `utf-8-sig`, файл `ymaps_leads.csv`).
- `PATCH /api/leads/{lead_id}` — обновление `lead_status` и `notes`.
- `DELETE /api/leads/{lead_id}` — удаление компании с добавлением её идентификаторов в таблицу `blacklist`.
- `POST /api/leads/{lead_id}/check-whatsapp` — проверка номера телефона через Green-API. Возвращает `{"ok": true, "wa_status": "yes", "exists_whatsapp": true}` (или `400`, если не заданы креды Green-API / нет телефона, `502` при ошибке API).

---

## 3. Заказы (Orders)

### `GET /api/orders`
Список заказов.
- **Query-параметры**: `category`, `status`, `priority`, `source_code`, `sort_by` (`id_desc` | `score_desc`), `search`.
- **Ответ**: `{"orders": [...], "total": ...}`.

### `GET /api/orders/{order_id}`
Детальная карточка заказа: описание, бюджет, дедлайн, `technologies`, `score`, `tier`, `score_explanation`, `opportunities`, `evidences`.

### `POST /api/orders`
Ручное добавление заказа (`OrderManualCreateRequest`: `title`, `description`, `category`, `budget_text`, `budget_amount`, `external_url`, `contact_info`). Сразу выполняются обогащение, анализ и скоринг.
- **Ответ**: `{"ok": true, "order_id": 5, "created": true}`.

### `POST /api/orders/{order_id}/analyze`
Принудительный перезапуск обогащения, анализа и скоринга заказа.
- **Query-параметр**: `use_ai` (`bool`, по умолчанию `false`).
- **Ответ**: `{"ok": true, "score": 75, "tier": "hot", "explanation": "...", "opportunity_id": 8}`.

### `PATCH /api/orders/{order_id}`
Обновление `status`, `priority`, `notes` (с логированием `Interaction` при смене статуса).

### `DELETE /api/orders/{order_id}`
Удаление заказа из базы.

---

## 4. Возможности и Outreach (Opportunities)

### `GET /api/opportunities`
Список выявленных возможностей.
- **Query-параметры**: `kind` (`all` | `business_need` | `published_order`), `status`, `priority`, `service_code`, `sort_by` (`id_desc` | `score_desc` | `confidence_desc`).
- **Ответ**: `{"opportunities": [...], "total": ...}`.

### `PATCH /api/opportunities/{opp_id}`
Обновление `status`, `priority`, `notes`, `outreach_draft`.

### `POST /api/opportunities/{opp_id}/outreach`
Генерация персонализированного черновика первого сообщения и 3 вариантов коммерческого предложения (`Старт / MVP`, `Оптимальный`, `Расширенный + поддержка`). Если статус возможности был `new`, он переводится в `proposal_ready`.
- **Query-параметр**: `template_kind` (`auto` | `food` | `service` | `direct`).
- **Ответ**:
```json
{
  "text": "Добрый день! Увидел «...» на Яндекс.Картах...",
  "opportunity_id": 1,
  "service_name": "Разработка сайтов и веб-приложений",
  "reasoning": "...",
  "draft": "Добрый день!...",
  "offer_variants": [
    {
      "tier": "Старт / MVP",
      "scope": "...",
      "timeline": "3–5 дней",
      "price_hint": "от 31 500 ₽"
    }
  ]
}
```

---

## 5. CRM: задачи, взаимодействия и дубликаты

### Задачи (`Task`)
- `GET /api/crm/tasks?status=all` (`all` | `open` | `done` | `cancelled`)
- `POST /api/crm/tasks` (`title`, `description`, `company_id`, `order_id`, `opportunity_id`)
- `PATCH /api/crm/tasks/{task_id}` (`status`, `title`)
- `DELETE /api/crm/tasks/{task_id}`

### Взаимодействия (`Interaction`)
- `GET /api/crm/interactions?limit=30`
- `POST /api/crm/interactions` (`company_id`, `order_id`, `opportunity_id`, `channel`, `kind`, `content`)

### Сомнительные дубликаты (`DuplicateCandidate`)
- `GET /api/duplicates` — список пар со статусом `pending`.
- `POST /api/duplicates/{cand_id}/merge` — объединяет `company_b` в `company_a` с переносом контактов, источников, возможностей, взаимодействий и задач.
- `POST /api/duplicates/{cand_id}/dismiss` — отклоняет пару (`status = "dismissed"`).

---

## 6. Планировщик, справочники, настройки и аналитика

### Планировщик (`APScheduler`)
- `GET /api/scheduler` — список всех расписаний (`ScheduledSearch`).
- `POST /api/scheduler` — создание расписания (`task_kind`: `search` | `recheck_companies` | `recheck_orders`, `interval_minutes` от `5` до `10080`).
- `PATCH /api/scheduler/{sched_id}/toggle` — включение/выключение расписания.
- `DELETE /api/scheduler/{sched_id}` — удаление расписания.

### Справочники и уведомления
- `GET /api/sources` — список источников из таблицы `sources`.
- `GET /api/services` — список IT-услуг из таблицы `services`.
- `GET /api/notifications` — последние 20 уведомлений.
- `POST /api/notifications/read-all` — отметить все уведомления прочитанными.

### Статистика (Dashboard)
- `GET /api/stats?daily_goal=20` — возвращает дневную цель и касания за сегодня (`today_touches`), распределение по статусам (`counts_by_status`), воронку за 7 дней (`week_stats`), `recent_activity`, блок `summary` и `analytics` (`by_source`, `by_service`).

### Настройки
- `GET /api/settings/scoring` и `POST /api/settings/scoring` — получение и сохранение весов скоринга для `company` и `order`.
- `GET /api/settings/ai` и `POST /api/settings/ai` — настройки OpenAI-совместимого API (`ai_api_url`, `ai_api_key`, `ai_model`, `ai_daily_limit`; ключ не возвращается в открытом виде — только `has_api_key`).
- `GET /api/settings/whatsapp` и `POST /api/settings/whatsapp` — настройки Green-API (`green_api_url`, `green_id_instance`, `green_api_token`; токен маскируется флагом `has_token`).
