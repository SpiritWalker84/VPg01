"""SQLite: долгосрочные тезисы пользователя."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path


class ThesisStore:
    """Потокобезопасное хранилище тезисов в SQLite."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.RLock()

    def init_schema(self) -> None:
        """Создаёт таблицы при первом запуске."""

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = sqlite3.connect(self._path)
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_theses (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        thesis TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT (datetime('now'))
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_user_theses_user_id ON user_theses(user_id)"
                )
                conn.commit()
            finally:
                conn.close()

    def fetch_for_prompt(self, user_id: int, *, limit: int = 80) -> str:
        """Возвращает текст для блока тезисов в системном промпте (новые сверху)."""

        with self._lock:
            conn = sqlite3.connect(self._path)
            try:
                cur = conn.execute(
                    """
                    SELECT thesis FROM user_theses
                    WHERE user_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                )
                rows = [r[0].strip() for r in cur.fetchall() if r[0] and r[0].strip()]
            finally:
                conn.close()
        if not rows:
            return ""
        lines = "\n".join(f"- {t}" for t in reversed(rows))
        return lines

    def add_theses(self, user_id: int, theses: list[str]) -> None:
        """Добавляет новые тезисы в конец истории пользователя."""

        clean = [t.strip() for t in theses if t and t.strip()]
        if not clean:
            return
        with self._lock:
            conn = sqlite3.connect(self._path)
            try:
                conn.executemany(
                    "INSERT INTO user_theses (user_id, thesis) VALUES (?, ?)",
                    [(user_id, t) for t in clean],
                )
                conn.commit()
            finally:
                conn.close()

    def clear_user(self, user_id: int) -> int:
        """Удаляет все тезисы пользователя; возвращает число удалённых строк."""

        with self._lock:
            conn = sqlite3.connect(self._path)
            try:
                cur = conn.execute("DELETE FROM user_theses WHERE user_id = ?", (user_id,))
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def list_theses(self, user_id: int, *, limit: int = 100) -> list[str]:
        """Список тезисов для команды /mytheses (по возрастанию id)."""

        with self._lock:
            conn = sqlite3.connect(self._path)
            try:
                cur = conn.execute(
                    """
                    SELECT thesis FROM user_theses
                    WHERE user_id = ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (user_id, limit),
                )
                return [r[0] for r in cur.fetchall()]
            finally:
                conn.close()

    def count(self, user_id: int) -> int:
        """Число записей тезисов у пользователя."""

        with self._lock:
            conn = sqlite3.connect(self._path)
            try:
                cur = conn.execute(
                    "SELECT COUNT(*) FROM user_theses WHERE user_id = ?",
                    (user_id,),
                )
                row = cur.fetchone()
                return int(row[0]) if row else 0
            finally:
                conn.close()
