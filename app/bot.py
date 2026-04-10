"""Telegram-бот: команды и текстовые сообщения."""

from __future__ import annotations

import asyncio
import logging

import httpx
from telegram import Update
from telegram.error import NetworkError, TimedOut
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from telegram.request import HTTPXRequest

from app.config import BotMode, Settings
from app.db import ThesisStore
from app.llm import TurnResult, run_memory_turn, run_stateless_turn
from app.short_memory import ShortTermMemory

logger = logging.getLogger(__name__)

# Таймауты: на нестабильном канале до api.telegram.org дефолтные 5–30 с дают ConnectTimeout / ReadError.
_CONNECT_TIMEOUT = 60.0
_API_RW_TIMEOUT = 60.0
# Long poll getUpdates: server держит запрос до `timeout` (см. run_polling), read должен быть больше.
_POLL_READ_TIMEOUT = 75.0

def _ipv4_transport() -> httpx.AsyncHTTPTransport:
    """IPv4 + повторы на уровне соединения (httpcore)."""

    return httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2)


def _telegram_http_stack() -> tuple[HTTPXRequest, HTTPXRequest]:
    """request (API) и get_updates_request: IPv4, раздельные таймауты для long polling."""

    api = HTTPXRequest(
        connection_pool_size=256,
        connect_timeout=_CONNECT_TIMEOUT,
        read_timeout=_API_RW_TIMEOUT,
        write_timeout=_API_RW_TIMEOUT,
        pool_timeout=10.0,
        http_version="1.1",
        httpx_kwargs={"transport": _ipv4_transport()},
    )
    polling = HTTPXRequest(
        connection_pool_size=1,
        connect_timeout=_CONNECT_TIMEOUT,
        read_timeout=_POLL_READ_TIMEOUT,
        write_timeout=_API_RW_TIMEOUT,
        pool_timeout=10.0,
        http_version="1.1",
        httpx_kwargs={"transport": _ipv4_transport()},
    )
    return api, polling


async def _post_init_log(app: Application) -> None:
    me = await app.bot.get_me()
    logger.info("Подключено к Telegram: @%s id=%s", me.username or "—", me.id)


_MAX_MSG_LEN = 3900


async def _with_network_retry(coro_factory, *, attempts: int = 4):
    """Повтор при обрыве TLS/сокета к api.telegram.org (в логах: httpx.ReadError / NetworkError)."""

    delay = 0.35
    for i in range(attempts):
        try:
            return await coro_factory()
        except (NetworkError, TimedOut):
            if i == attempts - 1:
                raise
            await asyncio.sleep(delay)
            delay = min(delay * 2, 3.0)


def _split_message(text: str) -> list[str]:
    """Разбивает длинный ответ на части под лимит Telegram."""

    t = text.strip()
    if not t:
        return ["(пустой ответ)"]
    parts: list[str] = []
    while t:
        parts.append(t[:_MAX_MSG_LEN])
        t = t[_MAX_MSG_LEN:]
    return parts


def _mode_title(settings: Settings) -> str:
    return "без памяти (каждый запрос изолирован)" if settings.bot_mode == BotMode.STATELESS else "с памятью (краткосрочная история + SQLite)"


async def _cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    settings: Settings = context.application.bot_data["settings"]
    lines = [
        f"Режим: {_mode_title(settings)}.",
        "",
        "Команды: /help, /clear" + (" , /mytheses" if settings.bot_mode == BotMode.MEMORY else ""),
        "",
        "Напишите сообщение — получите ответ от модели.",
    ]
    if settings.bot_mode == BotMode.MEMORY:
        lines.extend(
            [
                "",
                "В режиме с памятью бот учитывает последние реплики и тезисы из базы SQLite.",
                "Команда /clear сбрасывает и краткосрочную историю, и сохранённые тезисы.",
            ]
        )
    await _with_network_retry(lambda: update.message.reply_text("\n".join(lines)))


async def _cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    settings: Settings = context.application.bot_data["settings"]
    extra = ""
    if settings.bot_mode == BotMode.MEMORY:
        extra = "\n/mytheses — показать сохранённые тезисы из базы"
    await _with_network_retry(
        lambda: update.message.reply_text(
            f"Режим: {_mode_title(settings)}.\n\n"
            "/start — описание\n"
            "/help — эта справка\n"
            "/clear — очистить контекст"
            f"{extra}"
        )
    )


async def _cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    settings: Settings = context.application.bot_data["settings"]
    uid = update.effective_user.id
    if settings.bot_mode == BotMode.STATELESS:
        await _with_network_retry(
            lambda: update.message.reply_text(
                "Режим без памяти: отдельной истории и базы тезисов нет, сбрасывать нечего."
            )
        )
        return
    short_memory: ShortTermMemory = context.application.bot_data["short_memory"]
    thesis_store: ThesisStore = context.application.bot_data["thesis_store"]
    short_memory.clear(uid)
    deleted = thesis_store.clear_user(uid)
    logger.info("Сброс памяти user_id=%s, удалено записей в БД: %s", uid, deleted)
    await _with_network_retry(
        lambda: update.message.reply_text(
            f"Память очищена: краткосрочная история сброшена, из базы удалено записей: {deleted}."
        )
    )


async def _cmd_mytheses(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    settings: Settings = context.application.bot_data["settings"]
    if settings.bot_mode != BotMode.MEMORY:
        await _with_network_retry(
            lambda: update.message.reply_text("Команда доступна только в режиме с памятью.")
        )
        return
    thesis_store: ThesisStore = context.application.bot_data["thesis_store"]
    uid = update.effective_user.id
    rows = thesis_store.list_theses(uid)
    if not rows:
        await _with_network_retry(
            lambda: update.message.reply_text("В базе пока нет сохранённых тезисов.")
        )
        return
    text = "Сохранённые тезисы:\n" + "\n".join(f"• {t}" for t in rows)
    for chunk in _split_message(text):
        await _with_network_retry(lambda c=chunk: update.message.reply_text(c))


async def _on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text or not update.effective_user:
        return
    settings: Settings = context.application.bot_data["settings"]
    user_text = update.message.text.strip()
    if not user_text:
        return
    uid = update.effective_user.id
    chat = update.effective_chat
    if chat:
        await _with_network_retry(lambda: chat.send_action(action="typing"))

    loop = asyncio.get_running_loop()

    try:
        if settings.bot_mode == BotMode.STATELESS:

            def _run() -> TurnResult:
                return run_stateless_turn(settings, user_text)

            result = await loop.run_in_executor(None, _run)
        else:
            thesis_store = context.application.bot_data["thesis_store"]
            short_memory = context.application.bot_data["short_memory"]

            def _run_mem() -> TurnResult:
                return run_memory_turn(settings, thesis_store, short_memory, uid, user_text)

            result = await loop.run_in_executor(None, _run_mem)
            if result.theses:
                thesis_store.add_theses(uid, result.theses)
                logger.info("Тезисы сохранены user_id=%s: %s", uid, result.theses)
            short_memory.append(uid, user_text, result.user_visible_text)
    except Exception:
        logger.exception("Ошибка LLM для user_id=%s", uid)
        await _with_network_retry(
            lambda: update.message.reply_text(
                "Внутренняя ошибка при обращении к модели. Попробуйте позже."
            )
        )
        return

    out_text = result.user_visible_text
    for chunk in _split_message(out_text):
        await _with_network_retry(lambda c=chunk: update.message.reply_text(c))


def build_application(
    settings: Settings,
    thesis_store: ThesisStore | None,
    short_memory: ShortTermMemory | None,
) -> Application:
    """Собирает Application и зависимости в bot_data."""

    api_request, get_updates_request = _telegram_http_stack()
    app = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .request(api_request)
        .get_updates_request(get_updates_request)
        .post_init(_post_init_log)
        .build()
    )
    app.bot_data["settings"] = settings
    app.bot_data["thesis_store"] = thesis_store
    app.bot_data["short_memory"] = short_memory if short_memory is not None else ShortTermMemory(1)

    app.add_handler(CommandHandler("start", _cmd_start))
    app.add_handler(CommandHandler("help", _cmd_help))
    app.add_handler(CommandHandler("clear", _cmd_clear))
    app.add_handler(CommandHandler("mytheses", _cmd_mytheses))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _on_text))
    return app


def run_bot(settings: Settings, thesis_store: ThesisStore | None, short_memory: ShortTermMemory | None) -> None:
    """Запуск polling (блокирует поток)."""

    app = build_application(settings, thesis_store, short_memory)
    logger.info("Запуск бота в режиме %s", settings.bot_mode.value)
    # bootstrap_retries=-1: при сбоях сети на initialize/polling повторять, а не падать.
    # timeout=25: long poll к getUpdates (макс. 50 в API); read на клиенте выше _POLL_READ_TIMEOUT.
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        bootstrap_retries=-1,
        timeout=25,
    )
