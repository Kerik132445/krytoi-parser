# Формат данных и схема базы данных LeadHunter

Проект использует **SQLite** (в режиме `WAL` с включёнными внешними ключами `PRAGMA foreign_keys=ON` и `busy_timeout=5000`) через **SQLAlchemy 2.0** и миграции **Alembic**.

Все ORM-модели описаны в файле [app/models/entities.py](../app/models/entities.py).

## ER-диаграмма основных сущностей

```mermaid
erDiagram
    sources ||--o{ source_records : "фиксирует"
    sources ||--o{ orders : "поставляет"
    search_jobs ||--o{ companies : "находит"
    search_jobs ||--o{ orders : "собирает"

    companies ||--o{ contacts : "имеет"
    companies ||--o{ source_records : "связана с"
    companies ||--o{ opportunities : "порождает"
    companies ||--o{ evidences : "подтверждается"
    companies ||--o{ scores : "оценивается"
    companies ||--o{ analysis_results : "анализ сайта"
    companies ||--o{ interactions : "история"
    companies ||--o{ tasks : "задачи"

    orders ||--o{ contacts : "имеет"
    orders ||--o{ source_records : "связан с"
    orders ||--o{ opportunities : "порождает"
    orders ||--o{ evidences : "подтверждается"
    orders ||--o{ scores : "оценивается"
    orders ||--o{ analysis_results : "результаты"
    orders ||--o{ interactions : "история"
    orders ||--o{ tasks : "задачи"

    services ||--o{ opportunities : "категоризирует"
    opportunities ||--o{ evidences : "обоснована"
    opportunities ||--o{ scores : "имеет"
    opportunities ||--o{ interactions : "история"
    opportunities ||--o{ tasks : "задачи"
    opportunities ||--o{ notifications : "уведомляет"
```

## Описание таблиц

### 1. `companies` — Карточки компаний
Основная сущность для B2B-лидов, найденных через справочники (Яндекс.Карты) или добавленных при слиянии.
- **Идентификация и поиск**: `id`, `legacy_lead_id`, `search_job_id` (FK -> `search_jobs.id`), `primary_url`, `query`, `city`, `city_norm`.
- **Профиль**: `name`, `name_norm`, `category`, `address`, `address_norm`, `rating`, `reviews`, `description`, `services_text`.
- **Контакты и сайт**: `phone`, `phone_norm`, `website`, `domain`, `has_website` (`no` | `clients.site` | `micro_site` | `yes`), `telegram`, `whatsapp`, `vk`, `email`, `wa_status` (`""` | `yes` | `no`).
- **CRM и обогащение**: `lead_status`, `priority` (`high` | `medium` | `low`), `notes`, `confidence`, `data_hash` (SHA-256 срез первых 16 символов для пропуска повторного обогащения без изменений), `last_checked_at`, `created_at`, `updated_at`.

### 2. `orders` — Опубликованные заказы на IT-услуги
Заказы с фриланс-бирж, RSS/Atom-лент или добавленные вручную.
- **Основные поля**: `id`, `search_job_id` (FK), `source_id` (FK -> `sources.id`), `title`, `description`, `category`, `budget_text`, `budget_amount`, `currency`, `city`, `client_name`, `contact_info`.
- **Внешние ссылки**: `external_id`, `external_url` (уникальный), `published_at`.
- **Обогащение и CRM**: `status`, `priority`, `notes`, `tags_json`, `technologies_json`, `deadline_text`, `is_actual`, `data_hash`, `last_checked_at`, `confidence`.

### 3. `contacts` — Нормализованные контакты
Единый реестр контактов, привязанных к `company_id` или `order_id`.
- **Поля**: `id`, `company_id`, `order_id`, `kind` (`phone` | `email` | `telegram` | `whatsapp` | `vk` | `website`), `raw_value`, `normalized_value`, `label`, `is_primary`, `verified_status`, `created_at`.

### 4. `sources` и `source_records` — Источники и сырые записи
- `sources`: справочник адаптеров (`code`, `name`, `kind` = `business` | `opportunity`, `adapter_type`, `base_url`, `config_json`, `enabled`, `rate_limit_sec`).
- `source_records`: связывает `source_id` с `company_id` или `order_id`, хранит `external_id`, `external_url` (уникальность пары `source_id + external_url`), `raw_payload_json`, `fetched_at`.

### 5. `services` — Каталог IT-услуг
Справочник направлений услуг для классификации потребностей (`web_development`, `backend_development`, `telegram_bots`, `automation`, `crm_integration`, `integrations`, `ai_assistants`, `data_processing`, `tech_support`, `project_refinement`).
- **Поля**: `id`, `code`, `name`, `category`, `description`, `default_pitch`, `keywords_json`, `enabled`.

### 6. `opportunities` — Выявленные возможности сотрудничества
Объединяет потребности бизнеса (`kind = "business_need"`) и опубликованные заказы (`kind = "published_order"`).
- **Связи**: `company_id`, `order_id`, `service_id`.
- **Поля**: `title`, `summary`, `status`, `priority`, `estimated_budget`, `confidence` (0.1–1.0), `reasoning`, `source_urls_json`, `analysis_level` (`rule` | `ai`), `offer_variants_json` (3 тарифа КП), `outreach_draft`, `notes`.

### 7. `evidences` — Доказательства и сигналы
Конкретные факты, на основании которых создана возможность или выставлена оценка.
- **Связи**: `company_id`, `order_id`, `opportunity_id`.
- **Поля**: `code`, `title`, `detail`, `severity` (`high` | `medium` | `info`), `created_at`.

### 8. `scores` — Оценки перспективности (Lead Scoring)
- **Связи**: `company_id`, `order_id`, `opportunity_id`.
- **Поля**: `total_score` (0–100), `tier` (`hot` >= 70 | `warm` >= 45 | `cold` < 45), `breakdown_json`, `explanation`, `computed_at`.

### 9. `analysis_results` — Результаты технического анализа сайта
- **Связи**: `company_id`, `order_id`.
- **Поля**: `target_url`, `http_status`, `has_https`, `page_title`, `detected_tech`, `has_contacts`, `has_form`, `has_services_page`, `has_booking`, `is_mobile_friendly`, `response_time_ms`, `signals_json`, `summary`, `error`, `analyzed_at`.

### 10. `interactions` и `tasks` — CRM-активность
- `interactions`: журнал касаний и смен статусов (`company_id`, `order_id`, `opportunity_id`, `channel`, `kind`, `old_status`, `new_status`, `content`, `created_at`).
- `tasks`: задачи по лидам/заказам (`company_id`, `order_id`, `opportunity_id`, `title`, `description`, `status` = `open` | `done` | `cancelled`, `due_at`, `created_at`, `completed_at`).

### 11. Вспомогательные и системные таблицы
- `search_jobs`: история и прогресс поисковых задач (`kind`, `source_code`, `query`, `city`, `category`, `target_limit`, `filters_json`, `fingerprint`, `status`, `stage`, `found_urls`, `processed`, `saved_leads`, `duplicate_count`, `error`, `retry_of_job_id`).
- `duplicate_candidates`: очередь сомнительных дубликатов компаний (`company_a_id`, `company_b_id`, `similarity`, `reason`, `status` = `pending` | `merged` | `dismissed`).
- `scheduled_searches`: расписания APScheduler (`name`, `task_kind` = `search` | `recheck_companies` | `recheck_orders`, `kind`, `source_code`, `query`, `city`, `category`, `target_limit`, `interval_minutes`, `filters_json`, `enabled`, `last_run_at`).
- `settings`: key-value хранилище настроек (`ai_*`, `green_*`, `scoring_weights_json`).
- `blacklist`: чёрный список удалённых компаний (`yandex_url`, `phone_norm`, `name_norm`, `city_norm`, `domain_norm`) для защиты от повторного сохранения.
- `notifications`: уведомления о перспективных (`hot`) возможностях (`title`, `message`, `opportunity_id`, `is_read`, `created_at`).
