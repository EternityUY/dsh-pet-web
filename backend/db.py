"""SQLite persistence for chat history and generated whispers."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
                    content TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'chat' CHECK(kind IN ('chat','whisper')),
                    action TEXT,
                    meme TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_kind_id
                    ON messages(kind, id);
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                INSERT OR IGNORE INTO meta(key, value) VALUES('chat_clear_seq', '0');
                """
            )
            columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(messages)").fetchall()
            }
            if "meme" not in columns:
                self._conn.execute("ALTER TABLE messages ADD COLUMN meme TEXT")
            self._conn.commit()

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "role": row["role"],
            "content": row["content"],
            "kind": row["kind"],
            "action": row["action"],
            "meme": row["meme"],
            "created_at": float(row["created_at"]),
        }

    def add_message(
        self,
        role: str,
        content: str,
        kind: str = "chat",
        action: str | None = None,
        meme: str | None = None,
        created_at: float | None = None,
    ) -> dict[str, Any]:
        if role not in ("user", "assistant"):
            raise ValueError("invalid role")
        if kind not in ("chat", "whisper"):
            raise ValueError("invalid kind")
        stamp = time.time() if created_at is None else float(created_at)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages(role, content, kind, action, meme, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (role, content, kind, action, meme, stamp),
            )
            self._conn.commit()
            message_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT id, role, content, kind, action, meme, created_at FROM messages WHERE id=?",
                (message_id,),
            ).fetchone()
        return self._row_to_message(row)

    def get_message(self, message_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, role, content, kind, action, meme, created_at FROM messages WHERE id=?",
                (int(message_id),),
            ).fetchone()
        return self._row_to_message(row) if row else None

    def get_chat_messages(self, *, after_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            if after_id is None:
                rows = self._conn.execute(
                    "SELECT id, role, content, kind, action, meme, created_at FROM messages "
                    "WHERE kind='chat' ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                rows = list(reversed(rows))
            else:
                rows = self._conn.execute(
                    "SELECT id, role, content, kind, action, meme, created_at FROM messages "
                    "WHERE kind='chat' AND id > ? ORDER BY id ASC LIMIT ?",
                    (int(after_id), limit),
                ).fetchall()
        return [self._row_to_message(row) for row in rows]

    def get_recent_chat(self, rounds: int) -> list[dict[str, Any]]:
        rounds = max(1, min(int(rounds), 50))
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, role, content, kind, action, meme, created_at FROM messages "
                "WHERE kind='chat' ORDER BY id DESC LIMIT ?",
                (rounds * 2,),
            ).fetchall()
        return [self._row_to_message(row) for row in reversed(rows)]

    def chat_count(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM messages WHERE kind='chat'"
            ).fetchone()
        return int(row["n"]) if row else 0

    def latest_chat_id(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS n FROM messages WHERE kind='chat'"
            ).fetchone()
        return int(row["n"]) if row else 0

    def latest_assistant(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, role, content, kind, action, meme, created_at FROM messages "
                "WHERE role='assistant' AND kind IN ('chat','whisper') "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return self._row_to_message(row) if row else None

    def chat_clear_seq(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key='chat_clear_seq'"
            ).fetchone()
        try:
            return int(row["value"]) if row else 0
        except (TypeError, ValueError):
            return 0

    def clear_chat(self) -> tuple[int, int]:
        with self._lock:
            cur = self._conn.execute("DELETE FROM messages WHERE kind='chat'")
            self._conn.execute(
                "UPDATE meta SET value = CAST(value AS INTEGER) + 1 "
                "WHERE key='chat_clear_seq'"
            )
            self._conn.commit()
            seq = self.chat_clear_seq()
        return int(cur.rowcount or 0), seq

    def close(self) -> None:
        with self._lock:
            self._conn.close()
