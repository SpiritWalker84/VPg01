# Telegram-бот: два режима LLM (stateless / memory + SQLite)

## О проекте

**Что делает.** Два режима в одном коде: **`stateless`** — каждый запрос к модели без истории и без БД; **`memory`** — краткая история диалога в процессе + тезисы в **SQLite**, подмешиваемые в системный промпт, команды **`/clear`**, **`/mytheses`**.

**Как запускать.** Из корня: `cp .env.example .env` (ключ LLM и токен(ы) ботов), затем `docker compose up -d --build`. Логи: `docker compose logs -f bot-memory` / `bot-stateless`. Остановка: `docker compose down`.

Исходящие запросы к **Telegram Bot API** и к LLM идут по **HTTPS**. Входящий HTTP/TLS-сервер приложение **не поднимает** — бот работает через **long polling**.

**Ограничения:** нет векторного поиска и RAG; «долгая» память — только список строк-тезисов в SQLite. До **`api.telegram.org`** из отдельных сетей (в т.ч. РФ) возможны **задержки и обрывы** — на стабильность канала код не гарантирует; для сравнения режимов удобнее смотреть логи и повторять запрос при таймауте.

Структура кода согласована с [Guide](https://github.com/SpiritWalker84/Guide) (`docs/conventions/`).

## Стек технологий

- Python **3.12**, **python-telegram-bot** 21.x, **OpenAI Python SDK** (совместимый endpoint, в т.ч. ProxyAPI)
- **Pydantic** 2.x — структурированный ответ в режиме `memory`
- **SQLite** (stdlib) — тезисы по `user_id`
- **Docker** / **Docker Compose**

## Структура репозитория

| Путь | Назначение |
|------|------------|
| `app/config.py` | `BOT_MODE`, ключи, пути |
| `app/db.py` | SQLite: тезисы |
| `app/short_memory.py` | Краткая история (окно пар) |
| `app/llm.py` | Chat Completions: stateless / memory + тезисы |
| `app/bot.py` | Обработчики Telegram |
| `app/main.py` | Точка входа, логирование, БД при `memory` |
| `Dockerfile`, `docker-compose.yml` | Сборка и два сервиса |
| `data/` | Том для `bot.db` у `bot-memory` (в git не коммитится) |

## Запуск

### Docker Compose (основной способ)

```bash
cp .env.example .env
# OPENAI_API_KEY; TELEGRAM_BOT_TOKEN_STATELESS и TELEGRAM_BOT_TOKEN_MEMORY — разные боты

docker compose up -d --build
docker compose logs -f bot-memory
docker compose logs -f bot-stateless
```

Том **`./data`** только у **`bot-memory`** — SQLite сохраняется между перезапусками.

Один сервис:

```bash
docker compose up -d --build bot-memory
# или bot-stateless
```

### Локально (один бот)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

В `.env`: **`TELEGRAM_BOT_TOKEN`**, **`BOT_MODE`** = `stateless` или `memory` (переменные `TELEGRAM_BOT_TOKEN_*` из Compose не нужны).

```bash
python -m app
```

## Конфигурация

См. **`.env.example`**:

| Переменная | Обязательность | Описание |
|------------|----------------|----------|
| `OPENAI_API_KEY` | да | Ключ LLM |
| `TELEGRAM_BOT_TOKEN` | да (локально) | Один бот |
| `TELEGRAM_BOT_TOKEN_STATELESS` / `TELEGRAM_BOT_TOKEN_MEMORY` | да в Compose (два сервиса) | Разные токены |
| `BOT_MODE` | нет | `stateless` или `memory` (в коде по умолчанию `memory`) |
| `OPENAI_API_BASE` | нет | По умолчанию ProxyAPI |
| `OPENAI_MODEL` | нет | Модель чата |
| `DATABASE_PATH` | нет | SQLite в режиме `memory` |
| `MAX_HISTORY_PAIRS` | нет | Число пар в краткой памяти |

## Сравнение режимов (отчёт)

1. Запустить **оба** бота с **разными** токенами (или один режим, меняя `BOT_MODE`).
2. Один сценарий в личке: например имя → «как меня зовут?»; или город → «что посетить?».
3. В **stateless** предыдущие реплики в запрос не попадают; в **memory** — история и тезисы из БД после ходов.
4. В **`memory`**: **`/mytheses`** — список тезисов; **`/clear`** — сброс истории и строк SQLite для пользователя; проверить до/после.

## Разработка и тесты

```bash
python -m compileall -q app
```

Автотесты не обязательны для минимального сценария; при добавлении — `pytest`.
