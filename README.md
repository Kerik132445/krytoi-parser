# Yandex Maps Parser & Leads CRM

Парсер организаций с Яндекс.Карт на базе `Scrapling` (`StealthySession`) + веб-интерфейс (и совместимость с Telegram Mini App) + база SQLite.

## Запуск веб-интерфейса (мини-CRM)

Из папки `C:\Users\kerik\.gemini\antigravity\scratch\ymaps-parser`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Открывай в браузере: `http://127.0.0.1:8000`

Что умеет веб-морда:
- Запускать парсинг прямо из браузера (город, ниша, лимит, headless или с окном).
- **Автосохранение в `leads.db`** по мере прохода карточек (без дублей по `yandex_url`).
- Фильтры: только без сайта, `clients.site`, все карточки, поиск, статусы (`Новый`, `Написал`, `Интересно`, `Отказ`), заметки.
- Экспорт отфильтрованной базы в CSV для Excel.

### Если захочешь открыть как Telegram Mini App
Интерфейс уже подключает `telegram-web-app.js` и адаптируется под узкий экран телефона. Чтобы открыть его внутри Telegram:
1. Подними публичный HTTPS-туннель (например, через `cloudflared tunnel --url http://127.0.0.1:8000`) или задеплой на VPS с доменом.
2. В `@BotFather` создай бота и укажи полученный HTTPS URL как Web App / Menu Button.

## Запуск из консоли (CLI)

```powershell
.\.venv\Scripts\python.exe parser.py --query "кофейня" --city "Казань" --limit 50 --output kazan_coffee.csv
```
