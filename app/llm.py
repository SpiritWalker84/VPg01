"""Вызовы OpenAI-совместимого Chat Completions: режим без памяти и с памятью + тезисы."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from openai import OpenAI
from pydantic import BaseModel, Field

from app.config import BotMode, Settings
from app.db import ThesisStore
from app.short_memory import ShortTermMemory

logger = logging.getLogger(__name__)

_BASE_SYSTEM = """Ты полезный ассистент в Telegram. Отвечай на русском, по делу, без лишних вступлений.

Если для ответа нужен контекст предыдущих сообщений — опирайся на переданную историю и тезисы из базы."""


class StructuredReply(BaseModel):
    """Структурированный ответ: тезисы для БД и текст пользователю."""

    theses: list[str] = Field(
        default_factory=list,
        description="Краткие тезисы фактов из текущего хода (что спросил пользователь, ключевые факты ответа).",
    )
    message: str = Field(description="Текст ответа пользователю в Telegram.")


@dataclass(frozen=True, slots=True)
class TurnResult:
    """Результат одного запроса к модели."""

    user_visible_text: str
    theses: list[str]


def _build_system_prompt(settings: Settings, thesis_store: ThesisStore | None, user_id: int) -> str:
    """Системный промпт; для режима memory добавляет тезисы из SQLite."""

    if settings.bot_mode != BotMode.MEMORY or thesis_store is None:
        return _BASE_SYSTEM
    block = thesis_store.fetch_for_prompt(user_id)
    if not block.strip():
        return _BASE_SYSTEM
    return (
        _BASE_SYSTEM
        + "\n\nНиже — сохранённые ранее тезисы из базы данных (учитывай их при ответах):\n"
        + block
    )


def _client(settings: Settings) -> OpenAI:
    return OpenAI(api_key=settings.openai_api_key, base_url=settings.openai_api_base)


def run_stateless_turn(settings: Settings, user_text: str) -> TurnResult:
    """Один запрос без истории и без БД — только системный промпт и текущий вопрос."""

    client = _client(settings)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": _BASE_SYSTEM},
        {"role": "user", "content": user_text},
    ]
    resp = client.chat.completions.create(
        model=settings.openai_model,
        messages=messages,
        temperature=settings.openai_temperature,
        max_tokens=settings.max_tokens,
    )
    choice = resp.choices[0].message
    text = (choice.content or "").strip()
    return TurnResult(user_visible_text=text or "…", theses=[])


def run_memory_turn(
    settings: Settings,
    thesis_store: ThesisStore,
    short_memory: ShortTermMemory,
    user_id: int,
    user_text: str,
) -> TurnResult:
    """
    Запрос с краткосрочной историей и блоком тезисов из SQLite в system prompt.

    Перед вызовом в system prompt подмешиваются тезисы из БД; после ответа тезисы хода
    можно сохранить в БД (делает вызывающий код).
    """

    client = _client(settings)
    system_prompt = _build_system_prompt(settings, thesis_store, user_id)
    prior = short_memory.as_openai_messages(user_id)
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    messages.extend(prior)
    messages.append({"role": "user", "content": user_text})

    try:
        parsed = client.chat.completions.parse(
            model=settings.openai_model,
            messages=messages,
            temperature=settings.openai_temperature,
            max_tokens=settings.max_tokens,
            response_format=StructuredReply,
        )
        out = parsed.choices[0].message.parsed
        if out is None:
            raise RuntimeError("parsed content is None")
        msg = out.message.strip()
        theses = [t.strip() for t in out.theses if t and t.strip()]
        return TurnResult(user_visible_text=msg or "…", theses=theses)
    except Exception:
        logger.exception("parse() недоступен или ошибка; откат на обычный JSON-текст")
        return _run_memory_turn_fallback(client, settings, messages)


def _run_memory_turn_fallback(
    client: OpenAI,
    settings: Settings,
    messages: list[dict[str, str]],
) -> TurnResult:
    """Запасной путь: просим JSON в тексте и разбираем вручную."""

    sys = messages[0]["content"]
    augmented = (
        sys
        + "\n\nВерни ответ строго одним JSON-объектом с ключами "
        '"theses" (массив строк) и "message" (строка ответа пользователю). Без markdown.'
    )
    messages[0] = {"role": "system", "content": augmented}
    resp = client.chat.completions.create(
        model=settings.openai_model,
        messages=messages,
        temperature=settings.openai_temperature,
        max_tokens=settings.max_tokens,
        response_format={"type": "json_object"},
    )
    raw = (resp.choices[0].message.content or "").strip()
    try:
        data = json.loads(raw)
        msg = str(data.get("message", "")).strip()
        th = data.get("theses")
        theses = [str(x).strip() for x in th] if isinstance(th, list) else []
        theses = [t for t in theses if t]
        return TurnResult(user_visible_text=msg or raw, theses=theses)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Не удалось разобрать JSON fallback, отдаём сырой текст")
        return TurnResult(user_visible_text=raw, theses=[])
