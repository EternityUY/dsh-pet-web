"""Typed configuration for the web pet."""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote

from pydantic import BaseModel, Field, field_validator, model_validator

from .env import load_env


def parse_hhmm(value: str) -> time:
    """Parse a local ``HH:MM`` clock string (24-hour)."""

    text = (value or "").strip()
    try:
        hour_text, minute_text = text.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"时间格式应为 HH:MM：{value!r}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围：{value!r}")
    return time(hour, minute)


LOCAL_CONTENT_PREFIX = "/api/headwindow/local/"
LOCAL_CONTENT_ROOTS = ("assets", "content", "web")


def resolve_content_url(source: str | None, root: Path | None = None) -> str:
    """Turn a configured local path or URL into something a browser can load.

    Absolute URLs, root-relative URLs, ``data:`` and ``blob:`` values are passed
    through untouched.  Everything else is treated as a path inside the project
    and served through the local-content route.  This keeps music, video, games
    and web pages independent of whether they are hosted locally or remotely.
    """

    text = str(source or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://", "//", "/", "data:", "blob:")):
        return text
    # Windows drive paths look like a URL scheme ("C:"); handle them before
    # the generic scheme check below.
    windows_absolute = bool(re.match(r"^[A-Za-z]:[\\/]", text))
    if not windows_absolute and re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", text):
        return text
    if windows_absolute or text.startswith(("/", "\\")):
        candidate = Path(text)
        if root is not None:
            try:
                text = candidate.resolve().relative_to(root.resolve()).as_posix()
            except (OSError, ValueError):
                # A path outside the project is still accepted verbatim; the
                # local-content route will answer 404 instead of leaking it.
                return text.replace("\\", "/")
        else:
            return text.replace("\\", "/")
    normalized = text.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return LOCAL_CONTENT_PREFIX + quote(
        normalized,
        safe="/:@!$&'()*+,;=-._~",
    )


class NightConfig(BaseModel):
    enabled: bool = True
    start: str = "00:00"
    weekday_end: str = "07:40"
    weekend_end: str = "12:00"
    mute_buffer_sec: int = Field(300, ge=0)
    disturb_mute_delay_sec: int = Field(600, ge=0)
    disturb_cooldown_sec: int = Field(50, ge=0)
    disturb_max_per_night: int = Field(30, ge=0)

    def validate_window(self) -> None:
        start_time = parse_hhmm(self.start)
        weekday_end = parse_hhmm(self.weekday_end)
        weekend_end = parse_hhmm(self.weekend_end)
        for offset in range(7):
            day = date(2026, 1, 5) + timedelta(days=offset)
            end_time = weekend_end if day.weekday() >= 5 else weekday_end
            wake = day
            if start_time >= end_time:
                wake = day + timedelta(days=1)
                end_time = weekend_end if wake.weekday() >= 5 else weekday_end
            duration = (
                datetime.combine(wake, end_time) - datetime.combine(day, start_time)
            ).total_seconds()
            minimum = 2 * self.mute_buffer_sec
            if duration <= minimum:
                raise ValueError(
                    "night 配置非法：夜间时长必须大于 2×mute_buffer_sec"
                    f"（{day.isoformat()} 只有 {int(duration)} 秒）"
                )


def night_window(
    start_date: date, config: NightConfig
) -> tuple[datetime, datetime, datetime, datetime]:
    """Return (start, wake, mute_start, mute_end) for the night starting on a date.

    ``start_date`` is the local date on which the night begins.  The wake date
    is the same day when ``start`` is before that day's wake time, otherwise the
    next day; the wake time itself is chosen by the wake date's weekday.
    """

    start_time = parse_hhmm(config.start)
    weekday_end = parse_hhmm(config.weekday_end)
    weekend_end = parse_hhmm(config.weekend_end)
    start_dt = datetime.combine(start_date, start_time)
    wake_date = start_date
    end_time = weekend_end if wake_date.weekday() >= 5 else weekday_end
    if start_time >= end_time:
        wake_date = start_date + timedelta(days=1)
        end_time = weekend_end if wake_date.weekday() >= 5 else weekday_end
    wake_dt = datetime.combine(wake_date, end_time)
    buffer = timedelta(seconds=config.mute_buffer_sec)
    return start_dt, wake_dt, start_dt + buffer, wake_dt - buffer


def current_night_window(
    now: datetime, config: NightConfig
) -> tuple[datetime, datetime, datetime, datetime] | None:
    """Return the night window containing ``now`` (local time), if any."""

    for offset in (-1, 0):
        start_date = (now + timedelta(days=offset)).date()
        window = night_window(start_date, config)
        if window[0] <= now < window[1]:
            return window
    return None


class ScheduleConfig(BaseModel):
    horizon_days: int = Field(2, ge=1, le=14)
    reminder_resend_window_sec: int = Field(21600, ge=0)
    retention_days: int = Field(30, ge=1)
    log_retention_days: int = Field(90, ge=1)
    batch_cap: int = Field(20, ge=1, le=200)
    ensure_interval_sec: int = Field(60, ge=5)
    model_tools_enabled: bool = True
    model_daily_create_limit: int = Field(10, ge=0)
    random_events_enabled: bool = False
    random_action_count: int = Field(3, ge=0, le=48)
    random_meme_count: int = Field(2, ge=0, le=48)
    random_whisper_count: int = Field(2, ge=0, le=48)
    random_window: list[str] = Field(
        default_factory=lambda: ["08:00", "23:00"]
    )
    random_min_gap_sec: int = Field(1800, ge=0)
    maintenance_time: str = "03:30"


class AmbientConfig(BaseModel):
    ambient_max_delay_sec: int = Field(120, ge=0, le=3600)
    ambient_guard_sec: int = Field(10, ge=0, le=600)
    window_min_gap_sec: int = Field(20, ge=0, le=3600)


class HeadWindowAppConfig(BaseModel):
    id: str
    title: str = ""
    kind: str = "iframe"
    source: str | None = None
    url: str | None = None
    src: str | None = None
    media_type: str | None = None
    width: int = Field(320, ge=80, le=2400)
    height: int = Field(220, ge=80, le=2400)
    weight: float = Field(1.0, ge=0.0)
    enabled: bool = True
    autoplay: bool = True
    muted: bool = False
    allow: str | None = None
    visualizer: bool = True
    activity: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _pick_source(cls, data: object) -> object:
        if isinstance(data, dict):
            payload = dict(data)
            if not payload.get("source"):
                payload["source"] = payload.get("url") or payload.get("src")
            return payload
        return data

    @field_validator("id")
    @classmethod
    def _clean_id(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("headwindow App 的 id 不能为空")
        return text

    @model_validator(mode="after")
    def _normalize(self) -> "HeadWindowAppConfig":
        raw_kind = str(self.kind or "iframe").strip().lower()
        kind = raw_kind
        if kind in ("music", "audio"):
            kind = "media"
            self.media_type = "audio"
        elif kind == "video":
            kind = "media"
            self.media_type = "video"
        elif kind in ("web", "link", "url", "page", "html", "game"):
            kind = "iframe"
        self.kind = kind or "iframe"
        if self.media_type:
            media = str(self.media_type).strip().lower()
            if media in ("music",):
                media = "audio"
            self.media_type = media
        activity = str(self.activity or "").strip().lower()
        if not activity:
            if raw_kind in ("music", "audio"):
                activity = "music"
            elif raw_kind == "video":
                activity = "video"
            elif raw_kind == "game":
                activity = "game"
            elif self.media_type == "audio":
                activity = "music"
            elif self.media_type == "video":
                activity = "video"
            else:
                source = str(self.source or "").split("?")[0].split("#")[0].lower()
                if source.endswith(
                    (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac")
                ):
                    activity = "music"
                elif source.endswith((".mp4", ".webm", ".ogv", ".mov", ".m4v")):
                    activity = "video"
        if activity == "audio":
            activity = "music"
        if activity not in ("game", "music", "video", "focus", "enjoy"):
            activity = ""
        self.activity = activity
        if not self.title:
            self.title = self.id
        return self

    def public(self, root: Path | None = None) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "source": resolve_content_url(self.source, root),
            "media_type": self.media_type,
            "width": self.width,
            "height": self.height,
            "weight": self.weight,
            "enabled": self.enabled,
            "autoplay": self.autoplay,
            "muted": self.muted,
            "allow": self.allow,
            "visualizer": self.visualizer,
            "activity": self.activity,
        }


class HeadWindowConfig(BaseModel):
    enabled: bool = True
    ttl_sec: int = Field(60, ge=1, le=3600)
    auto_media: bool = True
    apps: list[HeadWindowAppConfig] = Field(default_factory=list)


class DebugConfig(BaseModel):
    enabled: bool = True
    max_pending: int = Field(20, ge=0, le=1000)
    max_requests_per_minute: int = Field(30, ge=0, le=10000)


class AppInfo(BaseModel):
    name: str = "大肥鱼 Web 宠物"
    version: str = "0.5.0"


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = Field(8765, ge=1, le=65535)


class PetConfig(BaseModel):
    name: str = "蓝毛小女仆"
    persona: str = ""
    memory_rounds: int = Field(10, ge=1, le=50)
    chat_action_enabled: bool = True
    whisper_enabled: bool = True
    whisper_interval_sec: int = Field(300, ge=5)
    random_action_enabled: bool = True
    random_action_min_sec: int = Field(25, ge=3)
    random_action_max_sec: int = Field(70, ge=3)
    schedule_browse_chance: float = Field(0.18, ge=0.0, le=1.0)
    wallpaper_change_chance: float = Field(0.1, ge=0.0, le=1.0)
    headwindow_chance: float = Field(0.1, ge=0.0, le=1.0)
    click_sound_enabled: bool = True
    click_sound_volume: float = Field(0.35, ge=0.0, le=1.0)


class MemesConfig(BaseModel):
    enabled: bool = True
    packs: list[str] = Field(default_factory=lambda: ["maid"])
    chat_enabled: bool = True
    whisper_enabled: bool = True
    max_candidates: int = Field(30, ge=1, le=200)
    emotion_trigger_enabled: bool = True
    emotion_trigger_chance: float = Field(0.4, ge=0.0, le=1.0)
    cooldown_sec: float = Field(15.0, ge=0.0, le=600.0)


class LLMConfig(BaseModel):
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-flash"
    api_key_env: str = "DEEPSEEK_API_KEY"
    api_key: str | None = None
    temperature: float = Field(0.8, ge=0.0, le=2.0)
    timeout_sec: float = Field(90.0, ge=10.0, le=600.0)


class VoiceConfig(BaseModel):
    enabled: bool = True
    whisper_enabled: bool = True
    name: str = "zh-CN-XiaoyiNeural"
    fallback_name: str | None = "zh-CN-XiaoxiaoNeural"
    rate: str = "+0%"
    volume: float = Field(0.95, ge=0.0, le=1.5)
    voices: list[str] = Field(
        default_factory=lambda: [
            "zh-CN-XiaoyiNeural",
            "zh-CN-XiaoxiaoNeural",
            "zh-CN-YunxiNeural",
            "zh-CN-YunjianNeural",
        ]
    )


class ASRConfig(BaseModel):
    enabled: bool = True
    model_path: str = "models/sensevoice/model.int8.onnx"
    tokens_path: str = "models/sensevoice/tokens.txt"
    num_threads: int = Field(2, ge=1, le=8)
    use_itn: bool = True
    max_seconds: float = Field(30.0, ge=1.0, le=120.0)


class WallpaperConfig(BaseModel):
    enabled: bool = True
    pool_size: int = Field(10, ge=2, le=40)
    static_count: int = Field(5, ge=0, le=40)
    dynamic_count: int = Field(5, ge=1, le=40)
    static_max_age_days: int = Field(3, ge=1)
    dynamic_max_age_days: int = Field(5, ge=1)
    bing_timeout_sec: float = Field(8.0, ge=1.0, le=60.0)
    refresh_delay_sec: int = Field(300, ge=0, le=3600)
    llm_max_concurrent: int = Field(2, ge=1, le=4)


class Config(BaseModel):
    app: AppInfo = Field(default_factory=AppInfo)
    server: ServerConfig = Field(default_factory=ServerConfig)
    pet: PetConfig = Field(default_factory=PetConfig)
    memes: MemesConfig = Field(default_factory=MemesConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    asr: ASRConfig = Field(default_factory=ASRConfig)
    night: NightConfig = Field(default_factory=NightConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    wallpaper: WallpaperConfig = Field(default_factory=WallpaperConfig)
    ambient: AmbientConfig = Field(default_factory=AmbientConfig)
    headwindow: HeadWindowConfig = Field(default_factory=HeadWindowConfig)
    debug: DebugConfig = Field(default_factory=DebugConfig)
    root: Path | None = Field(default=None, exclude=True)

    @property
    def llm_api_key(self) -> str:
        """Resolve the model key without ever exposing it to the browser."""

        return (self.llm.api_key or os.environ.get(self.llm.api_key_env) or "").strip()

    def normalize(self) -> "Config":
        if self.pet.random_action_max_sec < self.pet.random_action_min_sec:
            self.pet.random_action_max_sec = self.pet.random_action_min_sec
        if not self.voice.voices:
            self.voice.voices = [self.voice.name]
        if self.voice.name not in self.voice.voices:
            self.voice.voices.insert(0, self.voice.name)
        parse_hhmm(self.night.start)
        parse_hhmm(self.night.weekday_end)
        parse_hhmm(self.night.weekend_end)
        self.night.validate_window()
        parse_hhmm(self.schedule.maintenance_time)
        window = [parse_hhmm(item) for item in self.schedule.random_window]
        if len(window) != 2 or window[0] >= window[1]:
            raise ValueError("schedule.random_window 必须是两个递增的 HH:MM 时间")
        return self


def load_config(root: Path) -> Config:
    """Load config.json, falling back to defaults for missing fields."""

    load_env(root / ".env")
    config_path = root / "config.json"
    if not config_path.exists():
        raise RuntimeError(f"找不到配置文件：{config_path}")
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"config.json 不是合法 JSON：{exc}") from exc
    config = Config.model_validate(raw).normalize()
    config.root = root.resolve()
    return config
