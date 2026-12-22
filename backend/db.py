"""SQLite persistence for chat history and generated whispers."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Sequence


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

                CREATE TABLE IF NOT EXISTS event_definitions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    action TEXT NOT NULL,
                    recurrence TEXT,
                    payload TEXT NOT NULL DEFAULT '{}',
                    content_mode TEXT NOT NULL DEFAULT 'static',
                    grace_sec INTEGER NOT NULL DEFAULT 300,
                    priority INTEGER NOT NULL DEFAULT 100,
                    protected INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'system',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS event_occurrences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    definition_id TEXT NOT NULL,
                    occurrence_key TEXT NOT NULL UNIQUE,
                    origin TEXT NOT NULL DEFAULT 'schedule',
                    scheduled_at REAL NOT NULL,
                    scheduled_local TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planned'
                        CHECK(status IN ('planned','ready','done','skipped','cancelled','failed')),
                    prepared_text TEXT,
                    prepared_meme TEXT,
                    prepared_payload TEXT,
                    message_id INTEGER,
                    skip_reason TEXT,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_occurrences_status_scheduled
                    ON event_occurrences(status, scheduled_at);
                CREATE INDEX IF NOT EXISTS idx_occurrences_definition
                    ON event_occurrences(definition_id, status, scheduled_at);

                CREATE TABLE IF NOT EXISTS event_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurrence_id INTEGER,
                    definition_id TEXT,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'system',
                    detail TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_event_logs_created
                    ON event_logs(created_at);

                CREATE TABLE IF NOT EXISTS send_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    line_id TEXT,
                    text_snapshot TEXT,
                    meme_snapshot TEXT,
                    message_id INTEGER,
                    created_at REAL NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_send_records_greeting_unique
                    ON send_records(event_type, event_date)
                    WHERE event_type IN ('goodnight','goodmorning');
                CREATE INDEX IF NOT EXISTS idx_send_records_type_date
                    ON send_records(event_type, event_date, created_at);

                CREATE TABLE IF NOT EXISTS sentence_usage (
                    line_id TEXT PRIMARY KEY,
                    last_used_at REAL,
                    use_count INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(messages)").fetchall()
            }
            if "meme" not in columns:
                self._conn.execute("ALTER TABLE messages ADD COLUMN meme TEXT")
            occurrence_columns = {
                row["name"]
                for row in self._conn.execute(
                    "PRAGMA table_info(event_occurrences)"
                ).fetchall()
            }
            try:
                with self._conn:
                    if "origin" not in occurrence_columns:
                        self._conn.execute(
                            "ALTER TABLE event_occurrences "
                            "ADD COLUMN origin TEXT NOT NULL DEFAULT 'schedule'"
                        )
                    self._conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_occurrences_origin_status "
                        "ON event_occurrences(origin, status, scheduled_at)"
                    )
                    self._conn.execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS "
                        "idx_occurrences_ambient_pending "
                        "ON event_occurrences(origin) "
                        "WHERE origin='ambient' AND status IN ('planned','ready')"
                    )
            except sqlite3.IntegrityError as exc:
                raise RuntimeError(
                    "event_occurrences 迁移失败：存在多条 pending ambient，"
                    "请先清理后再启动"
                ) from exc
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

    # ------------------------------------------------------------------
    # Schedule system (definitions / occurrences / logs / send records)
    # ------------------------------------------------------------------
    @staticmethod
    def _json_dump(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _json_load(value: Any) -> Any:
        if value is None or value == "":
            return None
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _row_to_definition(cls, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "action": row["action"],
            "recurrence": cls._json_load(row["recurrence"]),
            "payload": cls._json_load(row["payload"]) or {},
            "content_mode": row["content_mode"],
            "grace_sec": int(row["grace_sec"]),
            "priority": int(row["priority"]),
            "protected": bool(row["protected"]),
            "source": row["source"],
            "enabled": bool(row["enabled"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    @classmethod
    def _row_to_occurrence(cls, row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        data: dict[str, Any] = {
            "id": int(row["id"]),
            "definition_id": row["definition_id"],
            "occurrence_key": row["occurrence_key"],
            "origin": row["origin"] if "origin" in keys else "schedule",
            "scheduled_at": float(row["scheduled_at"]),
            "scheduled_local": row["scheduled_local"],
            "status": row["status"],
            "prepared_text": row["prepared_text"],
            "prepared_meme": row["prepared_meme"],
            "prepared_payload": cls._json_load(row["prepared_payload"]),
            "message_id": row["message_id"],
            "skip_reason": row["skip_reason"],
            "error": row["error"],
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        if "action" in keys:
            data.update(
                {
                    "action": row["action"],
                    "title": row["title"],
                    "content_mode": row["content_mode"],
                    "grace_sec": int(row["grace_sec"]),
                    "priority": int(row["priority"]),
                    "source": row["source"],
                    "definition_payload": cls._json_load(row["definition_payload"]) or {},
                }
            )
        return data

    def upsert_definition(self, definition: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        definition_id = str(definition["id"])
        title = str(definition.get("title") or definition_id)
        action = str(definition["action"])
        recurrence = definition.get("recurrence")
        payload = definition.get("payload") or {}
        content_mode = str(definition.get("content_mode") or "static")
        grace_sec = int(definition.get("grace_sec", 300))
        priority = int(definition.get("priority", 100))
        protected = 1 if definition.get("protected") else 0
        source = str(definition.get("source") or "system")
        enabled = 1 if definition.get("enabled", True) else 0
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO event_definitions(
                    id, title, action, recurrence, payload, content_mode,
                    grace_sec, priority, protected, source, enabled,
                    created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    action=excluded.action,
                    recurrence=excluded.recurrence,
                    payload=excluded.payload,
                    content_mode=excluded.content_mode,
                    grace_sec=excluded.grace_sec,
                    priority=excluded.priority,
                    protected=excluded.protected,
                    source=excluded.source,
                    enabled=excluded.enabled,
                    updated_at=excluded.updated_at
                """,
                (
                    definition_id,
                    title,
                    action,
                    self._json_dump(recurrence) if recurrence is not None else None,
                    self._json_dump(payload),
                    content_mode,
                    grace_sec,
                    priority,
                    protected,
                    source,
                    enabled,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        definition_row = self.get_definition(definition_id)
        assert definition_row is not None
        return definition_row

    def get_definition(self, definition_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM event_definitions WHERE id=?",
                (str(definition_id),),
            ).fetchone()
        return self._row_to_definition(row) if row else None

    def list_definitions(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM event_definitions"
        if enabled_only:
            query += " WHERE enabled=1"
        query += " ORDER BY priority ASC, id ASC"
        with self._lock:
            rows = self._conn.execute(query).fetchall()
        return [self._row_to_definition(row) for row in rows]

    def update_definition(
        self, definition_id: str, fields: dict[str, Any]
    ) -> dict[str, Any] | None:
        allowed = {
            "title",
            "action",
            "recurrence",
            "payload",
            "content_mode",
            "grace_sec",
            "priority",
            "protected",
            "source",
            "enabled",
        }
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in ("recurrence", "payload"):
                value = self._json_dump(value) if value is not None else None
            elif key in ("protected", "enabled"):
                value = 1 if value else 0
            updates.append(f"{key}=?")
            values.append(value)
        if not updates:
            return self.get_definition(definition_id)
        updates.append("updated_at=?")
        values.append(time.time())
        values.append(str(definition_id))
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE event_definitions SET {', '.join(updates)} WHERE id=?",
                values,
            )
            self._conn.commit()
        return self.get_definition(definition_id) if cur.rowcount else None

    def insert_occurrence(
        self,
        *,
        definition_id: str,
        occurrence_key: str,
        scheduled_at: float,
        scheduled_local: str,
        status: str = "ready",
        origin: str = "schedule",
        prepared_text: str | None = None,
        prepared_meme: str | None = None,
        prepared_payload: dict[str, Any] | None = None,
        skip_reason: str | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO event_occurrences(
                    definition_id, occurrence_key, origin, scheduled_at,
                    scheduled_local, status, prepared_text, prepared_meme,
                    prepared_payload, skip_reason, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(definition_id),
                    str(occurrence_key),
                    str(origin),
                    float(scheduled_at),
                    scheduled_local,
                    status,
                    prepared_text,
                    prepared_meme,
                    self._json_dump(prepared_payload)
                    if prepared_payload is not None
                    else None,
                    skip_reason,
                    now,
                    now,
                ),
            )
            created = cur.rowcount > 0
            self._conn.commit()
        row = self.get_occurrence_by_key(occurrence_key)
        return row, created

    def _select_occurrence_join(self) -> str:
        return (
            "SELECT o.*, d.title AS title, d.action AS action, "
            "d.payload AS definition_payload, d.content_mode AS content_mode, "
            "d.grace_sec AS grace_sec, d.priority AS priority, "
            "d.source AS source "
            "FROM event_occurrences o "
            "JOIN event_definitions d ON d.id = o.definition_id "
        )

    def get_occurrence(self, occurrence_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                self._select_occurrence_join() + "WHERE o.id=?",
                (int(occurrence_id),),
            ).fetchone()
        return self._row_to_occurrence(row) if row else None

    def get_occurrence_by_key(self, occurrence_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                self._select_occurrence_join() + "WHERE o.occurrence_key=?",
                (str(occurrence_key),),
            ).fetchone()
        return self._row_to_occurrence(row) if row else None

    def due_occurrences(self, now: float, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                self._select_occurrence_join()
                + "WHERE o.status='ready' AND o.scheduled_at <= ? AND d.enabled=1 "
                "ORDER BY d.priority ASC, o.scheduled_at ASC, o.id ASC LIMIT ?",
                (float(now), int(limit)),
            ).fetchall()
        return [self._row_to_occurrence(row) for row in rows]

    def pending_occurrences(
        self,
        *,
        definition_id: str | None = None,
        origin: str | None = None,
        action: str | None = None,
        since: float | None = None,
        until: float | None = None,
        occurrence_key_prefix: str | None = None,
        statuses: Sequence[str] = ("planned", "ready"),
    ) -> list[dict[str, Any]]:
        clauses = [
            "o.status IN (" + ",".join("?" for _ in statuses) + ")"
        ]
        values: list[Any] = list(statuses)
        if definition_id is not None:
            clauses.append("o.definition_id=?")
            values.append(str(definition_id))
        if origin is not None:
            clauses.append("o.origin=?")
            values.append(str(origin))
        if action is not None:
            clauses.append("d.action=?")
            values.append(str(action))
        if since is not None:
            clauses.append("o.scheduled_at>=?")
            values.append(float(since))
        if until is not None:
            clauses.append("o.scheduled_at<=?")
            values.append(float(until))
        if occurrence_key_prefix is not None:
            clauses.append("o.occurrence_key LIKE ?")
            values.append(str(occurrence_key_prefix) + "%")
        query = (
            self._select_occurrence_join()
            + "WHERE "
            + " AND ".join(clauses)
            + " ORDER BY o.scheduled_at ASC, o.id ASC"
        )
        with self._lock:
            rows = self._conn.execute(query, values).fetchall()
        return [self._row_to_occurrence(row) for row in rows]

    def latest_terminal_occurrence(
        self,
        *,
        origin: str | None = None,
        actions: Sequence[str] | None = None,
    ) -> dict[str, Any] | None:
        clauses = ["o.status IN ('done','skipped','cancelled','failed')"]
        values: list[Any] = []
        if origin is not None:
            clauses.append("o.origin=?")
            values.append(str(origin))
        if actions:
            clauses.append(
                "d.action IN (" + ",".join("?" for _ in actions) + ")"
            )
            values.extend(str(item) for item in actions)
        query = (
            self._select_occurrence_join()
            + "WHERE "
            + " AND ".join(clauses)
            + " ORDER BY o.updated_at DESC, o.id DESC LIMIT 1"
        )
        with self._lock:
            row = self._conn.execute(query, values).fetchone()
        return self._row_to_occurrence(row) if row else None

    def count_pending_occurrences(
        self,
        *,
        origin: str | None = None,
        definition_id: str | None = None,
    ) -> int:
        clauses = ["status IN ('planned','ready')"]
        values: list[Any] = []
        if origin is not None:
            clauses.append("origin=?")
            values.append(str(origin))
        if definition_id is not None:
            clauses.append("definition_id=?")
            values.append(str(definition_id))
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM event_occurrences WHERE "
                + " AND ".join(clauses),
                values,
            ).fetchone()
        return int(row["n"]) if row else 0

    def occurrences_between(
        self,
        start_ts: float,
        end_ts: float,
        limit: int = 200,
        *,
        exclude_origin: str | None = None,
    ) -> list[dict[str, Any]]:
        query = (
            self._select_occurrence_join()
            + "WHERE o.scheduled_at >= ? AND o.scheduled_at <= ? "
        )
        values: list[Any] = [float(start_ts), float(end_ts)]
        if exclude_origin is not None:
            query += "AND o.origin != ? "
            values.append(str(exclude_origin))
        query += "ORDER BY o.scheduled_at ASC, o.id ASC LIMIT ?"
        values.append(int(limit))
        with self._lock:
            rows = self._conn.execute(query, values).fetchall()
        return [self._row_to_occurrence(row) for row in rows]

    def update_occurrence(self, occurrence_id: int, **fields: Any) -> None:
        allowed = {
            "scheduled_at",
            "scheduled_local",
            "status",
            "prepared_text",
            "prepared_meme",
            "prepared_payload",
            "message_id",
            "skip_reason",
            "error",
        }
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "prepared_payload" and value is not None:
                value = self._json_dump(value)
            updates.append(f"{key}=?")
            values.append(value)
        if not updates:
            return
        updates.append("updated_at=?")
        values.append(time.time())
        values.append(int(occurrence_id))
        with self._lock:
            self._conn.execute(
                f"UPDATE event_occurrences SET {', '.join(updates)} WHERE id=?",
                values,
            )
            self._conn.commit()

    def log_event(
        self,
        event_type: str,
        *,
        occurrence_id: int | None = None,
        definition_id: str | None = None,
        actor: str = "system",
        detail: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO event_logs(occurrence_id, definition_id, event_type, "
                "actor, detail, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                (
                    occurrence_id,
                    definition_id,
                    event_type,
                    actor,
                    detail,
                    time.time(),
                ),
            )
            self._conn.commit()

    def mark_occurrence(
        self,
        occurrence_id: int,
        status: str,
        *,
        skip_reason: str | None = None,
        error: str | None = None,
        actor: str = "system",
        event_type: str = "skip",
        detail: str | None = None,
    ) -> None:
        now = time.time()
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE event_occurrences SET status=?, skip_reason=?, error=?, "
                    "updated_at=? WHERE id=? AND status IN ('planned','ready')",
                    (status, skip_reason, error, now, int(occurrence_id)),
                )
                if cur.rowcount:
                    self._conn.execute(
                        "INSERT INTO event_logs(occurrence_id, definition_id, "
                        "event_type, actor, detail, created_at) "
                        "SELECT id, definition_id, ?, ?, ?, ? "
                        "FROM event_occurrences WHERE id=?",
                        (event_type, actor, detail, now, int(occurrence_id)),
                    )

    def complete_occurrence(
        self,
        occurrence_id: int,
        *,
        message: dict[str, Any] | None = None,
        send_record: dict[str, Any] | None = None,
        prepared_text: str | None = None,
        prepared_meme: str | None = None,
        prepared_payload: dict[str, Any] | None = None,
        actor: str = "system",
        detail: str | None = None,
    ) -> dict[str, Any]:
        """Atomically mark done + insert message + send record + usage + log.

        The unique send-record index is the final guard against duplicate
        goodnight / goodmorning bubbles, including after a crash or restart.
        """

        now = time.time()
        occurrence = self.get_occurrence(occurrence_id)
        if occurrence is None:
            return {"ok": False, "duplicate": False, "message": None}
        if occurrence["status"] not in ("planned", "ready"):
            return {"ok": False, "duplicate": False, "message": None}

        message_row: dict[str, Any] | None = None
        try:
            with self._lock:
                with self._conn:
                    message_id: int | None = None
                    if message is not None:
                        role = message.get("role", "assistant")
                        if role not in ("user", "assistant"):
                            raise ValueError("invalid role")
                        kind = message.get("kind", "whisper")
                        if kind not in ("chat", "whisper"):
                            raise ValueError("invalid kind")
                        created = float(message.get("created_at", now))
                        cur = self._conn.execute(
                            "INSERT INTO messages(role, content, kind, action, meme, "
                            "created_at) VALUES(?, ?, ?, ?, ?, ?)",
                            (
                                role,
                                str(message.get("content") or ""),
                                kind,
                                message.get("action"),
                                message.get("meme"),
                                created,
                            ),
                        )
                        message_id = int(cur.lastrowid)
                        message_row = {
                            "id": message_id,
                            "role": role,
                            "content": str(message.get("content") or ""),
                            "kind": kind,
                            "action": message.get("action"),
                            "meme": message.get("meme"),
                            "created_at": created,
                        }
                    if send_record is not None:
                        cur = self._conn.execute(
                            "INSERT INTO send_records(event_type, event_date, line_id, "
                            "text_snapshot, meme_snapshot, message_id, created_at) "
                            "VALUES(?, ?, ?, ?, ?, ?, ?)",
                            (
                                str(send_record["event_type"]),
                                str(send_record["event_date"]),
                                send_record.get("line_id"),
                                send_record.get("text_snapshot"),
                                send_record.get("meme_snapshot"),
                                message_id,
                                now,
                            ),
                        )
                        line_id = send_record.get("line_id")
                        if line_id:
                            self._conn.execute(
                                "INSERT INTO sentence_usage(line_id, last_used_at, "
                                "use_count) VALUES(?, ?, 1) "
                                "ON CONFLICT(line_id) DO UPDATE SET "
                                "last_used_at=excluded.last_used_at, "
                                "use_count=sentence_usage.use_count+1",
                                (str(line_id), now),
                            )
                    updates = [
                        "status='done'",
                        "message_id=?",
                        "skip_reason=NULL",
                        "error=NULL",
                        "updated_at=?",
                    ]
                    values: list[Any] = [message_id, now]
                    if prepared_text is not None:
                        updates.append("prepared_text=?")
                        values.append(prepared_text)
                    if prepared_meme is not None:
                        updates.append("prepared_meme=?")
                        values.append(prepared_meme)
                    if prepared_payload is not None:
                        updates.append("prepared_payload=?")
                        values.append(self._json_dump(prepared_payload))
                    values.append(int(occurrence_id))
                    self._conn.execute(
                        f"UPDATE event_occurrences SET {', '.join(updates)} "
                        "WHERE id=? AND status IN ('planned','ready')",
                        values,
                    )
                    self._conn.execute(
                        "INSERT INTO event_logs(occurrence_id, definition_id, "
                        "event_type, actor, detail, created_at) "
                        "VALUES(?, ?, 'execute', ?, ?, ?)",
                        (
                            int(occurrence_id),
                            occurrence["definition_id"],
                            actor,
                            detail,
                            now,
                        ),
                    )
            return {
                "ok": True,
                "duplicate": False,
                "message": message_row,
                "occurrence": self.get_occurrence(occurrence_id),
            }
        except sqlite3.IntegrityError as exc:
            # A greeting for this local date already succeeded (unique index).
            self.mark_occurrence(
                occurrence_id,
                "skipped",
                skip_reason="duplicate",
                actor=actor,
                event_type="skip",
                detail=f"duplicate send record: {exc}",
            )
            return {
                "ok": False,
                "duplicate": True,
                "message": None,
                "occurrence": self.get_occurrence(occurrence_id),
            }

    def record_immediate_message(
        self,
        *,
        message: dict[str, Any],
        send_record: dict[str, Any] | None = None,
        created_at: float | None = None,
    ) -> dict[str, Any]:
        """Insert an immediate (non-occurrence) message and its send record.

        Used by night-disturb replies: the reply is synchronous and must not
        create a row in ``event_occurrences``.
        """

        now = time.time() if created_at is None else float(created_at)
        role = message.get("role", "assistant")
        if role not in ("user", "assistant"):
            raise ValueError("invalid role")
        kind = message.get("kind", "chat")
        if kind not in ("chat", "whisper"):
            raise ValueError("invalid kind")
        content = str(message.get("content") or "")
        created = float(message.get("created_at", now))
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO messages(role, content, kind, action, meme, "
                    "created_at) VALUES(?, ?, ?, ?, ?, ?)",
                    (
                        role,
                        content,
                        kind,
                        message.get("action"),
                        message.get("meme"),
                        created,
                    ),
                )
                message_id = int(cur.lastrowid)
                if send_record is not None:
                    self._conn.execute(
                        "INSERT INTO send_records(event_type, event_date, line_id, "
                        "text_snapshot, meme_snapshot, message_id, created_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)",
                        (
                            str(send_record["event_type"]),
                            str(send_record["event_date"]),
                            send_record.get("line_id"),
                            send_record.get("text_snapshot"),
                            send_record.get("meme_snapshot"),
                            message_id,
                            now,
                        ),
                    )
                    line_id = send_record.get("line_id")
                    if line_id:
                        self._conn.execute(
                            "INSERT INTO sentence_usage(line_id, last_used_at, "
                            "use_count) VALUES(?, ?, 1) "
                            "ON CONFLICT(line_id) DO UPDATE SET "
                            "last_used_at=excluded.last_used_at, "
                            "use_count=sentence_usage.use_count+1",
                            (str(line_id), now),
                        )
        return {
            "id": message_id,
            "role": role,
            "content": content,
            "kind": kind,
            "action": message.get("action"),
            "meme": message.get("meme"),
            "created_at": created,
        }

    # ----- send records / sentence usage ---------------------------------
    def send_record_exists(self, event_type: str, event_date: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM send_records WHERE event_type=? AND event_date=? LIMIT 1",
                (event_type, event_date),
            ).fetchone()
        return row is not None

    def count_send_records(
        self, event_type: str, *, since: float | None = None, until: float | None = None
    ) -> int:
        clauses = ["event_type=?"]
        values: list[Any] = [event_type]
        if since is not None:
            clauses.append("created_at>=?")
            values.append(float(since))
        if until is not None:
            clauses.append("created_at<=?")
            values.append(float(until))
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM send_records WHERE "
                + " AND ".join(clauses),
                values,
            ).fetchone()
        return int(row["n"]) if row else 0

    def latest_send_record(self, event_type: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM send_records WHERE event_type=? "
                "ORDER BY id DESC LIMIT 1",
                (event_type,),
            ).fetchone()
        return dict(row) if row else None

    def count_send_records_for_date(self, event_type: str, event_date: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM send_records "
                "WHERE event_type=? AND event_date=?",
                (event_type, event_date),
            ).fetchone()
        return int(row["n"]) if row else 0

    def latest_send_record_for_date(
        self, event_type: str, event_date: str
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM send_records WHERE event_type=? AND event_date=? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (event_type, event_date),
            ).fetchone()
        return dict(row) if row else None

    def sentence_usage(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT line_id, last_used_at, use_count FROM sentence_usage"
            ).fetchall()
        return {
            row["line_id"]: {
                "last_used_at": row["last_used_at"],
                "use_count": int(row["use_count"]),
            }
            for row in rows
        }

    def count_model_definitions_since(self, since: float) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM event_definitions "
                "WHERE source='model' AND created_at>=?",
                (float(since),),
            ).fetchone()
        return int(row["n"]) if row else 0

    def cleanup_occurrences(self, before_ts: float) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM event_occurrences WHERE scheduled_at < ? "
                "AND status IN ('done','skipped','cancelled','failed')",
                (float(before_ts),),
            )
            self._conn.commit()
        return int(cur.rowcount or 0)

    def cleanup_logs(self, before_ts: float) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM event_logs WHERE created_at < ?",
                (float(before_ts),),
            )
            self._conn.commit()
        return int(cur.rowcount or 0)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
