"""The single action implementation layer.

Both the dispatcher (scheduled/debug/ambient occurrences) and immediate request
handlers call into :class:`ActionExecutor`.  Event handlers never read timing or
client state themselves; the caller has already decided whether the action may
run.  This keeps music/video/game/window content entirely data-driven: adding a
new resource is a config entry, not another execution branch.
"""

from __future__ import annotations

import inspect
import logging
import random
import time
from datetime import timedelta
from typing import Any, Callable

from . import animations, prompts

log = logging.getLogger("petweb.actions")

RANDOM_ACTIONS = ("random.action", "random.meme", "random.whisper", "weather.show")
GREETING_EVENT_TYPES = {
    "greeting.goodnight": "goodnight",
    "greeting.goodmorning": "goodmorning",
}
SLOW_ACTIONS = {"wallpaper.refresh", "wallpaper.refresh_static"}

ActionHandler = Callable[..., Any]
ACTION_HANDLERS: dict[str, ActionHandler] = {}


def register_action(name: str) -> Callable[[ActionHandler], ActionHandler]:
    def decorator(function: ActionHandler) -> ActionHandler:
        ACTION_HANDLERS[name] = function
        return function

    return decorator


def _json_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def is_slow_action(action: str, content_mode: str | None) -> bool:
    return action in SLOW_ACTIONS or (
        action == "whisper" and content_mode == "llm_at_run"
    )


class ActionExecutor:
    """Execute one action with a uniform call shape."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    def _lookup(self, action: str) -> ActionHandler | None:
        return ACTION_HANDLERS.get(action)

    async def execute(
        self,
        action: str,
        occurrence: dict[str, Any] | None,
        now: Any,
        *,
        definition_payload: dict[str, Any] | None = None,
        prepared_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        handler = self._lookup(action)
        if handler is None:
            engine = self.engine
            if occurrence is not None:
                engine.db.mark_occurrence(
                    occurrence["id"],
                    "failed",
                    error=f"unsupported action: {action}",
                    event_type="retry",
                    detail=f"unsupported action: {action}",
                )
            return {"ok": False, "duplicate": False, "message": None}
        result = handler(
            self,
            occurrence,
            now,
            _json_dict(prepared_payload)
            if prepared_payload is not None
            else _json_dict((occurrence or {}).get("prepared_payload")),
            _json_dict(definition_payload)
            if definition_payload is not None
            else _json_dict((occurrence or {}).get("definition_payload")),
        )
        if inspect.isawaitable(result):
            return await result
        return result

    def execute_sync(
        self,
        action: str,
        occurrence: dict[str, Any] | None,
        now: Any,
        *,
        definition_payload: dict[str, Any] | None = None,
        prepared_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        handler = self._lookup(action)
        if handler is None:
            raise RuntimeError(f"unsupported action: {action}")
        result = handler(
            self,
            occurrence,
            now,
            _json_dict(prepared_payload)
            if prepared_payload is not None
            else _json_dict((occurrence or {}).get("prepared_payload")),
            _json_dict(definition_payload)
            if definition_payload is not None
            else _json_dict((occurrence or {}).get("definition_payload")),
        )
        if inspect.isawaitable(result):
            close = getattr(result, "close", None)
            if callable(close):
                close()
            raise RuntimeError(f"action {action} is asynchronous")
        return result


# ---------------------------------------------------------------------------
# Shared message delivery
# ---------------------------------------------------------------------------
def _deliver_message(
    executor: ActionExecutor,
    occurrence: dict[str, Any] | None,
    message: dict[str, Any],
    *,
    send_record: dict[str, Any] | None,
    detail: str,
) -> dict[str, Any]:
    engine = executor.engine
    if occurrence is None:
        row = engine.db.record_immediate_message(
            message=message,
            send_record=send_record,
        )
        engine.on_message(row)
        return {"ok": True, "duplicate": False, "message": row, "occurrence": None}
    result = engine.db.complete_occurrence(
        occurrence["id"],
        message=message,
        send_record=send_record,
        detail=detail,
    )
    if result.get("message"):
        engine.on_message(result["message"])
    return result


# ---------------------------------------------------------------------------
# Night / mute switches
# ---------------------------------------------------------------------------
@register_action("night.enter")
def _night_enter(ex: ActionExecutor, occ, now, prepared, definition):
    ex.engine.night_active = True
    # A new night always starts awake; stale sleep/mute state is cleared
    # defensively so a missed previous exit cannot leak into this night.
    ex.engine.muted = False
    ex.engine.sleeping = False
    return ex.engine.db.complete_occurrence(occ["id"], detail="night.enter")


@register_action("night.exit")
def _night_exit(ex: ActionExecutor, occ, now, prepared, definition):
    ex.engine.night_active = False
    ex.engine.muted = False
    ex.engine.sleeping = False
    return ex.engine.db.complete_occurrence(occ["id"], detail="night.exit")


@register_action("mute.start")
def _mute_start(ex: ActionExecutor, occ, now, prepared, definition):
    sleep_only = bool(prepared.get("sleep_only"))
    if not sleep_only:
        ex.engine.muted = True
    ex.engine.sleeping = True
    return ex.engine.db.complete_occurrence(
        occ["id"],
        detail="mute.start (sleep only)" if sleep_only else "mute.start",
    )


@register_action("mute.end")
def _mute_end(ex: ActionExecutor, occ, now, prepared, definition):
    ex.engine.muted = False
    return ex.engine.db.complete_occurrence(occ["id"], detail="mute.end")


# ---------------------------------------------------------------------------
# Greetings and messages
# ---------------------------------------------------------------------------
@register_action("greeting.goodnight")
@register_action("greeting.goodmorning")
def _greeting(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    action = str((occ or {}).get("action") or "")
    event_type = GREETING_EVENT_TYPES.get(action)
    if event_type is None:
        return {"ok": False, "duplicate": False, "message": None}
    event_date = str((occ or {}).get("scheduled_local") or "")[:10]
    if not event_date:
        event_date = now.date().isoformat()
    if engine.db.send_record_exists(event_type, event_date):
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="duplicate",
            detail="greeting already recorded for this date",
        )
        return {"ok": False, "duplicate": True, "message": None}
    text = (occ or {}).get("prepared_text")
    if not text:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="no_content",
            detail="greeting had no prepared text",
        )
        return {"ok": False, "duplicate": False, "message": None}
    meme = (occ or {}).get("prepared_meme")
    message = {
        "role": "assistant",
        "content": text,
        "kind": "whisper",
        "action": None,
        "meme": meme,
        "created_at": now.timestamp(),
    }
    send_record = {
        "event_type": event_type,
        "event_date": event_date,
        "line_id": prepared.get("line_id"),
        "text_snapshot": text,
        "meme_snapshot": meme,
    }
    result = engine.db.complete_occurrence(
        occ["id"],
        message=message,
        send_record=send_record,
        detail=f"{event_type} prepared and sent",
    )
    if result.get("message"):
        engine.on_message(result["message"])
    return result


@register_action("message.fixed")
@register_action("reminder")
def _message(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    action = str((occ or {}).get("action") or "")
    text = (
        (occ or {}).get("prepared_text")
        or prepared.get("text")
        or definition.get("text")
    )
    if not text:
        if occ is not None:
            engine.db.mark_occurrence(
                occ["id"],
                "skipped",
                skip_reason="no_content",
                detail="fixed message has no text",
            )
        return {"ok": False, "duplicate": False, "message": None}
    kind = str(definition.get("kind") or "whisper")
    is_disturb = kind == "disturb"
    if is_disturb:
        message_kind = "chat"
        message_action = None if prepared.get("safe") else animations.TEMPER
    else:
        message_kind = "chat" if kind == "chat" else "whisper"
        message_action = definition.get("action")
    meme = (
        (occ or {}).get("prepared_meme")
        or prepared.get("meme")
        or definition.get("meme")
    )
    record = None
    if is_disturb:
        event_date = str(
            prepared.get("event_date") or now.date().isoformat()
        )
        record = {
            "event_type": "disturb",
            "event_date": event_date,
            "line_id": prepared.get("line_id"),
            "text_snapshot": text,
            "meme_snapshot": meme,
        }
    message = {
        "role": "assistant",
        "content": text,
        "kind": message_kind,
        "action": message_action,
        "meme": meme,
        "created_at": now.timestamp(),
    }
    detail = (
        f"disturb reply ({prepared.get('trigger') or 'unknown'})"
        if is_disturb
        else f"{action} sent"
    )
    return _deliver_message(
        ex,
        occ,
        message,
        send_record=record,
        detail=detail,
    )


# ---------------------------------------------------------------------------
# Random ambient actions
# ---------------------------------------------------------------------------
@register_action("random.action")
def _random_action(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    name = prepared.get("animation") or definition.get("animation")
    if not name:
        names = animations.chat_action_names()
        if names:
            name = random.choice(names)
    if not name:
        if occ is not None:
            engine.db.mark_occurrence(
                occ["id"],
                "skipped",
                skip_reason="no_content",
                detail="no animation available",
            )
        return {"ok": False, "duplicate": False, "message": None}
    if occ is not None:
        engine.latest_animation = {
            "id": int(occ["id"]),
            "name": str(name),
            "kind": "action",
            "created_at": now.timestamp(),
        }
        engine.on_animation(str(name), "action", str(occ["id"]))
        return engine.db.complete_occurrence(
            occ["id"], detail=f"random action: {name}"
        )
    return {"ok": True, "duplicate": False, "message": None}


@register_action("random.meme")
def _random_meme(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    meme = (occ or {}).get("prepared_meme") or prepared.get("meme")
    if not meme:
        if occ is not None:
            engine.db.mark_occurrence(
                occ["id"],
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
        "created_at": now.timestamp(),
    }
    return _deliver_message(
        ex,
        occ,
        message,
        send_record=None,
        detail=f"random meme: {meme}",
    )


@register_action("maintenance.cleanup")
def _maintenance(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    retention = timedelta(days=engine.config.schedule.retention_days)
    log_retention = timedelta(days=engine.config.schedule.log_retention_days)
    removed_occ = engine.db.cleanup_occurrences((now - retention).timestamp())
    removed_logs = engine.db.cleanup_logs((now - log_retention).timestamp())
    return engine.db.complete_occurrence(
        occ["id"],
        detail=f"cleaned occurrences={removed_occ}, logs={removed_logs}",
    )


@register_action("weather.show")
def _weather_show(ex: ActionExecutor, occ, now, prepared, definition):
    ex.engine.db.mark_occurrence(
        occ["id"],
        "skipped",
        skip_reason="unsupported",
        detail="weather data source is not configured",
    )
    return {"ok": False, "duplicate": False, "message": None}


# ---------------------------------------------------------------------------
# Head-top windows (content is entirely config-driven)
# ---------------------------------------------------------------------------
@register_action("window.open")
def _window_open(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    app_id = str(prepared.get("app_id") or definition.get("app_id") or "").strip()
    app = engine.resolve_window_app(app_id)
    if app is None:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="unknown_app",
            detail=f"window app unavailable: {app_id or '?'}",
        )
        return {"ok": False, "duplicate": False, "message": None}
    title = str(prepared.get("title") or app.get("title") or app_id)
    payload = {
        key: value
        for key, value in prepared.items()
        if key not in ("app_id", "title")
    }
    payload.setdefault("app_id", app_id)
    animation = animations.pick_activity_animation(app.get("activity"))
    window = engine.publish_window(
        app_id=app_id,
        title=title,
        payload=payload,
        ttl_sec=None,
        animation=animation,
    )
    engine.db.complete_occurrence(
        occ["id"],
        prepared_payload={
            "app_id": app_id,
            "window_id": window["id"],
            "animation": animation,
        },
        detail=f"window.open {app_id}" + (f" / {animation}" if animation else ""),
    )
    return {"ok": True, "duplicate": False, "message": None, "window": window}


@register_action("wallpaper.draw")
async def _wallpaper_draw(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    if engine.wallpaper is None or not engine.config.wallpaper.enabled:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="disabled",
            detail="wallpaper service disabled",
        )
        return {"ok": False, "duplicate": False, "message": None}
    refresh_report: dict[str, Any] | None = None
    if prepared.get("refresh_static"):
        try:
            report = await engine.wallpaper.refresh_static()
            refresh_report = report.as_dict()
        except Exception as exc:  # drawing still proceeds on the old pool
            log.warning("static wallpaper refresh before draw failed: %s", exc)
            refresh_report = {"ok": False, "detail": str(exc)[:300]}
    result = await engine.wallpaper.draw(draw_key=str(occ.get("occurrence_key") or ""))
    selected = result.get("selected")
    if not selected:
        engine.db.mark_occurrence(
            occ["id"],
            "failed",
            error="wallpaper draw produced no selection",
            detail="wallpaper draw produced no selection",
        )
        return {"ok": False, "duplicate": False, "message": None}
    scheduled_refresh = False
    if not prepared.get("refresh_static") and engine.wallpaper.needs_refresh():
        try:
            if engine.request_wallpaper_refresh(reason="needs_refresh") is not None:
                scheduled_refresh = True
        except Exception:
            log.exception("failed to schedule follow-up wallpaper refresh")
    payload = {
        "selected": selected,
        "items": result.get("items") or [],
        "current": result.get("current")
        or next(
            (
                item
                for item in result.get("items") or []
                if item.get("id") == selected.get("id")
            ),
            None,
        ),
        "refresh": refresh_report,
        "scheduled_refresh": scheduled_refresh,
        "draw_replayed": bool(result.get("draw_replayed")),
    }
    window = engine.publish_window(
        app_id="wallpaper-lottery",
        title="换背景",
        payload=payload,
        ttl_sec=None,
    )
    engine.db.complete_occurrence(
        occ["id"],
        prepared_payload={
            "selected_id": selected.get("id"),
            "window_id": window["id"],
            "refresh": refresh_report,
            "scheduled_refresh": scheduled_refresh,
        },
        detail=f"wallpaper.draw selected {selected.get('id')}",
    )
    return {"ok": True, "duplicate": False, "message": None, "window": window}


# ---------------------------------------------------------------------------
# Slow wallpaper refreshes
# ---------------------------------------------------------------------------
@register_action("wallpaper.refresh")
async def _wallpaper_refresh(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    if engine.wallpaper is None:
        engine.db.mark_occurrence(
            occ["id"],
            "failed",
            error="wallpaper service unavailable",
            detail="wallpaper refresh failed: service unavailable",
        )
        return {"ok": False, "duplicate": False, "message": None}
    try:
        report = await engine.wallpaper.refresh_async()
    except Exception as exc:
        log.exception("wallpaper refresh failed")
        engine.db.mark_occurrence(
            occ["id"],
            "failed",
            error=str(exc)[:500],
            detail=f"wallpaper refresh failed: {exc}",
        )
        return {"ok": False, "duplicate": False, "message": None}
    payload = {
        "reason": prepared.get("reason", "needs_refresh"),
        "report": report.as_dict(),
        "current_id": (
            engine.wallpaper.snapshot().get("current", {}).get("id")
            if engine.wallpaper.snapshot().get("current")
            else None
        ),
    }
    if not report.ok:
        engine.db.mark_occurrence(
            occ["id"],
            "failed",
            error="no wallpaper was refreshed",
            detail=f"wallpaper refresh produced nothing: {report.detail}",
        )
        return {"ok": False, "duplicate": False, "message": None}
    return engine.db.complete_occurrence(
        occ["id"],
        prepared_payload=payload,
        detail=report.detail,
    )


@register_action("wallpaper.refresh_static")
async def _wallpaper_refresh_static(
    ex: ActionExecutor, occ, now, prepared, definition
):
    engine = ex.engine
    if engine.wallpaper is None or not engine.config.wallpaper.enabled:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="disabled",
            detail="wallpaper service disabled",
        )
        return {"ok": False, "duplicate": False, "message": None}
    try:
        report = await engine.wallpaper.refresh_static()
    except Exception as exc:
        log.exception("static wallpaper refresh failed")
        engine.db.mark_occurrence(
            occ["id"],
            "failed",
            error=str(exc)[:500],
            detail=f"static wallpaper refresh failed: {exc}",
        )
        return {"ok": False, "duplicate": False, "message": None}
    if not report.ok:
        engine.db.mark_occurrence(
            occ["id"],
            "failed",
            error="no static wallpaper was refreshed",
            detail=f"static wallpaper refresh produced nothing: {report.detail}",
        )
        return {"ok": False, "duplicate": False, "message": None}
    return engine.db.complete_occurrence(
        occ["id"],
        prepared_payload={"report": report.as_dict()},
        detail=report.detail,
    )


# ---------------------------------------------------------------------------
# Slow LLM whisper
# ---------------------------------------------------------------------------
@register_action("whisper")
async def _whisper(ex: ActionExecutor, occ, now, prepared, definition):
    engine = ex.engine
    fallback = str(
        definition.get("fallback") or prepared.get("fallback") or ""
    ).strip()
    text: str | None = None
    meme: str | None = None
    try:
        async with engine._llm_sem:
            text, meme = await _generate_whisper(engine, occ, now, definition)
    except Exception as exc:
        log.warning("llm_at_run event failed: %s", exc)
        text = fallback or None
    if text is None and fallback:
        text = fallback
    if not text:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="no_content",
            detail="llm_at_run produced no fallback",
        )
        return {"ok": False, "duplicate": False, "message": None}
    if engine.muted or engine.night_active:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="night" if engine.night_active else "muted",
            detail="random content suppressed by night/mute state",
        )
        return {"ok": False, "duplicate": False, "message": None}
    origin = str((occ or {}).get("origin") or "schedule")
    available = (
        engine.has_ready_client()
        if origin == "ambient"
        else engine.has_active_client()
    )
    if not available:
        engine.db.mark_occurrence(
            occ["id"],
            "skipped",
            skip_reason="no_ready_client" if origin == "ambient" else "no_client",
            detail="no visible ready page when slow content was ready"
            if origin == "ambient"
            else "no active page when slow content was ready",
        )
        return {"ok": False, "duplicate": False, "message": None}
    message = {
        "role": "assistant",
        "content": text,
        "kind": "whisper",
        "action": None,
        "meme": meme,
    }
    result = engine.db.complete_occurrence(
        occ["id"],
        message=message,
        prepared_text=text,
        prepared_meme=meme,
        detail="llm_at_run executed",
    )
    if result.get("message"):
        engine.on_message(result["message"])
    return result


async def _generate_whisper(engine: Any, occ, now, definition):
    if not engine.llm.available:
        return None, None
    system = prompts.system_prompt(
        engine.config.pet.persona,
        engine.config.pet.name,
        now,
        history_times=False,
    )
    meme_entry = None
    if engine.config.memes.enabled and engine.config.memes.whisper_enabled:
        meme_entry = engine.memes.pick_random()
    instruction = str(definition.get("prompt") or prompts.WHISPER_INSTRUCTION)
    if meme_entry is not None:
        instruction += prompts.whisper_meme_instruction(meme_entry.desc)
    raw = await engine.llm.generate(system, [{"role": "user", "content": instruction}])
    text = prompts.clean_whisper(raw)
    if not text:
        return None, None
    return text, (meme_entry.name if meme_entry is not None else None)
