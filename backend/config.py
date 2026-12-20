"""Typed configuration for the web pet."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field

from .env import load_env


class AppInfo(BaseModel):
    name: str = "大肥鱼 Web 宠物"
    version: str = "0.1.0"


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


class Config(BaseModel):
    app: AppInfo = Field(default_factory=AppInfo)
    server: ServerConfig = Field(default_factory=ServerConfig)
    pet: PetConfig = Field(default_factory=PetConfig)
    memes: MemesConfig = Field(default_factory=MemesConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    asr: ASRConfig = Field(default_factory=ASRConfig)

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
    return Config.model_validate(raw).normalize()
