"""Точка входа: настройка логирования, БД и запуск polling."""

from __future__ import annotations

import logging
import sys

from app.bot import run_bot
from app.config import BotMode, load_settings
from app.db import ThesisStore
from app.short_memory import ShortTermMemory


def main() -> None:
    """Загружает конфиг, при необходимости инициализирует SQLite и запускает бота."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    log = logging.getLogger(__name__)

    settings = load_settings()
    thesis_store: ThesisStore | None = None
    short_memory: ShortTermMemory | None = None

    if settings.bot_mode == BotMode.MEMORY:
        thesis_store = ThesisStore(settings.database_path)
        thesis_store.init_schema()
        log.info(
            "Режим с памятью: SQLite готова к работе, файл %s. "
            "Тезисы подгружаются в системный промпт при каждом сообщении.",
            settings.database_path,
        )
        short_memory = ShortTermMemory(settings.max_history_pairs)
    else:
        log.info("Режим без памяти: каждый запрос к модели без истории и без записи в SQLite.")

    run_bot(settings, thesis_store, short_memory)


if __name__ == "__main__":
    main()
