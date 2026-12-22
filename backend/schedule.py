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
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import animations, prompts
from .actions import (
    GREETING_EVENT_TYPES,
    RANDOM_ACTIONS,
    ActionExecutor,
    is_slow_action,
)
from .config import (
    Config,
    HeadWindowAppConfig,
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


ORIGINS = {"schedule", "ambient", "debug", "model", "user"}
BUILTIN_WINDOW_APPS: tuple[dict[str, Any], ...] = (
    {
        "id": "schedule-notebook",
        "title": "翻看日程本",
        "kind": "dom",
        "source": None,
        "width": 340,
        "height": 240,
        "weight": 0.0,
        "enabled": True,
        "autoplay": False,
        "muted": False,
        "allow": None,
    },
    {
        "id": "wallpaper-lottery",
        "title": "换背景",
        "kind": "dom",
        "source": None,
        "width": 300,
        "height": 180,
        "weight": 0.0,
        "enabled": True,
        "autoplay": False,
        "muted": False,
        "allow": None,
    },
)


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
        has_ready_client: Callable[[], bool] | None = None,
        has_visible_client: Callable[[], bool] | None = None,
        on_window: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.memes = memes
        self.sentences = sentences
        self.llm = llm
        self.has_active_client = has_active_client
        self.has_ready_client = has_ready_client or has_active_client
        self.has_visible_client = has_visible_client or self.has_ready_client
        self.on_message = on_message
        self.on_animation = on_animation
        self.on_window = on_window
        self.wallpaper = wallpaper
        self._now = now_func or datetime.now

        self.night_active = False
        self.muted = False
        self.sleeping = False
        self.latest_animation: dict[str, Any] | None = None
        self.latest_window: dict[str, Any] | None = None
        self.actions = ActionExecutor(self)

        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._last_ensure = 0.0
        self._in_flight: set[int] = set()
        self._slow_tasks: set[asyncio.Task[None]] = set()
        self._llm_sem = asyncio.Semaphore(1)
        self._debug_requests: deque[float] = deque()
        self._ambient_started_at = self._now().timestamp()
        self._ambient_anchor = self._ambient_started_at
        self._ambient_last_terminal_id: int | None = None
        self._next_ambient_at: float | None = None
        self._window_gap_until = 0.0
        self.next_whisper_at = (
            self._now().timestamp() + self.config.pet.whisper_interval_sec
        )

    # ------------------------------------------------------------------
    # lifecycle / public state
    # ------------------------------------------------------------------
    async def start(self) -> None:
        self._seed_definitions()
        now = self._now()
        self.ensure_occurrences(now)
        self.reconcile_state(now)
        terminal = self.db.latest_terminal_occurrence(origin="ambient")
        if terminal is not None:
            self._ambient_last_terminal_id = int(terminal["id"])
            self._ambient_anchor = float(terminal.get("updated_at") or 0.0)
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
        self,
        start_date: date,
        end_date: date,
        *,
        include_ambient: bool = False,
    ) -> dict[str, Any]:
        """Return read-only schedule events grouped by local date.

        The same data feeds both the human schedule viewer and the pet's
        idle notebook.  Ambient random events are hidden by default so the
        ledger never turns into a random-action flood; pass
        ``include_ambient=True`` to inspect them.
        """

        start_ts = datetime.combine(start_date, datetime.min.time()).timestamp()
        end_ts = datetime.combine(
            end_date + timedelta(days=1), datetime.min.time()
        ).timestamp()
        occurrences = self.db.occurrences_between(
            start_ts,
            end_ts,
            limit=5000,
            exclude_origin=None if include_ambient else "ambient",
        )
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
                    "origin": item.get("origin") or "schedule",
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
            "include_ambient": bool(include_ambient),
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
    # unified event entry
    # ------------------------------------------------------------------
    def request_event(
        self,
        *,
        definition_id: str,
        origin: str = "schedule",
        scheduled_at: datetime | None = None,
        occurrence_key: str | None = None,
        prepared_text: str | None = None,
        prepared_meme: str | None = None,
        prepared_payload: dict[str, Any] | None = None,
        status: str = "ready",
        actor: str = "system",
        detail: str | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Create one occurrence through the single write path.

        Callers pass a definition id, never an action implementation.  The
        origin is written by the server (debug/ambient/planner), and ambient
        inserts are protected by the database partial unique index.
        """

        if origin not in ORIGINS:
            raise ValueError(f"invalid event origin: {origin}")
        definition = self.db.get_definition(str(definition_id))
        if definition is None:
            return None, False
        now = self._now()
        target = scheduled_at or now
        key = occurrence_key or (
            f"{definition_id}:{origin}:{now.strftime('%Y%m%dT%H%M%S')}:{time.time_ns()}"
        )
        occurrence, created = self.db.insert_occurrence(
            definition_id=str(definition_id),
            occurrence_key=key,
            origin=origin,
            scheduled_at=target.timestamp(),
            scheduled_local=target.isoformat(),
            status=status,
            prepared_text=prepared_text,
            prepared_meme=prepared_meme,
            prepared_payload=prepared_payload,
        )
        if occurrence is not None and created:
            self.db.log_event(
                "edit",
                occurrence_id=occurrence["id"],
                definition_id=str(definition_id),
                actor=actor,
                detail=detail
                or f"event requested ({origin}) for {target.isoformat()}",
            )
        return occurrence, created

    def _configured_media_paths(self) -> set[Path]:
        paths: set[Path] = set()
        for app in self.config.headwindow.apps:
            source = str(app.source or "").strip()
            if not source or source.startswith(("http://", "https://", "//", "data:", "blob:")):
                continue
            path = Path(source)
            if not path.is_absolute():
                if self.config.root is None:
                    continue
                path = self.config.root / source
            try:
                paths.add(path.resolve())
            except OSError:
                continue
        return paths

    @staticmethod
    def _local_media_type(path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac"):
            return "audio"
        if suffix in (".mp4", ".webm", ".ogv", ".mov", ".m4v"):
            return "video"
        return ""

    def _effective_window_apps(self) -> list[HeadWindowAppConfig]:
        """Configured Apps plus media files auto-discovered in content/media."""

        apps = list(self.config.headwindow.apps)
        if not self.config.headwindow.auto_media:
            return apps
        if self.config.root is None:
            return apps
        media_dir = (self.config.root / "content" / "media").resolve()
        if not media_dir.is_dir():
            return apps
        explicit_paths = self._configured_media_paths()
        seen_ids = {app.id for app in apps}
        discovered: list[HeadWindowAppConfig] = []
        for path in sorted(
            media_dir.rglob("*"),
            key=lambda item: item.as_posix().lower(),
        ):
            if not path.is_file() or path.name.startswith("."):
                continue
            media_type = self._local_media_type(path)
            if not media_type:
                continue
            try:
                if path.stat().st_size <= 0:
                    continue
                resolved = path.resolve()
                relative = path.relative_to(self.config.root).as_posix()
                media_relative = path.relative_to(media_dir).as_posix()
            except (OSError, ValueError):
                continue
            if resolved in explicit_paths:
                continue
            app_id = f"local-media:{media_relative}"
            if app_id in seen_ids:
                continue
            try:
                app = HeadWindowAppConfig(
                    id=app_id,
                    title=(
                        ("本地音乐 · " if media_type == "audio" else "本地视频 · ")
                        + path.stem
                    ),
                    kind="music" if media_type == "audio" else "video",
                    source=relative,
                    width=300 if media_type == "audio" else 400,
                    height=120 if media_type == "audio" else 250,
                    weight=1.0,
                    enabled=True,
                    visualizer=media_type == "audio",
                )
            except Exception as exc:  # invalid filename / model edge case
                log.warning("跳过自动发现的媒体文件 %s: %s", path, exc)
                continue
            seen_ids.add(app_id)
            discovered.append(app)
        return apps + discovered

    def window_apps(self) -> list[dict[str, Any]]:
        """All head-window apps, including the built-in DOM apps."""

        apps = [dict(app) for app in BUILTIN_WINDOW_APPS]
        seen = {str(app["id"]) for app in apps}
        for app in self._effective_window_apps():
            if app.id in seen:
                continue
            seen.add(app.id)
            apps.append(app.public(self.config.root))
        return apps

    def _pick_configured_window_app(self, media_type: str | None = None) -> Any:
        """Pick one enabled custom head-window App by configured weight."""

        wanted = str(media_type or "").strip().lower() or None
        candidates = []
        for app in self._effective_window_apps():
            if not app.enabled or app.kind == "dom" or float(app.weight or 0.0) <= 0:
                continue
            if wanted and self._window_app_media_type(app) != wanted:
                continue
            candidates.append(app)
        if not candidates:
            return None
        total = sum(float(app.weight) for app in candidates)
        roll = random.random() * total
        cursor = 0.0
        for app in candidates:
            cursor += float(app.weight)
            if roll < cursor:
                return app
        return candidates[-1]

    @staticmethod
    def _window_app_media_type(app: Any) -> str:
        if getattr(app, "kind", None) != "media":
            return ""
        media = str(getattr(app, "media_type", None) or "").strip().lower()
        if media in ("audio", "video"):
            return media
        source = str(getattr(app, "source", None) or "").split("?")[0].split("#")[0].lower()
        if source.endswith((".mp4", ".webm", ".ogv", ".mov", ".m4v")):
            return "video"
        return "audio"

    def resolve_window_app(self, app_id: str) -> dict[str, Any] | None:
        if not self.config.headwindow.enabled:
            return None
        target = str(app_id or "").strip()
        if not target:
            return None
        for app in self.window_apps():
            if str(app.get("id")) == target:
                if not app.get("enabled", True):
                    return None
                return app
        return None

    def headwindow_payload(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.config.headwindow.enabled),
            "ttl_sec": int(self.config.headwindow.ttl_sec),
            "apps": self.window_apps() if self.config.headwindow.enabled else [],
        }

    def publish_window(
        self,
        *,
        app_id: str,
        title: str,
        payload: dict[str, Any] | None,
        ttl_sec: int | None = None,
        animation: str | None = None,
    ) -> dict[str, Any]:
        now = self._now()
        window = {
            "id": f"window-{time.time_ns()}",
            "app_id": str(app_id),
            "title": str(title or app_id),
            "payload": dict(payload or {}),
            "animation": animation,
            "created_at": now.timestamp(),
            "ttl_sec": int(ttl_sec or self.config.headwindow.ttl_sec),
        }
        self.latest_window = window
        if self.on_window is not None:
            try:
                self.on_window(window)
            except Exception:
                log.exception("on_window callback failed")
        return window

    def request_debug_event(
        self,
        *,
        kind: str,
        app_id: str | None = None,
        delay_sec: float = 5.0,
        refresh_static: bool = False,
    ) -> dict[str, Any]:
        debug = self.config.debug
        if not debug.enabled:
            return {"ok": False, "error": "debug_disabled"}
        kind = str(kind or "").strip()
        delay = max(0.0, min(30.0, float(delay_sec or 0.0)))
        now = self._now()
        now_ts = now.timestamp()
        # A tiny in-memory limiter is enough for a self-hosted pet; it only
        # protects accidental click storms, not a multi-user deployment.
        while self._debug_requests and now_ts - self._debug_requests[0] > 60.0:
            self._debug_requests.popleft()
        if (
            debug.max_requests_per_minute > 0
            and len(self._debug_requests) >= debug.max_requests_per_minute
        ):
            return {"ok": False, "error": "rate_limited"}
        if (
            debug.max_pending > 0
            and self.db.count_pending_occurrences(origin="debug")
            >= debug.max_pending
        ):
            return {"ok": False, "error": "too_many_pending"}
        if kind in ("browse", "window", "music", "video") and not self.config.headwindow.enabled:
            return {"ok": False, "error": "headwindow_disabled"}
        definition_id: str
        payload: dict[str, Any]
        if kind == "browse":
            definition_id = "system.window_open"
            payload = {"app_id": "schedule-notebook"}
        elif kind == "wallpaper":
            definition_id = "system.wallpaper_draw"
            payload = {"refresh_static": bool(refresh_static)}
        elif kind == "random_action":
            definition_id = "system.ambient_action"
            payload = {}
        elif kind == "window":
            if app_id:
                app = self.resolve_window_app(str(app_id))
                if app is None:
                    return {"ok": False, "error": "unknown_app"}
                selected_app_id = str(app_id)
            else:
                picked = self._pick_configured_window_app()
                if picked is None:
                    return {"ok": False, "error": "no_window_app"}
                selected_app_id = picked.id
            definition_id = "system.window_open"
            payload = {"app_id": selected_app_id}
        elif kind in ("music", "video"):
            picked = self._pick_configured_window_app(
                media_type="audio" if kind == "music" else "video"
            )
            if picked is None:
                return {"ok": False, "error": f"no_{kind}_app"}
            definition_id = "system.window_open"
            payload = {"app_id": picked.id}
        elif kind == "refresh_static":
            definition_id = "system.wallpaper_refresh_static"
            payload = {}
        else:
            return {"ok": False, "error": "unknown_kind"}
        definition = self.db.get_definition(definition_id)
        if definition is None or not definition.get("enabled"):
            return {"ok": False, "error": "definition_disabled"}
        scheduled = now + timedelta(seconds=delay)
        occurrence, created = self.request_event(
            definition_id=definition_id,
            origin="debug",
            scheduled_at=scheduled,
            occurrence_key=f"debug:{kind}:{time.time_ns()}",
            prepared_payload=payload,
            actor="user",
            detail=f"debug {kind} requested",
        )
        if occurrence is None or not created:
            return {"ok": False, "error": "not_created"}
        self._debug_requests.append(now_ts)
        return {
            "ok": True,
            "occurrence": {
                "id": occurrence["id"],
                "definition_id": occurrence["definition_id"],
                "action": occurrence.get("action"),
                "origin": occurrence.get("origin"),
                "scheduled_at": occurrence.get("scheduled_local"),
                "status": occurrence.get("status"),
            },
        }

    # ------------------------------------------------------------------
    # ambient chain (one pending occurrence, generated by the same loop)
    # ------------------------------------------------------------------
    @property
    def legacy_whisper_enabled(self) -> bool:
        schedule = self.config.schedule
        return bool(
            self.config.pet.whisper_enabled
            and not (
                schedule.random_events_enabled
                and schedule.random_whisper_count > 0
            )
        )

    def _ambient_choice(self, now: datetime) -> tuple[str, str, dict[str, Any]] | None:
        pet = self.config.pet
        now_ts = now.timestamp()
        if (
            self.legacy_whisper_enabled
            and self.llm.available
            and now_ts >= self.next_whisper_at
        ):
            return "system.ambient_whisper", "whisper", {}
        if not pet.random_action_enabled:
            return None
        weights: list[tuple[str, float]] = []
        browse = float(pet.schedule_browse_chance or 0.0)
        if browse > 0:
            weights.append(("browse", browse))
        wallpaper = (
            float(pet.wallpaper_change_chance or 0.0)
            if self.config.wallpaper.enabled
            else 0.0
        )
        if wallpaper > 0:
            weights.append(("wallpaper", wallpaper))
        headwindow = (
            float(pet.headwindow_chance or 0.0)
            if self.config.headwindow.enabled
            and any(
                app.enabled and app.kind != "dom" and float(app.weight or 0.0) > 0
                for app in self._effective_window_apps()
            )
            else 0.0
        )
        if headwindow > 0:
            weights.append(("headwindow", headwindow))
        total = sum(weight for _, weight in weights)
        random_weight = max(0.0, 1.0 - total)
        if random_weight > 0:
            weights.append(("random_action", random_weight))
        if not weights:
            return None
        roll = random.random() * sum(weight for _, weight in weights)
        choice = weights[-1][0]
        cursor = 0.0
        for name, weight in weights:
            cursor += weight
            if roll < cursor:
                choice = name
                break
        if choice == "browse":
            return "system.window_open", "window.open", {"app_id": "schedule-notebook"}
        if choice == "wallpaper":
            return "system.wallpaper_draw", "wallpaper.draw", {}
        if choice == "headwindow":
            picked = self._pick_configured_window_app()
            if picked is None:
                return "system.ambient_action", "random.action", {}
            return (
                "system.window_open",
                "window.open",
                {"app_id": picked.id},
            )
        return "system.ambient_action", "random.action", {}

    def _find_ambient_slot(self, candidate: float, guard: float) -> float:
        pending = self.db.pending_occurrences()
        slots = sorted(float(item["scheduled_at"]) for item in pending)
        guard = max(0.0, float(guard))
        for _ in range(len(slots) + 1):
            collision = next(
                (slot for slot in slots if abs(slot - candidate) < guard),
                None,
            )
            if collision is None:
                return candidate
            candidate = max(candidate, collision + guard)
        return candidate

    def _maybe_schedule_ambient(self, now: datetime) -> None:
        # The partial unique index also guarantees this, but avoid noisy inserts.
        if self.db.pending_occurrences(origin="ambient"):
            return
        terminal = self.db.latest_terminal_occurrence(origin="ambient")
        if terminal is not None and int(terminal["id"]) != self._ambient_last_terminal_id:
            self._ambient_last_terminal_id = int(terminal["id"])
            self._ambient_anchor = now.timestamp()
            self._next_ambient_at = None
        if self.night_active or self.muted:
            return
        if not self.has_ready_client():
            return
        now_ts = now.timestamp()
        if self._next_ambient_at is None:
            interval = random.randint(
                int(self.config.pet.random_action_min_sec),
                int(self.config.pet.random_action_max_sec),
            )
            self._next_ambient_at = self._ambient_anchor + interval
        if now_ts < self._next_ambient_at:
            return
        choice = self._ambient_choice(now)
        if choice is None:
            return
        definition_id, action, payload = choice
        if action in ("window.open", "wallpaper.draw"):
            if now_ts < self._window_gap_until:
                # Do not let a recent window block the whole ambient chain:
                # fall back to a non-window action while the gap is active.
                if self.config.pet.random_action_enabled:
                    definition_id, action, payload = (
                        "system.ambient_action",
                        "random.action",
                        {},
                    )
                else:
                    return
        candidate = max(now_ts + 1.0, self._next_ambient_at or now_ts + 1.0)
        candidate = self._find_ambient_slot(
            candidate, float(self.config.ambient.ambient_guard_sec)
        )
        scheduled = datetime.fromtimestamp(candidate)
        occurrence, created = self.request_event(
            definition_id=definition_id,
            origin="ambient",
            scheduled_at=scheduled,
            occurrence_key=f"ambient:{time.time_ns()}",
            prepared_payload=payload,
            actor="system",
            detail=f"ambient chain: {action}",
        )
        if occurrence is None or not created:
            return
        if self.legacy_whisper_enabled and definition_id == "system.ambient_whisper":
            self.next_whisper_at = candidate + self.config.pet.whisper_interval_sec
        if action in ("window.open", "wallpaper.draw"):
            self._window_gap_until = candidate + self.config.ambient.window_min_gap_sec
        self._next_ambient_at = None

    def _tick_ambient(self, now: datetime) -> None:
        try:
            self._maybe_schedule_ambient(now)
        except Exception:
            log.exception("ambient chain tick failed")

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
            {
                "id": "system.wallpaper_refresh_static",
                "title": "刷新静态壁纸",
                "action": "wallpaper.refresh_static",
                "recurrence": {"freq": "on_demand"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 300,
                "priority": 70,
                "protected": True,
                "source": "system",
                "enabled": bool(self.config.wallpaper.enabled),
            },
            {
                "id": "system.wallpaper_draw",
                "title": "抽一张背景",
                "action": "wallpaper.draw",
                "recurrence": {"freq": "on_demand"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 120,
                "priority": 45,
                "protected": True,
                "source": "system",
                "enabled": bool(self.config.wallpaper.enabled),
            },
            {
                "id": "system.window_open",
                "title": "打开头顶窗口",
                "action": "window.open",
                "recurrence": {"freq": "on_demand"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 120,
                "priority": 40,
                "protected": True,
                "source": "system",
                "enabled": bool(self.config.headwindow.enabled),
            },
            {
                "id": "system.ambient_action",
                "title": "随机小动作（环境）",
                "action": "random.action",
                "recurrence": {"freq": "on_demand"},
                "payload": {},
                "content_mode": "static",
                "grace_sec": 120,
                "priority": 60,
                "protected": True,
                "source": "system",
                "enabled": True,
            },
            {
                "id": "system.ambient_whisper",
                "title": "随机碎碎念（环境）",
                "action": "whisper",
                "recurrence": {"freq": "on_demand"},
                "payload": {
                    "prompt": prompts.WHISPER_INSTRUCTION,
                    "fallback": "……",
                },
                "content_mode": "llm_at_run",
                "grace_sec": 300,
                "priority": 60,
                "protected": True,
                "source": "system",
                "enabled": bool(self.config.pet.whisper_enabled),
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
                origin="model" if definition.get("source") == "model" else "schedule",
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
                            origin="model"
                            if definition.get("source") == "model"
                            else "schedule",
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
        self._tick_ambient(now)
        due = self.db.due_occurrences(now_ts, self.config.schedule.batch_cap)
        for occurrence in due:
            if occurrence["id"] in self._in_flight:
                continue
            await self._process(occurrence, now)

    async def _process(self, occurrence: dict[str, Any], now: datetime) -> None:
        now_ts = now.timestamp()
        action = occurrence.get("action") or ""
        origin = str(occurrence.get("origin") or "schedule")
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
            # Infrastructure work catches up even after a restart and ignores
            # conversation-facing gates.
            self._start_slow_event(occurrence)
            return

        if action == "wallpaper.refresh_static":
            if self.wallpaper is None or not self.config.wallpaper.enabled:
                self.db.mark_occurrence(
                    occurrence["id"],
                    "skipped",
                    skip_reason="disabled",
                    detail="wallpaper service disabled",
                )
                return
            self._start_slow_event(occurrence)
            return

        def skip(reason: str, detail: str) -> None:
            self.db.mark_occurrence(
                occurrence["id"],
                "skipped",
                skip_reason=reason,
                detail=detail,
            )

        if action in RANDOM_ACTIONS or action == "whisper" and origin == "ambient":
            if self.night_active:
                skip("night", "ambient event paused during night")
                return
            if self.muted:
                skip("muted", "ambient event paused during global mute")
                return
            if origin == "ambient":
                if not self.has_ready_client():
                    skip(
                        "no_ready_client",
                        "no visible ready page for ambient event",
                    )
                    return
            elif not self.has_active_client():
                skip("no_client", "no active page for random event")
                return
        elif action in ("window.open", "wallpaper.draw"):
            if self.night_active:
                skip("night", "window event paused during night")
                return
            if self.muted:
                skip("muted", "window event paused during global mute")
                return
            if origin == "ambient":
                if not self.has_ready_client():
                    skip(
                        "no_ready_client",
                        "no visible ready page for ambient window",
                    )
                    return
            elif not self.has_active_client():
                skip("no_client", "no active page for window event")
                return
        elif action in GREETING_EVENT_TYPES:
            if not self.has_active_client():
                skip("no_client", "greeting skipped without an active page")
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
                    skip("late", "reminder resend window expired")
                    return
                if not self.has_active_client() or self.muted:
                    return
        elif action in ("message.fixed", "whisper", "weather.show"):
            if not self.has_active_client():
                skip("no_client", "no active page for message")
                return

        if action != "reminder" and now_ts > occurrence["scheduled_at"] + grace:
            skip("late", "occurrence exceeded grace window")
            return

        if action == "weather.show":
            skip("unsupported", "weather data source is not configured")
            return

        if is_slow_action(action, occurrence.get("content_mode")):
            self._start_slow_event(occurrence)
            return

        try:
            await self.actions.execute(
                action,
                occurrence,
                now,
                definition_payload=definition_payload,
                prepared_payload=prepared_payload,
            )
        except asyncio.CancelledError:
            raise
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

    # ----- slow llm_at_run / wallpaper refresh (independent tasks) ---------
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
        action = occurrence.get("action") or ""
        try:
            await self.actions.execute(
                action,
                occurrence,
                self._now(),
                definition_payload=_json_dict(occurrence.get("definition_payload")),
                prepared_payload=_json_dict(occurrence.get("prepared_payload")),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("slow event execution failed: %s", occurrence.get("occurrence_key"))
            self.db.mark_occurrence(
                occurrence["id"],
                "failed",
                error=str(exc)[:500],
                actor="system",
                event_type="failed",
                detail=f"execution failed: {exc}",
            )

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

        The reply is immediate: it goes through the unified action layer but
        does not create an ``event_occurrences`` row.  Delaying/cancelling the
        mute chain still writes ordinary schedule events.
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
        result = self.actions.execute_sync(
            "message.fixed",
            None,
            now,
            definition_payload={"kind": "disturb"},
            prepared_payload={
                "night_start": night_marker,
                "trigger": trigger,
                "event_date": event_date,
                "line_id": picked.get("line_id"),
                "safe": is_safe,
                "text": picked.get("text"),
                "meme": picked.get("meme"),
            },
        )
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
