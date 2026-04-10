"""Загрузка конфигурации из переменных окружения."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


class BotMode(str, Enum):
    """Режим работы: без контекста диалога или с краткосрочной + долгосрочной памятью."""

    STATELESS = "stateless"
    MEMORY = "memory"


@dataclass(frozen=True, slots=True)
class Settings:
    """Настройки приложения: секреты только из окружения."""

    bot_mode: BotMode
    telegram_bot_token: str
    openai_api_key: str
    openai_api_base: str
    openai_model: str
    openai_temperature: float
    max_tokens: int
    max_history_pairs: int
    database_path: Path


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        msg = f"Не задана обязательная переменная окружения: {name}"
        raise RuntimeError(msg)
    return value


def load_settings() -> Settings:
    """Читает настройки из окружения (после load_dotenv)."""

    mode_raw = os.getenv("BOT_MODE", "memory").strip().lower()
    try:
        bot_mode = BotMode(mode_raw)
    except ValueError as exc:
        msg = "BOT_MODE должен быть stateless или memory"
        raise RuntimeError(msg) from exc

    temp_raw = os.getenv("OPENAI_TEMPERATURE", "0.4")
    try:
        temperature = float(temp_raw)
    except ValueError as exc:
        msg = "OPENAI_TEMPERATURE должна быть числом"
        raise RuntimeError(msg) from exc

    max_tokens_raw = os.getenv("OPENAI_MAX_TOKENS", "2048")
    try:
        max_tokens = int(max_tokens_raw)
    except ValueError as exc:
        msg = "OPENAI_MAX_TOKENS должно быть целым числом"
        raise RuntimeError(msg) from exc

    max_pairs_raw = os.getenv("MAX_HISTORY_PAIRS", "20")
    try:
        max_history_pairs = int(max_pairs_raw)
    except ValueError as exc:
        msg = "MAX_HISTORY_PAIRS должно быть целым числом"
        raise RuntimeError(msg) from exc

    db_path = Path(os.getenv("DATABASE_PATH", "./data/bot.db")).expanduser().resolve()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        msg = (
            "Задайте TELEGRAM_BOT_TOKEN (локальный запуск) либо передайте токен "
            "через docker-compose в переменную TELEGRAM_BOT_TOKEN."
        )
        raise RuntimeError(msg)

    return Settings(
        bot_mode=bot_mode,
        telegram_bot_token=token,
        openai_api_key=_require("OPENAI_API_KEY"),
        openai_api_base=os.getenv("OPENAI_API_BASE", "https://api.proxyapi.ru/openai/v1").rstrip("/"),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        openai_temperature=temperature,
        max_tokens=max_tokens,
        max_history_pairs=max_history_pairs,
        database_path=db_path,
    )
