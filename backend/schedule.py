"""Deterministic planner / dispatcher for the event schedule.

The engine owns the night and global-mute switches.  Those switches are only
flipped while executing an event occurrence; planner reconciliation creates
normal "catch-up" occurrences instead of mutating state directly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import animations, prompts
from .config import (
    Config,
    current_night_window,
    night_window,
    parse_hhmm,
)
from .db import Database
from .llm import LLMClient, LLMError
from .memes import MemePool
from .wallpapers import WallpaperService
from .sentences import (
    SentencePool,
    SLOT_DISTURB,
    SLOT_GOODMORNING,
    SLOT_GOODNIGHT,
)

log = logging.getLogger("petweb.schedule")

NIGHT_ACTIONS = (
    "night.enter",
    "night.exit",
    "mute.start",
    "mute.end",
    "greeting.goodnight",
    "greeting.goodmorning",
)
RANDOM_ACTIONS = ("random.action", "random.meme", "random.whisper", "weather.show")
GREETING_EVENT_TYPES = {
    "greeting.goodnight": "goodnight",
    "greeting.goodmorning": "goodmorning",
}


def _iso_minute(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M")


def _as_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _json_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class ScheduleEngine:
    """One planner + one dispatcher for the single-process application."""

    def __init__(
        self,
        config: Config,
        db: Database,
        memes: MemePool,
        sentences: SentencePool,
        llm: LLMClient,
        *,
        has_active_client: Callable[[], bool],
        on_message: Callable[[dict[str, Any]], None],
        on_animation: Callable[[str, str, str], None],
        now_func: Callable[[], datetime] | None = None,
        wallpaper: WallpaperService | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.memes = memes
        self.sentences = sentences
        self.llm = llm
        self.has_active_client = has_active_client
        self.on_message = on_message
        self.on_animation = on_animation
        self.wallpaper = wallpaper
        self._now = now_func or datetime.now

        self.night_active = False
        self.muted = False
        self.sleeping = False
        self.latest_animation: dict[str, Any] | None = None

        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._last_ensure = 0.0
        self._in_flight: set[int] = set()
        self._slow_tasks: set[asyncio.Task[None]] = set()
        self._llm_sem = asyncio.Semaphore(1)

    # ------------------------------------------------------------------
    # lifecycle / public state
    # ------------------------------------------------------------------
    async def start(self) -> None:
        self._seed_definitions()
        now = self._now()
        self.ensure_occurrences(now)
        self.reconcile_state(now)
        if self._task is None:
            self._task = asyncio.create_task(self._run_loop(), name="pet-web-schedule")

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        for task in list(self._slow_tasks):
            task.cancel()
        if self._slow_tasks:
            await asyncio.gather(*self._slow_tasks, return_exceptions=True)
        self._slow_tasks.clear()
        self._in_flight.clear()

    def now(self) -> datetime:
        return self._now()

    def public_state(self) -> dict[str, Any]:
        return {
            "active": bool(self.night_active),
            "muted": bool(self.muted),
            "sleeping": bool(self.sleeping),
        }

    def schedule_snapshot(
        self, start_date: date, end_date: date
    ) -> dict[str, Any]:
        """Return read-only schedule events grouped by local date.

        The same data feeds both the human schedule viewer and the pet's
        idle notebook.  All occurrence types are included, including internal
        night/mute/maintenance events.
        """

        start_ts = datetime.combine(start_date, datetime.min.time()).timestamp()
        end_ts = datetime.combine(
            end_date + timedelta(days=1), datetime.min.time()
        ).timestamp()
        occurrences = self.db.occurrences_between(start_ts, end_ts, limit=500)
        grouped: dict[str, list[dict[str, Any]]] = {
            (start_date + timedelta(days=offset)).isoformat(): []
            for offset in range((end_date - start_date).days + 1)
        }
        for item in occurrences:
            local = str(item.get("scheduled_local") or "")
            day_key = local[:10]
            if day_key not in grouped:
                continue
            payload = _json_dict(item.get("definition_payload"))
            text = item.get("prepared_text")
            if text is None:
                text = payload.get("text")
            meme = item.get("prepared_meme") or payload.get("meme")
            grouped[day_key].append(
                {
                    "id": item.get("id"),
                    "definition_id": item.get("definition_id"),
                    "occurrence_key": item.get("occurrence_key"),
                    "date": day_key,
                    "time": local[11:16],
                    "scheduled_at": local,
                    "title": item.get("title") or item.get("definition_id") or "",
                    "action": item.get("action") or "",
                    "text": str(text) if text is not None else "",
                    "meme": str(meme) if meme else None,
                    "status": item.get("status") or "",
                    "source": item.get("source") or "",
                    "priority": int(item.get("priority") or 100),
                    "internal": (item.get("source") or "") == "system",
                    "skip_reason": item.get("skip_reason") or "",
                    "error": item.get("error") or "",
                }
            )
        days = [
            {
                "date": day_key,
                "events": events,
            }
            for day_key, events in grouped.items()
        ]
        return {
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "today": self.now().date().isoformat(),
            "days": days,
        }

    def request_wallpaper_refresh(self, *, reason: str = "needs_refresh") -> dict[str, Any] | None:
        """Queue one asynchronous wallpaper refresh event.

        The normal wallpaper flow calls this when it finds expired/missing
        entries.  The current draw uses the old pool; the event runs later and
        refreshes in the background.  Pending events are reused so repeated
        draws do not pile up duplicate work.
        """

        if not self.config.wallpaper.enabled:
            return None
        if self.wallpaper is None:
            return None
        existing = self.db.pending_occurrences(
            definition_id="system.wallpaper_refresh"
        )
        if existing:
            return existing[0]
        now = self._now()
        scheduled = now + timedelta(seconds=self.config.wallpaper.refresh_delay_sec)
        key = f"system.wallpaper_refresh:{_iso_minute(now)}:{time.time_ns()}"
        occurrence, created = self.db.insert_occurrence(
            definition_id="system.wallpaper_refresh",
            occurrence_key=key,
            scheduled_at=scheduled.timestamp(),
            scheduled_local=scheduled.isoformat(),
            status="ready",
            prepared_payload={
                "reason": str(reason or "needs_refresh"),
                "requested_at": now.isoformat(),
            },
        )
        if occurrence is not None and created:
            self.db.log_event(
                "edit",
                occurrence_id=occurrence["id"],
                definition_id="system.wallpaper_refresh",
                actor="system",
                detail=f"wallpaper refresh queued for {scheduled.isoformat()} ({reason})",
            )
        return occurrence

    # ------------------------------------------------------------------
    # definitions
    # ------------------------------------------------------------------
    def _seed_definitions(self) -> None:
        schedule = self.config.schedule
        night = self.config.night
        random_enabled = bool(schedule.random_events_enabled)
        definitions: list[dict[str, Any]] = [
            {
                "id": "system.night_enter",
                "title": "进入夜间",
                "action": "night.enter",
                "recurrence": {"freq": "night_chain"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 10,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.goodnight",
                "title": "晚安",
                "action": "greeting.goodnight",
                "recurrence": {"freq": "night_chain"},
                "payload": {"slot": SLOT_GOODNIGHT},
                "content_mode": "pool_select",
                "grace_sec": 300,
                "priority": 30,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.mute_start",
                "title": "开始静音与睡觉",
                "action": "mute.start",
                "recurrence": {"freq": "night_chain"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 20,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.mute_end",
                "title": "结束静音",
                "action": "mute.end",
                "recurrence": {"freq": "night_chain"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 20,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.night_exit",
                "title": "退出夜间",
                "action": "night.exit",
                "recurrence": {"freq": "night_chain"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 10,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.goodmorning",
                "title": "早安",
                "action": "greeting.goodmorning",
                "recurrence": {"freq": "night_chain"},
                "payload": {"slot": SLOT_GOODMORNING},
                "content_mode": "pool_select",
                "grace_sec": 300,
                "priority": 30,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.disturb",
                "title": "夜间打扰回复",
                "action": "message.fixed",
                "recurrence": {"freq": "on_demand"},
                "payload": {"kind": "disturb"},
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 0,
                "protected": True,
                "source": "system",
                "enabled": bool(night.enabled),
            },
            {
                "id": "system.maintenance",
                "title": "清理历史事件",
                "action": "maintenance.cleanup",
                "recurrence": {
                    "freq": "daily",
                    "time": schedule.maintenance_time,
                },
                "payload": {
                    "retention_days": schedule.retention_days,
                    "log_retention_days": schedule.log_retention_days,
                },
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 90,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            self._random_definition(
                "system.random_action",
                "随机动作",
                "random.action",
                schedule.random_action_count,
                random_enabled,
            ),
            self._random_definition(
                "system.random_meme",
                "随机表情",
                "random.meme",
                schedule.random_meme_count,
                random_enabled,
            ),
            {
                **self._random_definition(
                    "system.random_whisper",
                    "随机碎碎念",
                    "whisper",
                    schedule.random_whisper_count,
                    random_enabled,
                ),
                "content_mode": "llm_at_run",
                "payload": {
                    "prompt": prompts.WHISPER_INSTRUCTION,
                    "fallback": "……",
                },
            },
            {
                "id": "system.weather",
                "title": "天气展示",
                "action": "weather.show",
                "recurrence": {
                    "freq": "daily_random",
                    "count": 1,
                    "window": list(schedule.random_window),
                    "min_gap_sec": schedule.random_min_gap_sec,
                },
                "payload": {"fallback": "今天也要照顾好自己呀。"},
                "content_mode": "llm_at_run",
                "grace_sec": 300,
                "priority": 60,
                "protected": True,
                "source": "system",
                # Weather source is intentionally a future extension.
                "enabled": False,
            },
            {
                "id": "system.wallpaper_refresh",
                "title": "更新壁纸",
                "action": "wallpaper.refresh",
                "recurrence": {"freq": "on_demand"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 86400,
                "priority": 80,
                "protected": True,
                "source": "system",
                "enabled": bool(self.config.wallpaper.enabled),
            },
        ]
        for definition in definitions:
            self.db.upsert_definition(definition)

    def _random_definition(
        self,
        definition_id: str,
        title: str,
        action: str,
        count: int,
        enabled: bool,
    ) -> dict[str, Any]:
        schedule = self.config.schedule
        return {
            "id": definition_id,
            "title": title,
            "action": action,
            "recurrence": {
                "freq": "daily_random",
                "count": int(count),
                "window": list(schedule.random_window),
                "min_gap_sec": int(schedule.random_min_gap_sec),
            },
            "payload": {},
            "content_mode": "static",
            "grace_sec": 300,
            "priority": 60,
            "protected": True,
            "source": "system",
            "enabled": bool(enabled and count > 0),
        }

    # ------------------------------------------------------------------
    # planner: ensure occurrences
    # ------------------------------------------------------------------
    def ensure_occurrences(self, now: datetime | None = None) -> None:
        now = now or self._now()
        try:
            self._cancel_stale_night_occurrences(now)
            self._ensure_night_occurrences(now)
            for definition in self.db.list_definitions(enabled_only=True):
                recurrence = definition.get("recurrence")
                if not isinstance(recurrence, dict):
                    continue
                freq = recurrence.get("freq")
                if freq in ("night_chain", "on_demand"):
                    continue
                if freq == "daily_random":
                    self._ensure_daily_random(definition, now)
                else:
                    self._ensure_recurring(definition, now)
            self._reschedule_missed_reminders(now)
        except Exception:
            log.exception("planner ensure failed")
        self._last_ensure = now.timestamp()

    def _night_payload(self, start_dt: datetime) -> dict[str, Any]:
        return {"night_start": start_dt.isoformat()}

    def _insert_night_event(
        self,
        definition_id: str,
        key_suffix_dt: datetime,
        scheduled_dt: datetime,
        prepared_payload: dict[str, Any],
        *,
        prepared_text: str | None = None,
        prepared_meme: str | None = None,
        status: str = "ready",
        skip_reason: str | None = None,
    ) -> dict[str, Any] | None:
        key = f"{definition_id}:{_iso_minute(key_suffix_dt)}"
        existing = self.db.get_occurrence_by_key(key)
        if existing is not None:
            return existing
        occurrence, _ = self.db.insert_occurrence(
            definition_id=definition_id,
            occurrence_key=key,
            scheduled_at=scheduled_dt.timestamp(),
            scheduled_local=scheduled_dt.isoformat(),
            status=status,
            prepared_text=prepared_text,
            prepared_meme=prepared_meme,
            prepared_payload=prepared_payload,
            skip_reason=skip_reason,
        )
        return occurrence

    def _ensure_night_occurrences(self, now: datetime) -> None:
        night = self.config.night
        if not night.enabled:
            return
        horizon = self.config.schedule.horizon_days
        today = now.date()
        for offset in range(-1, horizon + 1):
            start_date = today + timedelta(days=offset)
            start_dt, wake_dt, mute_start_dt, mute_end_dt = night_window(
                start_date, night
            )
            night_payload = self._night_payload(start_dt)
            self._insert_night_event(
                "system.night_enter",
                start_dt,
                start_dt,
                dict(night_payload),
            )
            self._insert_night_event(
                "system.mute_start",
                mute_start_dt,
                mute_start_dt,
                dict(night_payload),
            )
            self._insert_night_event(
                "system.mute_end",
                mute_end_dt,
                mute_end_dt,
                dict(night_payload),
            )
            self._insert_night_event(
                "system.night_exit",
                wake_dt,
                wake_dt,
                dict(night_payload),
            )

            # Fixed greetings are selected at preparation time, never at run time.
            goodnight_date = start_date.isoformat()
            goodnight_key_month = start_dt
            self._insert_greeting(
                "system.goodnight",
                SLOT_GOODNIGHT,
                goodnight_key_month,
                start_dt,
                goodnight_date,
                night_payload,
            )
            goodmorning_date = wake_dt.date().isoformat()
            self._insert_greeting(
                "system.goodmorning",
                SLOT_GOODMORNING,
                wake_dt,
                wake_dt,
                goodmorning_date,
                night_payload,
            )

    def _insert_greeting(
        self,
        definition_id: str,
        slot: str,
        key_dt: datetime,
        scheduled_dt: datetime,
        event_date: str,
        night_payload: dict[str, Any],
    ) -> None:
        key = f"{definition_id}:{_iso_minute(key_dt)}"
        if self.db.get_occurrence_by_key(key) is not None:
            return
        if self.db.send_record_exists(slot, event_date):
            self.db.insert_occurrence(
                definition_id=definition_id,
                occurrence_key=key,
                scheduled_at=scheduled_dt.timestamp(),
                scheduled_local=scheduled_dt.isoformat(),
                status="skipped",
                prepared_payload=dict(night_payload),
                skip_reason="duplicate",
            )
            return
        picked = self.sentences.select_greeting(
            slot,
            scheduled_dt,
            usage=self.db.sentence_usage(),
            available_memes=self.memes.names,
            now=scheduled_dt.timestamp(),
        )
        if picked is None:
            self.db.insert_occurrence(
                definition_id=definition_id,
                occurrence_key=key,
                scheduled_at=scheduled_dt.timestamp(),
                scheduled_local=scheduled_dt.isoformat(),
                status="skipped",
                prepared_payload=dict(night_payload),
                skip_reason="no_content",
            )
            return
        payload = dict(night_payload)
        payload.update(
            {
                "slot": slot,
                "line_id": picked.get("line_id"),
                "time_band": self._time_band(scheduled_dt),
            }
        )
        self.db.insert_occurrence(
            definition_id=definition_id,
            occurrence_key=key,
            scheduled_at=scheduled_dt.timestamp(),
            scheduled_local=scheduled_dt.isoformat(),
            status="ready",
            prepared_text=picked.get("text"),
            prepared_meme=picked.get("meme"),
            prepared_payload=payload,
        )

    @staticmethod
    def _time_band(value: datetime) -> str:
        hour = value.hour
        if hour < 5:
            return "late_night"
        if hour < 12:
            return "morning"
        if hour < 14:
            return "noon"
        if hour < 18:
            return "afternoon"
        return "evening"

    def _cancel_stale_night_occurrences(self, now: datetime) -> None:
        """Cancel future night-chain instances that no longer match config."""

        night = self.config.night
        expected: dict[tuple[str, str], tuple[float, str]] = {}
        if night.enabled:
            today = now.date()
            for offset in range(-1, self.config.schedule.horizon_days + 1):
                start_date = today + timedelta(days=offset)
                start_dt, wake_dt, mute_start_dt, mute_end_dt = night_window(
                    start_date, night
                )
                marker = start_dt.isoformat()
                expected[("system.night_enter", marker)] = (
                    start_dt.timestamp(),
                    _iso_minute(start_dt),
                )
                expected[("system.goodnight", marker)] = (
                    start_dt.timestamp(),
                    _iso_minute(start_dt),
                )
                expected[("system.mute_start", marker)] = (
                    mute_start_dt.timestamp(),
                    _iso_minute(mute_start_dt),
                )
                expected[("system.mute_end", marker)] = (
                    mute_end_dt.timestamp(),
                    _iso_minute(mute_end_dt),
                )
                expected[("system.night_exit", marker)] = (
                    wake_dt.timestamp(),
                    _iso_minute(wake_dt),
                )
                expected[("system.goodmorning", marker)] = (
                    wake_dt.timestamp(),
                    _iso_minute(wake_dt),
                )

        now_ts = now.timestamp()
        definitions = (
            "system.night_enter",
            "system.goodnight",
            "system.mute_start",
            "system.mute_end",
            "system.night_exit",
            "system.goodmorning",
        )
        for definition_id in definitions:
            for occurrence in self.db.pending_occurrences(
                definition_id=definition_id
            ):
                payload = _json_dict(occurrence.get("prepared_payload"))
                marker = str(payload.get("night_start") or "")
                if payload.get("catchup"):
                    if definition_id in ("system.night_enter", "system.mute_start"):
                        if night.enabled and (definition_id, marker) in expected:
                            continue
                        stale = True
                    elif definition_id in ("system.night_exit", "system.mute_end"):
                        # Safe exits stay valid even if the template changed.
                        continue
                    else:
                        stale = True
                else:
                    expected_entry = expected.get((definition_id, marker))
                    stale = expected_entry is None
                    if expected_entry is not None:
                        expected_ts, expected_key_dt = expected_entry
                        # Deliberately delayed mute.start is managed by disturbance.
                        is_delayed = definition_id == "system.mute_start" and bool(
                            payload.get("delayed")
                        )
                        if is_delayed:
                            base = _as_datetime(
                                str(payload.get("base_mute_start") or "") or None
                            )
                            if base is not None and abs(base.timestamp() - expected_ts) > 1.0:
                                stale = True
                        if not is_delayed and abs(occurrence["scheduled_at"] - expected_ts) > 1.0:
                            stale = True
                        expected_key = f"{definition_id}:{expected_key_dt}"
                        if not is_delayed and not occurrence["occurrence_key"].startswith(
                            expected_key
                        ):
                            stale = True
                if not stale:
                    continue
                if occurrence["scheduled_at"] <= now_ts and occurrence[
                    "status"
                ] == "planned":
                    continue
                self.db.mark_occurrence(
                    occurrence["id"],
                    "cancelled",
                    actor="system",
                    event_type="cancel",
                    detail="template changed; stale night occurrence",
                )

    # ----- generic recurrence (reminders / maintenance / model events) -----
    def _ensure_recurring(self, definition: dict[str, Any], now: datetime) -> None:
        recurrence = _json_dict(definition.get("recurrence"))
        freq = recurrence.get("freq")
        if freq not in ("once", "daily", "weekly", "monthly", "yearly"):
            log.warning("忽略未知重复规则：%s (%s)", definition["id"], freq)
            return
        now_ts = now.timestamp()
        if freq == "once":
            at = _as_datetime(recurrence.get("at"))
            if at is None:
                return
            if at.timestamp() < now_ts - 86400:
                return
            dates = [(at, at)]
        else:
            try:
                clock = parse_hhmm(str(recurrence.get("time") or ""))
            except ValueError:
                log.warning("重复规则时间无效：%s", definition["id"])
                return
            start_date: date | None = None
            raw_start = recurrence.get("start")
            if raw_start:
                try:
                    start_date = date.fromisoformat(str(raw_start))
                except ValueError:
                    log.warning(
                        "重复规则开始日期无效：%s (%s)",
                        definition["id"],
                        raw_start,
                    )
            today = now.date()
            dates = []
            for offset in range(-1, self.config.schedule.horizon_days + 1):
                day = today + timedelta(days=offset)
                if start_date is not None and day < start_date:
                    continue
                if not self._recurrence_matches(day, recurrence):
                    continue
                scheduled = datetime.combine(day, clock)
                dates.append((scheduled, scheduled))
        until_date = self._until_date(recurrence)
        for scheduled_dt, key_dt in dates:
            if until_date is not None and scheduled_dt.date() > until_date:
                continue
            if scheduled_dt.timestamp() < now_ts - 86400:
                continue
            key = f"{definition['id']}:{_iso_minute(key_dt)}"
            if self.db.get_occurrence_by_key(key) is not None:
                continue
            payload = _json_dict(definition.get("payload"))
            prepared_text = (
                str(payload.get("text"))
                if payload.get("text") is not None
                else None
            )
            self.db.insert_occurrence(
                definition_id=definition["id"],
                occurrence_key=key,
                scheduled_at=scheduled_dt.timestamp(),
                scheduled_local=scheduled_dt.isoformat(),
                status="ready",
                prepared_text=prepared_text,
                prepared_meme=payload.get("meme"),
                prepared_payload=None,
            )

    @staticmethod
    def _recurrence_matches(day: date, recurrence: dict[str, Any]) -> bool:
        freq = recurrence.get("freq")
        if freq == "daily":
            return True
        if freq == "weekly":
            days = recurrence.get("days") or []
            return day.isoweekday() in {
                int(item) for item in days if isinstance(item, (int, float))
            }
        if freq == "monthly":
            try:
                return day.day == int(recurrence.get("day"))
            except (TypeError, ValueError):
                return False
        if freq == "yearly":
            try:
                return (
                    day.month == int(recurrence.get("month"))
                    and day.day == int(recurrence.get("day"))
                )
            except (TypeError, ValueError):
                return False
        return False

    @staticmethod
    def _until_date(recurrence: dict[str, Any]) -> date | None:
        until = recurrence.get("until")
        if not until:
            return None
        try:
            return date.fromisoformat(str(until)[:10])
        except ValueError:
            return None

    # ----- daily_random (system random events, disabled by default) ---------
    def _ensure_daily_random(self, definition: dict[str, Any], now: datetime) -> None:
        recurrence = _json_dict(definition.get("recurrence"))
        count = int(recurrence.get("count") or 0)
        if count <= 0:
            return
        window_raw = recurrence.get("window") or self.config.schedule.random_window
        try:
            window_start = parse_hhmm(str(window_raw[0]))
            window_end = parse_hhmm(str(window_raw[1]))
        except (ValueError, IndexError, TypeError):
            log.warning("随机事件窗口无效：%s", definition["id"])
            return
        min_gap = int(recurrence.get("min_gap_sec") or 0)
        for offset in range(0, self.config.schedule.horizon_days + 1):
            day = now.date() + timedelta(days=offset)
            times = self._random_times(
                definition["id"], day, count, window_start, window_end, min_gap
            )
            for index, scheduled_dt in enumerate(times, start=1):
                key = f"{definition['id']}:{day.isoformat()}:{index:02d}"
                if self.db.get_occurrence_by_key(key) is not None:
                    continue
                prepared_payload, prepared_text, prepared_meme = self._prepare_random(
                    definition, scheduled_dt
                )
                self.db.insert_occurrence(
                    definition_id=definition["id"],
                    occurrence_key=key,
                    scheduled_at=scheduled_dt.timestamp(),
                    scheduled_local=scheduled_dt.isoformat(),
                    status="ready",
                    prepared_text=prepared_text,
                    prepared_meme=prepared_meme,
                    prepared_payload=prepared_payload,
                )

    def _random_times(
        self,
        definition_id: str,
        day: date,
        count: int,
        window_start: Any,
        window_end: Any,
        min_gap: int,
    ) -> list[datetime]:
        rng = random.Random(f"{definition_id}:{day.isoformat()}")
        start_dt = datetime.combine(day, window_start)
        end_dt = datetime.combine(day, window_end)
        intervals: list[tuple[datetime, datetime]] = [(start_dt, end_dt)]
        night = self.config.night
        if night.enabled:
            day_start = datetime.combine(day, datetime.min.time())
            day_end = day_start + timedelta(days=1)
            for offset in (-1, 0):
                window = night_window(day + timedelta(days=offset), night)
                night_start, wake, _, _ = window
                clip_start = max(night_start, day_start)
                clip_end = min(wake, day_end)
                if clip_start >= clip_end:
                    continue
                intervals = self._subtract_interval(intervals, clip_start, clip_end)
        candidates: list[datetime] = []
        for left, right in intervals:
            cursor = left
            while cursor < right:
                candidates.append(cursor)
                cursor += timedelta(minutes=1)
        if not candidates:
            return []
        selected: list[datetime] = []
        attempts = 0
        while len(selected) < count and attempts < 5000:
            attempts += 1
            candidate = rng.choice(candidates)
            if all(
                abs((candidate - chosen).total_seconds()) >= min_gap
                for chosen in selected
            ):
                selected.append(candidate)
        selected.sort()
        return selected

    @staticmethod
    def _subtract_interval(
        intervals: list[tuple[datetime, datetime]],
        cut_start: datetime,
        cut_end: datetime,
    ) -> list[tuple[datetime, datetime]]:
        result: list[tuple[datetime, datetime]] = []
        for left, right in intervals:
            if cut_end <= left or cut_start >= right:
                result.append((left, right))
                continue
            if cut_start > left:
                result.append((left, cut_start))
            if cut_end < right:
                result.append((cut_end, right))
        return result

    def _prepare_random(
        self, definition: dict[str, Any], scheduled_dt: datetime
    ) -> tuple[dict[str, Any] | None, str | None, str | None]:
        action = definition.get("action")
        rng = random.Random(f"{definition['id']}:{scheduled_dt.isoformat()}")
        if action == "random.action":
            names = animations.chat_action_names()
            if names:
                return {"animation": rng.choice(names)}, None, None
            return None, None, None
        if action == "random.meme":
            entry = self.memes.pick_random(rng=rng)
            if entry is not None:
                return {"meme": entry.name}, None, entry.name
            return None, None, None
        return None, None, None

    # ----- missed reminder -> deterministic resend ------------------------
    def _reschedule_missed_reminders(self, now: datetime) -> None:
        now_ts = now.timestamp()
        resend_window = self.config.schedule.reminder_resend_window_sec
        for definition in self.db.list_definitions(enabled_only=True):
            if definition.get("action") != "reminder":
                continue
            for occurrence in self.db.pending_occurrences(
                definition_id=definition["id"]
            ):
                payload = _json_dict(occurrence.get("prepared_payload"))
                if payload.get("resend_of"):
                    continue
                grace = int(occurrence.get("grace_sec", 300))
                if now_ts <= occurrence["scheduled_at"] + grace:
                    continue
                deadline = occurrence["scheduled_at"] + grace + resend_window
                resend_key = occurrence["occurrence_key"] + ":resend"
                if now_ts <= deadline:
                    if self.db.get_occurrence_by_key(resend_key) is None:
                        self.db.insert_occurrence(
                            definition_id=definition["id"],
                            occurrence_key=resend_key,
                            scheduled_at=now_ts,
                            scheduled_local=now.isoformat(),
                            status="ready",
                            prepared_text=occurrence.get("prepared_text"),
                            prepared_meme=occurrence.get("prepared_meme"),
                            prepared_payload={
                                **payload,
                                "resend_of": occurrence["occurrence_key"],
                                "deadline": deadline,
                                "original_scheduled_at": occurrence["scheduled_at"],
                            },
                        )
                        self.db.log_event(
                            "edit",
                            occurrence_id=occurrence["id"],
                            definition_id=definition["id"],
                            actor="system",
                            detail="missed reminder; created resend occurrence",
                        )
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="late",
                    actor="system",
                    event_type="skip",
                    detail="missed reminder window handled",
                )

    # ------------------------------------------------------------------
    # planner: reconcile switches with the schedule
    # ------------------------------------------------------------------
    def _pending_for_night(
        self,
        definition_id: str,
        night_marker: str,
        now_ts: float,
        *,
        allow_future: bool = True,
    ) -> bool:
        for occurrence in self.db.pending_occurrences(definition_id=definition_id):
            payload = _json_dict(occurrence.get("prepared_payload"))
            if str(payload.get("night_start") or "") != night_marker:
                continue
            grace = int(occurrence.get("grace_sec", 300))
            if occurrence["scheduled_at"] + grace <= now_ts:
                continue
            if not allow_future and occurrence["scheduled_at"] > now_ts + 60:
                continue
            return True
        return False

    def _has_recent_pending(
        self, definition_id: str, now_ts: float, grace_sec: int = 300
    ) -> bool:
        for occurrence in self.db.pending_occurrences(definition_id=definition_id):
            if occurrence["scheduled_at"] > now_ts + 60:
                continue
            if occurrence["scheduled_at"] + max(grace_sec, occurrence["grace_sec"]) <= now_ts:
                continue
            return True
        return False

    @staticmethod
    def _mute_skip_key(night_marker: str) -> str:
        return f"system.mute_start:{night_marker}:skipped_by_disturb"

    def _mute_given_up(self, night_marker: str) -> bool:
        return (
            self.db.get_occurrence_by_key(self._mute_skip_key(night_marker))
            is not None
        )

    def _mark_mute_given_up(
        self,
        night_marker: str,
        window: tuple[datetime, datetime, datetime, datetime],
        now: datetime,
    ) -> None:
        key = self._mute_skip_key(night_marker)
        if self.db.get_occurrence_by_key(key) is not None:
            return
        self.db.insert_occurrence(
            definition_id="system.mute_start",
            occurrence_key=key,
            scheduled_at=window[3].timestamp(),
            scheduled_local=window[3].isoformat(),
            status="skipped",
            prepared_payload={
                "night_start": night_marker,
                "skipped_by_disturb": True,
            },
            skip_reason="disturb_delay",
        )

    def _create_catchup(
        self,
        definition_id: str,
        now: datetime,
        marker: str,
        *,
        sleep_only: bool = False,
        detail: str = "state catch-up",
    ) -> None:
        now_ts = now.timestamp()
        key = f"{definition_id}:catchup:{now_ts:.3f}:{time.time_ns()}"
        payload = {"night_start": marker, "catchup": True}
        if sleep_only:
            payload["sleep_only"] = True
        occurrence, _ = self.db.insert_occurrence(
            definition_id=definition_id,
            occurrence_key=key,
            scheduled_at=now_ts,
            scheduled_local=now.isoformat(),
            status="ready",
            prepared_payload=payload,
        )
        if occurrence is not None:
            self.db.log_event(
                "edit",
                occurrence_id=occurrence["id"],
                definition_id=definition_id,
                actor="system",
                detail=detail,
            )

    def reconcile_state(self, now: datetime | None = None) -> None:
        now = now or self._now()
        now_ts = now.timestamp()
        night = self.config.night
        window = current_night_window(now, night) if night.enabled else None
        expected_active = window is not None
        expected_muted = bool(window and window[2] <= now < window[3])
        expected_sleeping = bool(
            window and now >= window[2] and now < window[1]
        )

        try:
            if not expected_active:
                if self.night_active or self.muted or self.sleeping:
                    if not self._has_recent_pending("system.night_exit", now_ts):
                        marker = now.date().isoformat()
                        self._create_catchup(
                            "system.night_exit",
                            now,
                            marker,
                            detail="outside night window; catch-up exit",
                        )
                return

            marker = window[0].isoformat() if window else ""
            if expected_active and not self.night_active:
                if not self._pending_for_night(
                    "system.night_enter", marker, now_ts
                ):
                    self._create_catchup(
                        "system.night_enter",
                        now,
                        marker,
                        detail="night window active; catch-up enter",
                    )
            mute_given_up = self._mute_given_up(marker)
            if expected_muted != self.muted and not mute_given_up:
                if expected_muted:
                    if not self._pending_for_night(
                        "system.mute_start", marker, now_ts
                    ):
                        self._create_catchup(
                            "system.mute_start",
                            now,
                            marker,
                            detail="mute window active; catch-up mute.start",
                        )
                else:
                    if not self._pending_for_night(
                        "system.mute_end", marker, now_ts
                    ):
                        self._create_catchup(
                            "system.mute_end",
                            now,
                            marker,
                            detail="mute window over; catch-up mute.end",
                        )
            if (
                expected_sleeping
                and not self.sleeping
                and not mute_given_up
            ):
                if not self._pending_for_night(
                    "system.mute_start", marker, now_ts
                ):
                    self._create_catchup(
                        "system.mute_start",
                        now,
                        marker,
                        sleep_only=not expected_muted,
                        detail="sleeping window active; catch-up sleep state",
                    )
        except Exception:
            log.exception("state reconciliation failed")

    # ------------------------------------------------------------------
    # dispatcher loop
    # ------------------------------------------------------------------
    async def _run_loop(self) -> None:
        while not self._stopping:
            await asyncio.sleep(1.0)
            if self._stopping:
                break
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("schedule dispatcher tick failed")

    async def tick(self, now: datetime | None = None) -> None:
        now = now or self._now()
        now_ts = now.timestamp()
        interval = self.config.schedule.ensure_interval_sec
        if now_ts - self._last_ensure >= interval:
            self.ensure_occurrences(now)
            self.reconcile_state(now)
        due = self.db.due_occurrences(now_ts, self.config.schedule.batch_cap)
        for occurrence in due:
            if occurrence["id"] in self._in_flight:
                continue
            await self._process(occurrence, now)

    async def _process(self, occurrence: dict[str, Any], now: datetime) -> None:
        now_ts = now.timestamp()
        action = occurrence.get("action") or ""
        definition_payload = _json_dict(occurrence.get("definition_payload"))
        prepared_payload = _json_dict(occurrence.get("prepared_payload"))
        grace = int(occurrence.get("grace_sec", 300))

        if action == "wallpaper.refresh":
            if self.wallpaper is None or not self.config.wallpaper.enabled:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="disabled",
                    detail="wallpaper refresh disabled",
                )
                return
            # Wallpaper refresh is infrastructure work, not a chat bubble.  It
            # deliberately ignores night/mute/no-client and catches up even if
            # the server was offline past its nominal grace window.
            self._start_wallpaper_refresh(occurrence, prepared_payload)
            return

        if action in RANDOM_ACTIONS:
            if self.night_active:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="night",
                    detail="random event paused during night",
                )
                return
            if not self.has_active_client():
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="no_client",
                    detail="no active page for random event",
                )
                return
            if self.muted:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="muted",
                    detail="global mute for random event",
                )
                return
        elif action in GREETING_EVENT_TYPES:
            if not self.has_active_client():
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="no_client",
                    detail="greeting skipped without an active page",
                )
                return
        elif action == "reminder":
            is_resend = bool(prepared_payload.get("resend_of"))
            if not is_resend:
                if now_ts > occurrence["scheduled_at"] + grace:
                    # Planner turns this into a fresh resend occurrence.
                    return
                if not self.has_active_client() or self.muted:
                    # Keep it ready; the planner rotates to a resend after grace.
                    return
            else:
                deadline = prepared_payload.get("deadline")
                if deadline is not None and now_ts > float(deadline):
                    self.db.mark_occurrence(
                        occurrence["id"],
                        "skipped",
                        skip_reason="late",
                        detail="reminder resend window expired",
                    )
                    return
                if not self.has_active_client() or self.muted:
                    return
        elif action in ("message.fixed", "whisper", "weather.show"):
            if not self.has_active_client():
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="no_client",
                    detail="no active page for message",
                )
                return

        if action != "reminder" and now_ts > occurrence["scheduled_at"] + grace:
            self.db.mark_occurrence(
                occurrence["id"],
                "skipped",
                skip_reason="late",
                detail="occurrence exceeded grace window",
            )
            return

        if action == "weather.show":
            self.db.mark_occurrence(
                occurrence["id"],
                "skipped",
                skip_reason="unsupported",
                detail="weather data source is not configured",
            )
            return

        if occurrence.get("content_mode") == "llm_at_run" and action == "whisper":
            self._start_slow_event(occurrence)
            return

        try:
            self._execute_occurrence(occurrence, now, definition_payload, prepared_payload)
        except Exception as exc:
            log.exception("event execution failed: %s", occurrence.get("occurrence_key"))
            self.db.mark_occurrence(
                occurrence["id"],
                "failed",
                error=str(exc)[:500],
                actor="system",
                event_type="failed",
                detail=f"execution failed: {exc}",
            )

    # ----- slow llm_at_run (independent task, concurrency 1) --------------
    def _start_slow_event(self, occurrence: dict[str, Any]) -> None:
        if occurrence["id"] in self._in_flight:
            return
        self._in_flight.add(occurrence["id"])
        task = asyncio.create_task(
            self._run_slow_event(occurrence), name=f"pet-event-{occurrence['id']}"
        )
        self._slow_tasks.add(task)

        def _done(completed: asyncio.Task[None], occ_id: int = occurrence["id"]) -> None:
            self._in_flight.discard(occ_id)
            self._slow_tasks.discard(completed)

        task.add_done_callback(_done)

    async def _run_slow_event(self, occurrence: dict[str, Any]) -> None:
        action = occurrence.get("action")
        prepared_payload = _json_dict(occurrence.get("prepared_payload"))
        definition_payload = _json_dict(occurrence.get("definition_payload"))
        fallback = str(
            definition_payload.get("fallback")
            or prepared_payload.get("fallback")
            or ""
        ).strip()
        text: str | None = None
        meme: str | None = None
        try:
            async with self._llm_sem:
                if action == "whisper":
                    text, meme = await self._generate_whisper(occurrence)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("llm_at_run event failed: %s", exc)
            text = fallback or None
        if text is None and fallback:
            text = fallback
        if not text:
            self.db.mark_occurrence(
                occurrence["id"],
                "skipped",
                skip_reason="no_content",
                detail="llm_at_run produced no fallback",
            )
            return
        if self.muted or self.night_active:
            self.db.mark_occurrence(
                occurrence["id"],
                "skipped",
                skip_reason="night" if self.night_active else "muted",
                detail="random content suppressed by night/mute state",
            )
            return
        if not self.has_active_client():
            self.db.mark_occurrence(
                occurrence["id"],
                "skipped",
                skip_reason="no_client",
                detail="no active page when slow content was ready",
            )
            return
        message = {
            "role": "assistant",
            "content": text,
            "kind": "whisper",
            "action": None,
            "meme": meme,
        }
        result = self.db.complete_occurrence(
            occurrence["id"],
            message=message,
            prepared_text=text,
            prepared_meme=meme,
            detail="llm_at_run executed",
        )
        if result.get("message"):
            self.on_message(result["message"])

    # ----- asynchronous wallpaper refresh (no client required) -------------
    def _start_wallpaper_refresh(
        self, occurrence: dict[str, Any], prepared_payload: dict[str, Any] | None = None
    ) -> None:
        if occurrence["id"] in self._in_flight:
            return
        self._in_flight.add(occurrence["id"])
        task = asyncio.create_task(
            self._run_wallpaper_refresh(occurrence, prepared_payload or {}),
            name=f"pet-wallpaper-{occurrence['id']}",
        )
        self._slow_tasks.add(task)

        def _done(completed: asyncio.Task[None], occ_id: int = occurrence["id"]) -> None:
            self._in_flight.discard(occ_id)
            self._slow_tasks.discard(completed)

        task.add_done_callback(_done)

    async def _run_wallpaper_refresh(
        self, occurrence: dict[str, Any], prepared_payload: dict[str, Any]
    ) -> None:
        if self.wallpaper is None:
            self.db.mark_occurrence(
                occurrence["id"],
                "failed",
                error="wallpaper service unavailable",
                detail="wallpaper refresh failed: service unavailable",
            )
            return
        try:
            report = await self.wallpaper.refresh_async()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("wallpaper refresh failed")
            self.db.mark_occurrence(
                occurrence["id"],
                "failed",
                error=str(exc)[:500],
                detail=f"wallpaper refresh failed: {exc}",
            )
            return
        payload = {
            "reason": prepared_payload.get("reason", "needs_refresh"),
            "report": report.as_dict(),
            "current_id": self.wallpaper.snapshot().get("current", {}).get("id")
            if self.wallpaper.snapshot().get("current")
            else None,
        }
        if not report.ok:
            self.db.mark_occurrence(
                occurrence["id"],
                "failed",
                error="no wallpaper was refreshed",
                detail=f"wallpaper refresh produced nothing: {report.detail}",
            )
            return
        self.db.complete_occurrence(
            occurrence["id"],
            prepared_payload=payload,
            detail=report.detail,
        )

    async def _generate_whisper(
        self, occurrence: dict[str, Any]
    ) -> tuple[str | None, str | None]:
        if not self.llm.available:
            return None, None
        now = self._now()
        system = prompts.system_prompt(
            self.config.pet.persona,
            self.config.pet.name,
            now,
            history_times=False,
        )
        meme_entry = None
        if self.config.memes.enabled and self.config.memes.whisper_enabled:
            meme_entry = self.memes.pick_random()
        instruction = str(
            _json_dict(occurrence.get("definition_payload")).get("prompt")
            or prompts.WHISPER_INSTRUCTION
        )
        if meme_entry is not None:
            instruction += prompts.whisper_meme_instruction(meme_entry.desc)
        raw = await self.llm.generate(system, [{"role": "user", "content": instruction}])
        text = prompts.clean_whisper(raw)
        if not text:
            return None, None
        return text, (meme_entry.name if meme_entry is not None else None)

    # ----- action execution ----------------------------------------------
    def _execute_occurrence(
        self,
        occurrence: dict[str, Any],
        now: datetime,
        definition_payload: dict[str, Any] | None = None,
        prepared_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        definition_payload = (
            definition_payload
            if definition_payload is not None
            else _json_dict(occurrence.get("definition_payload"))
        )
        prepared_payload = (
            prepared_payload
            if prepared_payload is not None
            else _json_dict(occurrence.get("prepared_payload"))
        )
        action = occurrence.get("action") or ""
        now_ts = now.timestamp()

        if action == "night.enter":
            self.night_active = True
            # A new night always starts awake; stale sleep/mute state is cleared
            # defensively so a missed previous exit cannot leak into this night.
            self.muted = False
            self.sleeping = False
            return self.db.complete_occurrence(
                occurrence["id"], detail="night.enter"
            )

        if action == "night.exit":
            self.night_active = False
            self.muted = False
            self.sleeping = False
            return self.db.complete_occurrence(
                occurrence["id"], detail="night.exit"
            )

        if action == "mute.start":
            sleep_only = bool(prepared_payload.get("sleep_only"))
            if not sleep_only:
                self.muted = True
            self.sleeping = True
            return self.db.complete_occurrence(
                occurrence["id"],
                detail="mute.start (sleep only)" if sleep_only else "mute.start",
            )

        if action == "mute.end":
            self.muted = False
            return self.db.complete_occurrence(
                occurrence["id"], detail="mute.end"
            )

        if action in GREETING_EVENT_TYPES:
            event_type = GREETING_EVENT_TYPES[action]
            event_date = str(occurrence.get("scheduled_local") or "")[:10]
            if not event_date:
                event_date = now.date().isoformat()
            if self.db.send_record_exists(event_type, event_date):
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="duplicate",
                    detail="greeting already recorded for this date",
                )
                return {"ok": False, "duplicate": True, "message": None}
            text = occurrence.get("prepared_text")
            if not text:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="no_content",
                    detail="greeting had no prepared text",
                )
                return {"ok": False, "duplicate": False, "message": None}
            meme = occurrence.get("prepared_meme")
            message = {
                "role": "assistant",
                "content": text,
                "kind": "whisper",
                "action": None,
                "meme": meme,
                "created_at": now_ts,
            }
            send_record = {
                "event_type": event_type,
                "event_date": event_date,
                "line_id": prepared_payload.get("line_id"),
                "text_snapshot": text,
                "meme_snapshot": meme,
            }
            result = self.db.complete_occurrence(
                occurrence["id"],
                message=message,
                send_record=send_record,
                detail=f"{event_type} prepared and sent",
            )
            if result.get("message"):
                self.on_message(result["message"])
            return result

        if action in ("reminder", "message.fixed"):
            text = occurrence.get("prepared_text") or definition_payload.get("text")
            if not text:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="no_content",
                    detail="fixed message has no text",
                )
                return {"ok": False, "duplicate": False, "message": None}
            kind = str(definition_payload.get("kind") or "whisper")
            is_disturb = action == "message.fixed" and kind == "disturb"
            if is_disturb:
                message_kind = "chat"
                message_action = (
                    None if prepared_payload.get("safe") else animations.TEMPER
                )
            else:
                message_kind = "chat" if kind == "chat" else "whisper"
                message_action = definition_payload.get("action")
            meme = occurrence.get("prepared_meme") or definition_payload.get("meme")
            record = None
            if is_disturb:
                event_date = str(
                    prepared_payload.get("event_date")
                    or now.date().isoformat()
                )
                record = {
                    "event_type": "disturb",
                    "event_date": event_date,
                    "line_id": prepared_payload.get("line_id"),
                    "text_snapshot": text,
                    "meme_snapshot": meme,
                }
            message = {
                "role": "assistant",
                "content": text,
                "kind": message_kind,
                "action": message_action,
                "meme": meme,
                "created_at": now_ts,
            }
            result = self.db.complete_occurrence(
                occurrence["id"],
                message=message,
                send_record=record,
                detail=(
                    f"disturb reply ({prepared_payload.get('trigger') or 'unknown'})"
                    if is_disturb
                    else f"{action} sent"
                ),
            )
            if result.get("message"):
                self.on_message(result["message"])
            return result

        if action == "random.action":
            name = prepared_payload.get("animation") or definition_payload.get(
                "animation"
            )
            if name:
                self.latest_animation = {
                    "id": int(occurrence["id"]),
                    "name": str(name),
                    "kind": "action",
                    "created_at": now_ts,
                }
                self.on_animation(str(name), "action", str(occurrence["id"]))
            return self.db.complete_occurrence(
                occurrence["id"], detail=f"random action: {name}"
            )

        if action == "random.meme":
            meme = occurrence.get("prepared_meme") or prepared_payload.get("meme")
            if not meme:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="no_content",
                    detail="no meme available",
                )
                return {"ok": False, "duplicate": False, "message": None}
            message = {
                "role": "assistant",
                "content": "",
                "kind": "whisper",
                "action": None,
                "meme": meme,
                "created_at": now_ts,
            }
            result = self.db.complete_occurrence(
                occurrence["id"],
                message=message,
                detail=f"random meme: {meme}",
            )
            if result.get("message"):
                self.on_message(result["message"])
            return result

        if action == "maintenance.cleanup":
            retention = timedelta(days=self.config.schedule.retention_days)
            log_retention = timedelta(days=self.config.schedule.log_retention_days)
            removed_occ = self.db.cleanup_occurrences((now - retention).timestamp())
            removed_logs = self.db.cleanup_logs((now - log_retention).timestamp())
            return self.db.complete_occurrence(
                occurrence["id"],
                detail=f"cleaned occurrences={removed_occ}, logs={removed_logs}",
            )

        self.db.mark_occurrence(
            occurrence["id"],
            "failed",
            error=f"unsupported action: {action}",
            actor="system",
            event_type="retry",
            detail=f"unsupported action: {action}",
        )
        return {"ok": False, "duplicate": False, "message": None}

    # ------------------------------------------------------------------
    # disturbance + mute delay
    # ------------------------------------------------------------------
    def _cancel_pending_mute_starts(self, night_marker: str) -> int:
        cancelled = 0
        for occurrence in self.db.pending_occurrences(
            definition_id="system.mute_start"
        ):
            payload = _json_dict(occurrence.get("prepared_payload"))
            if str(payload.get("night_start") or "") != night_marker:
                continue
            self.db.mark_occurrence(
                occurrence["id"],
                "cancelled",
                actor="system",
                event_type="cancel",
                detail="delayed by disturbance",
            )
            cancelled += 1
        return cancelled

    def _delay_mute_start(self, window: tuple[datetime, datetime, datetime, datetime], now: datetime) -> None:
        if self.sleeping:
            return
        night_marker = window[0].isoformat()
        self._cancel_pending_mute_starts(night_marker)
        new_dt = now + timedelta(seconds=self.config.night.disturb_mute_delay_sec)
        if new_dt >= window[3]:
            self._mark_mute_given_up(night_marker, window, now)
            self.db.log_event(
                "cancel",
                definition_id="system.mute_start",
                actor="system",
                detail="delayed mute.start would pass mute.end; skipping mute tonight",
            )
            return
        key = f"system.mute_start:{night_marker}:delay:{time.time_ns()}"
        occurrence, created = self.db.insert_occurrence(
            definition_id="system.mute_start",
            occurrence_key=key,
            scheduled_at=new_dt.timestamp(),
            scheduled_local=new_dt.isoformat(),
            status="ready",
            prepared_payload={
                "night_start": night_marker,
                "delayed": True,
                "base_mute_start": window[2].isoformat(),
            },
        )
        if created and occurrence is not None:
            self.db.log_event(
                "edit",
                occurrence_id=occurrence["id"],
                definition_id="system.mute_start",
                actor="system",
                detail=f"mute.start delayed to {new_dt.isoformat()} by disturbance",
            )

    def disturb(self, trigger: str, *, text: str = "") -> dict[str, Any] | None:
        """Handle a night-time interaction and return the reply message, if any.

        The reply itself is a real occurrence (status ready, scheduled now) that
        goes through the same execution / transaction / logging path as the
        dispatcher.  It is simply executed synchronously for responsiveness.
        """

        if not self.config.night.enabled or not self.night_active:
            return None
        now = self._now()
        window = current_night_window(now, self.config.night)
        if window is None:
            return None
        now_ts = now.timestamp()
        night_marker = window[0].isoformat()
        event_date = window[0].date().isoformat()

        # Interacting before mute.start pushes bed-time ten minutes later.
        if not self.sleeping:
            try:
                self._delay_mute_start(window, now)
            except Exception:
                log.exception("failed to delay mute.start")

        is_safe = bool(text and self.sentences.is_distress(text))
        if not is_safe:
            latest = self.db.latest_send_record_for_date("disturb", event_date)
            cooldown = self.config.night.disturb_cooldown_sec
            if latest is not None and cooldown > 0:
                if now_ts - float(latest.get("created_at") or 0) < cooldown:
                    return None
            limit = self.config.night.disturb_max_per_night
            if limit > 0 and self.db.count_send_records_for_date(
                "disturb", event_date
            ) >= limit:
                return None

        if is_safe:
            safe = self.sentences.pick_safe_reply()
            if not safe:
                return None
            picked: dict[str, Any] | None = {
                "line_id": None,
                "text": safe,
                "meme": None,
            }
        else:
            picked = self.sentences.select_disturb(
                trigger,
                usage=self.db.sentence_usage(),
                available_memes=self.memes.names,
                now=now_ts,
            )
        if picked is None:
            return None
        key = f"system.disturb:{now_ts:.3f}:{time.time_ns()}"
        occurrence, _ = self.db.insert_occurrence(
            definition_id="system.disturb",
            occurrence_key=key,
            scheduled_at=now_ts,
            scheduled_local=now.isoformat(),
            status="ready",
            prepared_text=picked.get("text"),
            prepared_meme=picked.get("meme"),
            prepared_payload={
                "night_start": night_marker,
                "trigger": trigger,
                "event_date": event_date,
                "line_id": picked.get("line_id"),
                "safe": is_safe,
            },
        )
        if occurrence is None:
            return None
        result = self._execute_occurrence(occurrence, now)
        return result.get("message")

    # ------------------------------------------------------------------
    # schedule tools for the chat model (validated backend writes)
    # ------------------------------------------------------------------
    @staticmethod
    def tool_definitions() -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "schedule_get_context",
                    "description": "获取当前本地时间、星期、夜间状态、可创建动作与限额。",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "schedule_list_events",
                    "description": "查询某段本地日期范围内的日程定义与实例。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "start": {"type": "string", "description": "YYYY-MM-DD"},
                            "end": {"type": "string", "description": "YYYY-MM-DD"},
                        },
                        "required": ["start", "end"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "schedule_create_event",
                    "description": "创建一次性或重复的提醒/固定消息日程。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "action": {
                                "type": "string",
                                "enum": ["reminder", "message.fixed"],
                            },
                            "text": {"type": "string"},
                            "at": {
                                "type": "string",
                                "description": "一次性事件的绝对本地时间 YYYY-MM-DDTHH:MM",
                            },
                            "repeat": {
                                "type": "string",
                                "enum": ["none", "daily", "weekly", "monthly", "yearly"],
                            },
                            "time": {
                                "type": "string",
                                "description": "重复事件的本地时间 HH:MM",
                            },
                            "days": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": "weekly 的 ISO 星期 1-7",
                            },
                            "day": {"type": "integer"},
                            "month": {"type": "integer"},
                            "until": {
                                "type": "string",
                                "description": "重复结束日期 YYYY-MM-DD",
                            },
                        },
                        "required": ["title", "action", "text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "schedule_update_event",
                    "description": "修改系列或单次未执行事件。单次改时间等价于取消旧实例并新建实例。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "definition_id": {"type": "string"},
                            "occurrence_id": {"type": "integer"},
                            "scope": {"type": "string", "enum": ["series", "occurrence"]},
                            "title": {"type": "string"},
                            "text": {"type": "string"},
                            "at": {"type": "string"},
                            "time": {"type": "string"},
                            "repeat": {
                                "type": "string",
                                "enum": ["none", "daily", "weekly", "monthly", "yearly"],
                            },
                            "days": {"type": "array", "items": {"type": "integer"}},
                            "day": {"type": "integer"},
                            "month": {"type": "integer"},
                            "until": {"type": "string"},
                        },
                        "required": ["scope"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "schedule_cancel_event",
                    "description": "软取消系列或单次未执行事件，不物理删除。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "definition_id": {"type": "string"},
                            "occurrence_id": {"type": "integer"},
                            "scope": {"type": "string", "enum": ["series", "occurrence"]},
                        },
                        "required": ["scope"],
                    },
                },
            },
        ]

    def tool_context(self) -> dict[str, Any]:
        now = self._now()
        return {
            "now": now.isoformat(timespec="minutes"),
            "weekday": now.isoweekday(),
            "tz": "local",
            "night": self.public_state(),
            "allowed_actions": ["reminder", "message.fixed"],
            "allowed_repeats": ["none", "daily", "weekly", "monthly", "yearly"],
            "daily_create_limit": self.config.schedule.model_daily_create_limit,
            "note": "时间必须使用绝对本地时间且在将来；不确定时先问用户，不要猜测。",
        }

    def tool_call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        base = name.removeprefix("schedule_")
        if base == "get_context":
            return {"ok": True, "context": self.tool_context()}
        if base == "list_events":
            return self._tool_list_events(arguments)
        if base == "create_event":
            return self._tool_create_event(arguments)
        if base == "update_event":
            return self._tool_update_event(arguments)
        if base == "cancel_event":
            return self._tool_cancel_event(arguments)
        return {"ok": False, "error": "unknown_tool", "detail": name}

    @staticmethod
    def _parse_iso_local(value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        text = value.strip().replace(" ", "T")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed

    def _model_today_count(self) -> int:
        now = self._now()
        day_start = datetime.combine(now.date(), datetime.min.time()).timestamp()
        return self.db.count_model_definitions_since(day_start)

    def _tool_list_events(self, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            start = date.fromisoformat(str(arguments.get("start") or ""))
            end = date.fromisoformat(str(arguments.get("end") or ""))
        except ValueError:
            return {"ok": False, "error": "invalid_range"}
        if end < start:
            return {"ok": False, "error": "invalid_range"}
        if (end - start).days >= 60:
            return {"ok": False, "error": "range_too_large"}
        start_ts = datetime.combine(start, datetime.min.time()).timestamp()
        end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp()
        occurrences = self.db.occurrences_between(start_ts, end_ts, limit=200)
        definitions = self.db.list_definitions()
        return {
            "ok": True,
            "definitions": [
                {
                    "id": item["id"],
                    "title": item["title"],
                    "action": item["action"],
                    "recurrence": item["recurrence"],
                    "payload": item["payload"],
                    "protected": item["protected"],
                    "source": item["source"],
                    "enabled": item["enabled"],
                }
                for item in definitions
                if item["source"] != "system" or not item["protected"]
                or item["action"] in ("reminder", "message.fixed", "maintenance.cleanup")
            ],
            "occurrences": [
                {
                    "id": item["id"],
                    "definition_id": item["definition_id"],
                    "title": item["title"],
                    "action": item["action"],
                    "scheduled_at": item["scheduled_local"],
                    "status": item["status"],
                    "prepared_text": item["prepared_text"],
                }
                for item in occurrences
            ],
        }

    def _find_duplicate_definition(
        self,
        action: str,
        text: str,
        recurrence: dict[str, Any],
    ) -> str | None:
        for definition in self.db.list_definitions(enabled_only=True):
            if definition.get("protected"):
                continue
            if definition.get("action") != action:
                continue
            payload = _json_dict(definition.get("payload"))
            if str(payload.get("text") or "").strip() != text:
                continue
            existing_recurrence = definition.get("recurrence") or {}
            if not isinstance(existing_recurrence, dict):
                continue
            if {
                key: value
                for key, value in existing_recurrence.items()
                if key != "start"
            } == {
                key: value
                for key, value in recurrence.items()
                if key != "start"
            }:
                return str(definition["id"])
        return None

    def _tool_create_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        title = str(arguments.get("title") or "").strip()[:80]
        action = str(arguments.get("action") or "").strip()
        text = str(arguments.get("text") or "").strip()
        if not title:
            return {"ok": False, "error": "missing_title"}
        if action not in ("reminder", "message.fixed"):
            return {"ok": False, "error": "action_not_allowed"}
        if not text or len(text) > 300:
            return {"ok": False, "error": "invalid_text"}
        limit = self.config.schedule.model_daily_create_limit
        if limit >= 0 and self._model_today_count() >= limit:
            return {"ok": False, "error": "daily_limit_reached"}
        now = self._now()
        repeat = str(arguments.get("repeat") or "none").strip()
        at = self._parse_iso_local(arguments.get("at"))
        recurrence: dict[str, Any] | None = None
        if repeat == "none":
            if at is None:
                return {"ok": False, "error": "time_required"}
            if at <= now:
                return {"ok": False, "error": "time_in_past"}
            recurrence = {"freq": "once", "at": at.isoformat(timespec="minutes")}
        else:
            if repeat not in ("daily", "weekly", "monthly", "yearly"):
                return {"ok": False, "error": "repeat_not_allowed"}
            try:
                clock = parse_hhmm(str(arguments.get("time") or ""))
            except ValueError:
                return {"ok": False, "error": "time_required"}
            until = str(arguments.get("until") or "").strip()
            if not until:
                return {"ok": False, "error": "until_required"}
            try:
                until_date = date.fromisoformat(until)
            except ValueError:
                return {"ok": False, "error": "invalid_until"}
            if until_date < now.date():
                return {"ok": False, "error": "time_in_past"}
            start_date = now.date()
            if datetime.combine(start_date, clock) <= now:
                start_date += timedelta(days=1)
            if start_date > until_date:
                return {"ok": False, "error": "time_in_past"}
            recurrence = {
                "freq": repeat,
                "time": clock.strftime("%H:%M"),
                "until": until_date.isoformat(),
                "start": start_date.isoformat(),
            }
            if repeat == "weekly":
                days = arguments.get("days") or []
                if not isinstance(days, list):
                    return {"ok": False, "error": "invalid_days"}
                normalized = sorted(
                    {int(day) for day in days if isinstance(day, (int, float)) and 1 <= int(day) <= 7}
                )
                if not normalized:
                    return {"ok": False, "error": "days_required"}
                recurrence["days"] = normalized
            if repeat in ("monthly", "yearly"):
                month: int | None = None
                if repeat == "yearly":
                    if arguments.get("month") is None:
                        return {"ok": False, "error": "month_required"}
                    try:
                        month = int(arguments.get("month"))
                    except (TypeError, ValueError):
                        return {"ok": False, "error": "invalid_month"}
                if arguments.get("day") is None:
                    return {"ok": False, "error": "day_required"}
                try:
                    day = int(arguments.get("day"))
                except (TypeError, ValueError):
                    return {"ok": False, "error": "invalid_day"}
                if not 1 <= day <= 31:
                    return {"ok": False, "error": "invalid_day"}
                if month is not None and not 1 <= month <= 12:
                    return {"ok": False, "error": "invalid_month"}
                if month is not None:
                    recurrence["month"] = month
                recurrence["day"] = day
        duplicate = self._find_duplicate_definition(action, text, recurrence)
        if duplicate is not None:
            return {
                "ok": False,
                "error": "duplicate_event",
                "definition_id": duplicate,
                "note": "已有相同时间与内容的日程。",
            }
        definition_id = f"model.{time.time_ns()}"
        payload = {"text": text, "kind": "whisper"}
        definition = {
            "id": definition_id,
            "title": title,
            "action": action,
            "recurrence": recurrence,
            "payload": payload,
            "content_mode": "static",
            "grace_sec": 300,
            "priority": 40,
            "protected": False,
            "source": "model",
            "enabled": True,
        }
        self.db.upsert_definition(definition)
        self.ensure_occurrences(now)
        self.db.log_event(
            "edit",
            definition_id=definition_id,
            actor="model",
            detail=f"created schedule event: {title}",
        )
        next_occurrence = self.db.pending_occurrences(definition_id=definition_id)
        return {
            "ok": True,
            "definition_id": definition_id,
            "next_occurrence": (
                next_occurrence[0]["scheduled_local"] if next_occurrence else None
            ),
            "note": "已创建并写入日程。",
        }

    def _tool_update_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        scope = str(arguments.get("scope") or "")
        if scope not in ("series", "occurrence"):
            return {"ok": False, "error": "invalid_scope"}
        if scope == "occurrence":
            try:
                occurrence_id = int(arguments.get("occurrence_id"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "occurrence_required"}
            occurrence = self.db.get_occurrence(occurrence_id)
            if occurrence is None:
                return {"ok": False, "error": "not_found"}
            if occurrence["status"] not in ("planned", "ready"):
                return {"ok": False, "error": "already_executed"}
            if occurrence.get("source") == "system" and occurrence.get("definition_id", "").startswith("system."):
                return {"ok": False, "error": "protected_event"}
            if occurrence["scheduled_at"] <= self._now().timestamp():
                return {"ok": False, "error": "time_in_past"}
            new_at = self._parse_iso_local(arguments.get("at"))
            if new_at is None:
                return {"ok": False, "error": "time_required"}
            if new_at <= self._now():
                return {"ok": False, "error": "time_in_past"}
            self.db.mark_occurrence(
                occurrence_id,
                "cancelled",
                actor="model",
                event_type="cancel",
                detail="single occurrence rescheduled",
            )
            new_key = f"{occurrence['definition_id']}:{_iso_minute(new_at)}:{time.time_ns()}"
            self.db.insert_occurrence(
                definition_id=occurrence["definition_id"],
                occurrence_key=new_key,
                scheduled_at=new_at.timestamp(),
                scheduled_local=new_at.isoformat(),
                status="ready",
                prepared_text=occurrence.get("prepared_text"),
                prepared_meme=occurrence.get("prepared_meme"),
                prepared_payload=occurrence.get("prepared_payload"),
            )
            return {"ok": True, "definition_id": occurrence["definition_id"]}
        definition_id = str(arguments.get("definition_id") or "").strip()
        definition = self.db.get_definition(definition_id)
        if definition is None:
            return {"ok": False, "error": "not_found"}
        if definition.get("protected"):
            return {"ok": False, "error": "protected_event"}
        if definition.get("source") == "system":
            return {"ok": False, "error": "protected_event"}
        fields: dict[str, Any] = {}
        if arguments.get("title"):
            fields["title"] = str(arguments["title"]).strip()[:80]
        payload = dict(definition.get("payload") or {})
        if arguments.get("text"):
            text = str(arguments["text"]).strip()
            if len(text) > 300:
                return {"ok": False, "error": "invalid_text"}
            payload["text"] = text
            fields["payload"] = payload
        now = self._now()
        recurrence = dict(definition.get("recurrence") or {})
        repeat = arguments.get("repeat")
        if (
            not repeat
            and recurrence.get("freq") in ("daily", "weekly", "monthly", "yearly")
            and any(key in arguments for key in ("time", "days", "day", "month", "until"))
        ):
            repeat = recurrence.get("freq")
        if repeat and repeat != "none":
            if repeat not in ("daily", "weekly", "monthly", "yearly"):
                return {"ok": False, "error": "repeat_not_allowed"}
            try:
                clock = parse_hhmm(
                    str(arguments.get("time") or recurrence.get("time") or "")
                )
            except ValueError:
                return {"ok": False, "error": "time_required"}
            until = str(arguments.get("until") or recurrence.get("until") or "").strip()
            if not until:
                return {"ok": False, "error": "until_required"}
            try:
                until_date = date.fromisoformat(until)
            except ValueError:
                return {"ok": False, "error": "invalid_until"}
            if until_date < now.date():
                return {"ok": False, "error": "time_in_past"}
            start_date = now.date()
            if datetime.combine(start_date, clock) <= now:
                start_date += timedelta(days=1)
            if start_date > until_date:
                return {"ok": False, "error": "time_in_past"}
            previous_recurrence = dict(recurrence)
            new_recurrence: dict[str, Any] = {
                "freq": repeat,
                "time": clock.strftime("%H:%M"),
                "until": until_date.isoformat(),
                "start": start_date.isoformat(),
            }
            if repeat == "weekly":
                days = (
                    arguments.get("days")
                    or previous_recurrence.get("days")
                    or []
                )
                normalized = sorted(
                    {
                        int(day)
                        for day in days
                        if isinstance(day, (int, float)) and 1 <= int(day) <= 7
                    }
                )
                if not normalized:
                    return {"ok": False, "error": "days_required"}
                new_recurrence["days"] = normalized
            if repeat in ("monthly", "yearly"):
                day_value = (
                    arguments.get("day")
                    if arguments.get("day") is not None
                    else previous_recurrence.get("day")
                )
                if day_value is None:
                    return {"ok": False, "error": "day_required"}
                try:
                    day_value = int(day_value)
                except (TypeError, ValueError):
                    return {"ok": False, "error": "invalid_day"}
                if not 1 <= day_value <= 31:
                    return {"ok": False, "error": "invalid_day"}
                new_recurrence["day"] = day_value
                if repeat == "yearly":
                    month_value = (
                        arguments.get("month")
                        if arguments.get("month") is not None
                        else previous_recurrence.get("month")
                    )
                    if month_value is None:
                        return {"ok": False, "error": "invalid_month"}
                    try:
                        month_value = int(month_value)
                    except (TypeError, ValueError):
                        return {"ok": False, "error": "invalid_month"}
                    if not 1 <= month_value <= 12:
                        return {"ok": False, "error": "invalid_month"}
                    new_recurrence["month"] = month_value
            if new_recurrence != recurrence:
                recurrence = new_recurrence
                fields["recurrence"] = recurrence
        elif repeat == "none" or (arguments.get("at") and str(recurrence.get("freq")) == "once"):
            at = self._parse_iso_local(arguments.get("at"))
            if at is None and str(recurrence.get("freq")) == "once":
                at = _as_datetime(recurrence.get("at"))
            if at is None:
                return {"ok": False, "error": "time_required"}
            if at <= now:
                return {"ok": False, "error": "time_in_past"}
            new_recurrence = {"freq": "once", "at": at.isoformat(timespec="minutes")}
            if new_recurrence != recurrence:
                fields["recurrence"] = new_recurrence
        if fields:
            recurrence_changed = "recurrence" in fields
            self.db.update_definition(definition_id, fields)
            pending = self.db.pending_occurrences(definition_id=definition_id)
            if recurrence_changed:
                for occurrence in pending:
                    self.db.mark_occurrence(
                        occurrence["id"],
                        "cancelled",
                        actor="model",
                        event_type="cancel",
                        detail="series updated; occurrence will be re-expanded",
                    )
                self.ensure_occurrences(now)
            elif "payload" in fields:
                new_text = str((fields.get("payload") or {}).get("text") or "")
                for occurrence in pending:
                    self.db.update_occurrence(
                        occurrence["id"], prepared_text=new_text
                    )
            self.db.log_event(
                "edit",
                definition_id=definition_id,
                actor="model",
                detail="updated schedule definition",
            )
        return {"ok": True, "definition_id": definition_id}

    def _tool_cancel_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        scope = str(arguments.get("scope") or "")
        if scope == "occurrence":
            try:
                occurrence_id = int(arguments.get("occurrence_id"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "occurrence_required"}
            occurrence = self.db.get_occurrence(occurrence_id)
            if occurrence is None:
                return {"ok": False, "error": "not_found"}
            if occurrence["definition_id"].startswith("system."):
                return {"ok": False, "error": "protected_event"}
            if occurrence["status"] not in ("planned", "ready"):
                return {"ok": False, "error": "already_executed"}
            self.db.mark_occurrence(
                occurrence_id,
                "cancelled",
                actor="model",
                event_type="cancel",
                detail="cancelled by model",
            )
            return {"ok": True}
        definition_id = str(arguments.get("definition_id") or "").strip()
        definition = self.db.get_definition(definition_id)
        if definition is None:
            return {"ok": False, "error": "not_found"}
        if definition.get("protected") or definition.get("source") == "system":
            return {"ok": False, "error": "protected_event"}
        self.db.update_definition(definition_id, {"enabled": False})
        for occurrence in self.db.pending_occurrences(definition_id=definition_id):
            self.db.mark_occurrence(
                occurrence["id"],
                "cancelled",
                actor="model",
                event_type="cancel",
                detail="series cancelled by model",
            )
        self.db.log_event(
            "cancel",
            definition_id=definition_id,
            actor="model",
            detail="series cancelled by model",
        )
        return {"ok": True}
