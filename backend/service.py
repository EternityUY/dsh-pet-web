"""Chat, memory, whisper scheduling and shared live state."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import animations, prompts
from .config import Config
from .db import Database
from .llm import LLMClient, LLMError
from .memes import MemePool
from .schedule import ScheduleEngine
from .sentences import SentencePool
from .tts import TTSClient
from .wallpapers import WallpaperService

log = logging.getLogger("petweb.service")


class ChatFailure(Exception):
    """A chat request failed after the user's message was already stored."""

    def __init__(self, message: str, user_message: dict[str, Any]) -> None:
        super().__init__(message)
        self.user_message = user_message


class PetService:
    def __init__(
        self,
        config: Config,
        db: Database,
        llm: LLMClient,
        tts: TTSClient,
        assets_dir: Path,
    ) -> None:
        self.config = config
        self.db = db
        self.llm = llm
        self.tts = tts
        self.assets_dir = assets_dir
        self.memes = MemePool(assets_dir / "memes", config.memes)
        self.sentences = SentencePool.load(
            assets_dir.parent / "content" / "sentences.json"
        )
        self.chat_lock = asyncio.Lock()
        self.busy = False
        self.latest_bubble: dict[str, Any] | None = self.db.latest_assistant()
        self.latest_animation: dict[str, Any] | None = None
        self.clients: dict[str, dict[str, Any]] = {}
        self._last_meme_name: str | None = None
        self._auto_meme_ready_at = 0.0
        self.wallpapers = WallpaperService(config, llm, assets_dir.parent)
        self.schedule = ScheduleEngine(
            config,
            db,
            self.memes,
            self.sentences,
            llm,
            has_active_client=self.has_active_client,
            has_ready_client=self.has_ready_client,
            has_visible_client=self.has_visible_client,
            on_message=self._publish_message,
            on_animation=self._publish_animation,
            wallpaper=self.wallpapers,
        )

    # ----- schedule callbacks -------------------------------------------
    def _publish_message(self, message: dict[str, Any]) -> None:
        self.latest_bubble = message

    def _publish_animation(self, name: str, kind: str, occurrence_id: str) -> None:
        try:
            animation_id: Any = int(occurrence_id)
        except (TypeError, ValueError):
            animation_id = occurrence_id
        self.latest_animation = {
            "id": animation_id,
            "name": name,
            "kind": kind,
            "created_at": time.time(),
        }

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

    @property
    def legacy_random_action_enabled(self) -> bool:
        schedule = self.config.schedule
        return bool(
            self.config.pet.random_action_enabled
            and not (
                schedule.random_events_enabled and schedule.random_action_count > 0
            )
        )

    @property
    def is_muted(self) -> bool:
        return bool(self.schedule.muted)

    # ----- lifecycle -----------------------------------------------------
    async def start(self) -> None:
        await self.schedule.start()
        if self.config.wallpaper.enabled and self.wallpapers.needs_refresh():
            self.schedule.request_wallpaper_refresh(reason="startup")

    async def stop(self) -> None:
        await self.schedule.stop()
        await self.wallpapers.close()

    # ----- active clients ------------------------------------------------
    def touch_client(
        self,
        client_id: str | None,
        *,
        visible: bool | None = None,
        ready: bool | None = None,
    ) -> None:
        key = (client_id or "_anonymous")[:100]
        now = time.time()
        previous = self.clients.get(key) or {}
        self.clients[key] = {
            "last_seen": now,
            "visible": bool(visible) if visible is not None else bool(previous.get("visible", False)),
            "ready": bool(ready) if ready is not None else bool(previous.get("ready", False)),
        }
        if len(self.clients) > 64:
            cutoff = now - 600
            self.clients = {
                k: value
                for k, value in self.clients.items()
                if float(value.get("last_seen") or 0) >= cutoff
            }

    def _fresh_client_states(self, now: float | None = None) -> list[dict[str, Any]]:
        current = time.time() if now is None else now
        return [
            value
            for value in self.clients.values()
            if current - float(value.get("last_seen") or 0) <= 25.0
        ]

    def active_client_count(self, now: float | None = None) -> int:
        return len(self._fresh_client_states(now))

    def visible_client_count(self, now: float | None = None) -> int:
        return sum(
            1
            for value in self._fresh_client_states(now)
            if value.get("visible")
        )

    def ready_client_count(self, now: float | None = None) -> int:
        return sum(
            1
            for value in self._fresh_client_states(now)
            if value.get("visible") and value.get("ready")
        )

    def has_active_client(self) -> bool:
        return self.active_client_count() > 0

    def has_visible_client(self) -> bool:
        return self.visible_client_count() > 0

    def has_ready_client(self) -> bool:
        return self.ready_client_count() > 0

    # ----- chat ----------------------------------------------------------
    async def chat(self, text: str, client_id: str | None = None) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise ValueError("说点什么吧")
        if len(text) > 2000:
            raise ValueError("消息太长啦，最多 2000 个字")
        self.touch_client(client_id)

        async with self.chat_lock:
            self.busy = True
            user_msg: dict[str, Any] | None = None
            try:
                if self.schedule.night_active:
                    user_msg = self.db.add_message("user", text, "chat")
                    reply = self.schedule.disturb("chat", text=text)
                    if reply is not None:
                        self.latest_bubble = reply
                    return {
                        "user": user_msg,
                        "assistant": reply,
                        "night": self.schedule.public_state(),
                    }
                now = datetime.now()
                history = self.db.get_recent_chat(self.config.pet.memory_rounds)
                system = prompts.system_prompt(
                    self.config.pet.persona,
                    self.config.pet.name,
                    now,
                    history_times=bool(history),
                )
                if self.config.schedule.model_tools_enabled:
                    system += prompts.SCHEDULE_TOOL_INSTRUCTION
                memes_allowed = bool(
                    self.config.memes.enabled and self.config.memes.chat_enabled
                )
                messages = prompts.build_history_messages(
                    history,
                    now,
                    include_meme=memes_allowed,
                    allowed_memes=set(self.memes.names) if memes_allowed else None,
                )
                names = (
                    animations.chat_action_names()
                    if self.config.pet.chat_action_enabled
                    else []
                )
                meme_entries = self.memes.chat_candidates(
                    "\n".join(
                        [text]
                        + [
                            str(message.get("content") or "")
                            for message in history[-3:]
                        ]
                    )
                )
                user_msg = self.db.add_message("user", text, "chat")
                instruction = prompts.action_instruction(names) if names else ""
                if meme_entries:
                    instruction += prompts.meme_instruction(
                        self.memes.catalog(meme_entries)
                    )
                messages.append({"role": "user", "content": text + instruction})

                raw = await self._generate_reply(system, messages)
                cleaned, action = prompts.extract_chat_action(raw, names)
                cleaned, meme = prompts.extract_chat_meme(cleaned, self.memes.names)
                if not memes_allowed:
                    meme = None
                elif meme is None:
                    meme = self._maybe_auto_meme(text, cleaned)
                if not cleaned:
                    cleaned = "……"
                assistant_msg = self.db.add_message(
                    "assistant", cleaned, "chat", action, meme
                )
                if meme:
                    self._last_meme_name = meme
                self.latest_bubble = assistant_msg
                self.schedule.next_whisper_at = (
                    time.time() + self.config.pet.whisper_interval_sec
                )
                return {
                    "user": user_msg,
                    "assistant": assistant_msg,
                    "action": action,
                }
            except LLMError as exc:
                log.warning("chat failed: %s", exc)
                if user_msg is not None:
                    raise ChatFailure(str(exc), user_msg) from exc
                raise
            except Exception as exc:  # keep the server alive and the UI informed
                log.exception("unexpected chat failure")
                if user_msg is not None:
                    raise ChatFailure("生成失败了，稍后再试试吧", user_msg) from exc
                raise
            finally:
                self.busy = False

    async def _generate_reply(
        self, system: str, messages: list[dict[str, Any]]
    ) -> str:
        """Run the chat model, executing validated schedule tool calls inline."""

        if not self.config.schedule.model_tools_enabled:
            return await self.llm.generate(system, messages)

        working = list(messages)
        tools = self.schedule.tool_definitions()
        last_content = ""
        for _ in range(4):
            message = await self.llm.complete(system, working, tools=tools)
            content = str(message.get("content") or "")
            raw_tool_calls = message.get("tool_calls")
            tool_calls = raw_tool_calls if isinstance(raw_tool_calls, list) else []
            if content:
                last_content = content
            if not tool_calls:
                if content:
                    return content
                break
            normalized_calls: list[dict[str, Any]] = []
            for index, call in enumerate(tool_calls):
                if len(normalized_calls) >= 5:
                    break
                if not isinstance(call, dict):
                    continue
                function = call.get("function")
                if not isinstance(function, dict):
                    continue
                name = str(function.get("name") or "")
                if not name:
                    continue
                raw_arguments = function.get("arguments")
                if raw_arguments is None:
                    arguments_text = "{}"
                elif isinstance(raw_arguments, str):
                    arguments_text = raw_arguments
                else:
                    try:
                        arguments_text = json.dumps(raw_arguments, ensure_ascii=False)
                    except (TypeError, ValueError):
                        arguments_text = "{}"
                normalized_calls.append(
                    {
                        "id": str(call.get("id") or f"call_{len(working)}_{index}"),
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": arguments_text,
                        },
                    }
                )
            if not normalized_calls:
                if content:
                    return content
                break
            working.append(
                {
                    "role": "assistant",
                    "content": content,
                    "tool_calls": normalized_calls,
                }
            )
            for call in normalized_calls:
                function = call["function"]
                name = function["name"]
                try:
                    arguments = json.loads(function["arguments"])
                    if not isinstance(arguments, dict):
                        raise ValueError("arguments must be an object")
                except (TypeError, ValueError):
                    result: dict[str, Any] = {
                        "ok": False,
                        "error": "invalid_arguments",
                    }
                else:
                    try:
                        result = self.schedule.tool_call(name, arguments)
                    except Exception as exc:
                        log.exception("schedule tool failed: %s", name)
                        result = {
                            "ok": False,
                            "error": "tool_failed",
                            "detail": str(exc),
                        }
                working.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
        if last_content:
            return last_content
        final = await self.llm.complete(system, working)
        return str(final.get("content") or "……")

    def disturb(
        self, trigger: str, *, text: str = "", client_id: str | None = None
    ) -> dict[str, Any] | None:
        """Handle a physical/manual interaction; only night time replies."""

        self.touch_client(client_id)
        message = self.schedule.disturb(trigger, text=text)
        if message is not None:
            self.latest_bubble = message
        return message

    def _maybe_auto_meme(self, user_text: str, reply_text: str) -> str | None:
        """Pick a meme for a clearly expressed emotion when the model didn't.

        This is a local, cheap fallback.  It only runs when the reply (or the
        user's line that prompted it) contains a known emotion keyword, so it
        does not add another model call and cannot fire on every message.
        """

        cfg = self.config.memes
        if not (cfg.enabled and cfg.chat_enabled and cfg.emotion_trigger_enabled):
            return None
        if cfg.emotion_trigger_chance <= 0:
            return None
        now = time.time()
        if now < self._auto_meme_ready_at:
            return None
        if random.random() >= cfg.emotion_trigger_chance:
            return None
        emotions = self.memes.detect_emotions(f"{user_text}\n{reply_text}")
        picked = self.memes.pick_for_emotions(
            emotions, exclude=self._last_meme_name
        )
        if picked is None:
            return None
        self._auto_meme_ready_at = now + cfg.cooldown_sec
        return picked.name

    # ----- whisper -------------------------------------------------------
    async def whisper(
        self, client_id: str | None = None, *, manual: bool = True
    ) -> dict[str, Any] | None:
        self.touch_client(client_id)

        async with self.chat_lock:
            self.busy = True
            try:
                if self.schedule.night_active:
                    if not manual:
                        return None
                    message = self.schedule.disturb("whisper")
                    if message is not None:
                        self.latest_bubble = message
                    return message
                if not self.llm.available:
                    raise LLMError("还没有配置模型 API Key，请检查 .env 里的 DEEPSEEK_API_KEY")
                now = datetime.now()
                system = prompts.system_prompt(
                    self.config.pet.persona,
                    self.config.pet.name,
                    now,
                    history_times=False,
                )
                meme_entry = None
                if self.config.memes.enabled and self.config.memes.whisper_enabled:
                    meme_entry = self.memes.pick_random(
                        exclude=self._last_meme_name
                    )
                content = prompts.WHISPER_INSTRUCTION
                if meme_entry is not None:
                    content += prompts.whisper_meme_instruction(meme_entry.desc)
                raw = await self.llm.generate(
                    system,
                    [{"role": "user", "content": content}],
                )
                text = prompts.clean_whisper(raw)
                if not text:
                    raise LLMError("模型没有返回可用的碎碎念")
                action = (
                    random.choice(animations.WHISPER_ANIMATIONS)
                    if animations.WHISPER_ANIMATIONS
                    else None
                )
                meme = meme_entry.name if meme_entry is not None else None
                message = self.db.add_message(
                    "assistant", text, "whisper", action, meme
                )
                if meme:
                    self._last_meme_name = meme
                self.latest_bubble = message
                self.schedule.next_whisper_at = (
                    time.time() + self.config.pet.whisper_interval_sec
                )
                return message
            finally:
                self.busy = False

    # ----- wallpapers -----------------------------------------------------
    async def draw_wallpaper(self, *, refresh_static: bool = False) -> dict[str, Any]:
        if not self.config.wallpaper.enabled:
            raise RuntimeError("wallpaper feature is disabled")
        refresh_report: dict[str, Any] | None = None
        if refresh_static:
            try:
                report = await self.wallpapers.refresh_static()
                refresh_report = report.as_dict()
            except Exception as exc:
                log.warning("debug static wallpaper refresh failed: %s", exc)
                refresh_report = {
                    "ok": False,
                    "static_added": 0,
                    "dynamic_added": 0,
                    "archived": 0,
                    "detail": str(exc),
                }
        result = await self.wallpapers.draw()
        scheduled_refresh = False
        if (
            not refresh_static
            and self.wallpapers.needs_refresh()
            and self.schedule.request_wallpaper_refresh(reason="needs_refresh")
            is not None
        ):
            scheduled_refresh = True
        result["refresh"] = refresh_report
        result["scheduled_refresh"] = scheduled_refresh
        return result

    # ----- state / bootstrap --------------------------------------------
    def _next_whisper_sec(self) -> int | None:
        if not self.schedule.legacy_whisper_enabled or not self.llm.available:
            return None
        return max(0, int(self.schedule.next_whisper_at - time.time()))

    def state(
        self,
        client_id: str | None = None,
        *,
        visible: bool | None = None,
        ready: bool | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        self.touch_client(client_id, visible=visible, ready=ready)
        return {
            "latest_bubble": self.latest_bubble,
            "latest_animation": self.latest_animation,
            "latest_window": self.schedule.latest_window,
            "busy": self.busy,
            "night": self.schedule.public_state(),
            "wallpaper": {"current": self.wallpapers.snapshot().get("current")},
            "next_whisper_sec": self._next_whisper_sec(),
            "active_clients": self.active_client_count(now),
            "visible_clients": self.visible_client_count(now),
            "ready_clients": self.ready_client_count(now),
            "chat_count": self.db.chat_count(),
            "chat_max_id": self.db.latest_chat_id(),
            "chat_clear_seq": self.db.chat_clear_seq(),
        }

    def memes_payload(self) -> dict[str, Any]:
        """Browser catalog: active modules, full library and pack metadata."""

        return {
            "enabled": self.config.memes.enabled,
            "chat_enabled": self.config.memes.chat_enabled,
            "whisper_enabled": self.config.memes.whisper_enabled,
            "emotion_trigger_enabled": self.config.memes.emotion_trigger_enabled,
            "active_packs": list(self.memes.active_packs),
            "packs": self.memes.pack_list(),
            "memes": self.memes.public_list(),
            "library": self.memes.public_list(all_entries=True),
        }

    def available_formats(self) -> list[str]:
        formats = []
        webm = self.assets_dir / "webm"
        mov = self.assets_dir / "mov"
        if webm.is_dir() and next(webm.glob("*.webm"), None) is not None:
            formats.append("webm")
        if mov.is_dir() and next(mov.glob("*.mov"), None) is not None:
            formats.append("mov")
        return formats

    def bootstrap(self) -> dict[str, Any]:
        next_whisper_sec = self._next_whisper_sec()
        return {
            "app": {
                "name": self.config.app.name,
                "version": self.config.app.version,
            },
            "pet": {
                "name": self.config.pet.name,
                "memory_rounds": self.config.pet.memory_rounds,
                "chat_action_enabled": self.config.pet.chat_action_enabled,
                "whisper_enabled": self.legacy_whisper_enabled,
                "whisper_interval_sec": self.config.pet.whisper_interval_sec,
                "random_action_enabled": self.legacy_random_action_enabled,
                "random_action_min_sec": self.config.pet.random_action_min_sec,
                "random_action_max_sec": self.config.pet.random_action_max_sec,
                "schedule_browse_chance": self.config.pet.schedule_browse_chance,
                "wallpaper_change_chance": self.config.pet.wallpaper_change_chance,
                "headwindow_chance": self.config.pet.headwindow_chance,
                "click_sound_enabled": self.config.pet.click_sound_enabled,
                "click_sound_volume": self.config.pet.click_sound_volume,
            },
            "memes": {
                "enabled": self.config.memes.enabled,
                "chat_enabled": self.config.memes.chat_enabled,
                "whisper_enabled": self.config.memes.whisper_enabled,
                "count": len(self.memes.entries),
            },
            "llm": {
                "model": self.config.llm.model,
                "available": self.llm.available,
            },
            "voice": {
                "enabled": self.config.voice.enabled,
                "whisper_enabled": self.config.voice.whisper_enabled,
                "name": self.config.voice.name,
                "voices": self.config.voice.voices,
                "volume": self.config.voice.volume,
            },
            "messages": self.db.get_chat_messages(limit=200),
            "latest_bubble_id": (
                self.latest_bubble["id"] if self.latest_bubble is not None else None
            ),
            "latest_animation": self.latest_animation,
            "latest_window": self.schedule.latest_window,
            "night": self.schedule.public_state(),
            "wallpaper": self.wallpapers.snapshot(),
            "headwindow": self.schedule.headwindow_payload(),
            "next_whisper_sec": next_whisper_sec,
            "chat_clear_seq": self.db.chat_clear_seq(),
            "formats": self.available_formats(),
        }

    # ----- clearing ------------------------------------------------------
    async def clear(self) -> dict[str, int]:
        async with self.chat_lock:
            self.busy = True
            try:
                removed, clear_seq = self.db.clear_chat()
                self.latest_bubble = None
                self.schedule.next_whisper_at = (
                    time.time() + self.config.pet.whisper_interval_sec
                )
                return {"removed": removed, "chat_clear_seq": clear_seq}
            finally:
                self.busy = False
