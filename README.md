# fab-vocab-backend
Backend for a vocabulary practice [FabVocab](https://app.fab-vocab.ru/) web-app

## Структура проекта

- `index.py` — REST API и точка входа основной функции
- `bot.py` — Telegram-диалоги и ежедневная рассылка
- `security.py`, `db.py`, `ai.py`, `telegram_api.py` — инфраструктурные компоненты
- `telegram_forward.py` — отдельная функция для Telegram trigger
- `schema.sql` — схема YDB
- `openapi.yaml` — спецификация API Gateway
- `import_words.py` — импорт слов из CSV через тот же проверяемый API
