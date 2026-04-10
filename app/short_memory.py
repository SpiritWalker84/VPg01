"""Краткосрочная память: последние пары реплик в процессе (по user_id)."""

from __future__ import annotations

import threading
from collections import defaultdict, deque
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """Одна пара реплик."""

    user: str
    assistant: str


class ShortTermMemory:
    """Скользящее окно последних пар «пользователь — ассистент» на chat_id."""

    def __init__(self, max_pairs: int) -> None:
        self._max_pairs = max(1, max_pairs)
        self._lock = threading.RLock()
        self._by_user: dict[int, deque[ChatTurn]] = defaultdict(
            lambda: deque(maxlen=self._max_pairs)
        )

    def append(self, user_id: int, user_text: str, assistant_text: str) -> None:
        """Добавляет новую пару; старые вытесняются при переполнении."""

        turn = ChatTurn(user=user_text.strip(), assistant=assistant_text.strip())
        with self._lock:
            self._by_user[user_id].append(turn)

    def clear(self, user_id: int) -> None:
        """Сбрасывает краткосрочную историю для пользователя."""

        with self._lock:
            if user_id in self._by_user:
                del self._by_user[user_id]

    def as_openai_messages(self, user_id: int) -> list[dict[str, str]]:
        """Формирует список сообщений user/assistant для Chat Completions."""

        with self._lock:
            turns = list(self._by_user.get(user_id, ()))
        out: list[dict[str, str]] = []
        for t in turns:
            out.append({"role": "user", "content": t.user})
            out.append({"role": "assistant", "content": t.assistant})
        return out
