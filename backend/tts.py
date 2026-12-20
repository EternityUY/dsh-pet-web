"""Edge TTS synthesis with a small cache, retries, and a fallback voice."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from pathlib import Path

import edge_tts

from .config import Config

log = logging.getLogger("petweb.tts")


class TTSError(Exception):
    """TTS failed; the message is suitable for the local UI."""


class TTSClient:
    def __init__(self, config: Config, cache_dir: Path) -> None:
        self.config = config
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.voice = config.voice.name
        allowed = list(config.voice.voices)
        if self.voice not in allowed:
            allowed.insert(0, self.voice)
        self.allowed_voices = allowed

    @property
    def available(self) -> bool:
        return bool(self.config.voice.enabled)

    def _voice_chain(self, requested: str | None) -> list[str]:
        voice = requested if requested in self.allowed_voices else self.voice
        chain = [voice]
        fallback = self.config.voice.fallback_name
        if fallback and fallback != voice:
            chain.append(fallback)
        return chain

    def _cache_path(self, text: str, voice: str) -> Path:
        key = hashlib.sha256(
            f"{voice}\n{self.config.voice.rate}\n{text}".encode("utf-8")
        ).hexdigest()
        return self.cache_dir / f"{key}.mp3"

    async def synthesize(self, text: str, requested_voice: str | None = None) -> bytes:
        if not self.available:
            raise TTSError("语音合成没有开启")
        text = (text or "").strip()
        if not text:
            raise ValueError("要念的文字是空的")
        if len(text) > 500:
            raise ValueError("要念的文字超过 500 字了")

        last_error: Exception | None = None
        for voice in self._voice_chain(requested_voice):
            cache = self._cache_path(text, voice)
            if cache.exists():
                try:
                    return cache.read_bytes()
                except OSError:
                    log.warning("failed to read TTS cache %s", cache)

            for attempt in range(2):
                try:
                    audio = await asyncio.wait_for(self._stream_audio(text, voice), timeout=30.0)
                    if not audio:
                        raise TTSError("Edge 没有返回音频")
                    self._store_cache(cache, audio)
                    return audio
                except Exception as exc:  # edge-tts raises several different errors
                    last_error = exc
                    log.warning(
                        "TTS failed voice=%s attempt=%s: %s",
                        voice,
                        attempt + 1,
                        type(exc).__name__,
                    )
                    if attempt == 0:
                        await asyncio.sleep(0.8)
        raise TTSError("语音合成暂时不可用（Edge 可能限流了），稍后再试试") from last_error

    async def _stream_audio(self, text: str, voice: str) -> bytes:
        communicate = edge_tts.Communicate(
            text,
            voice,
            rate=self.config.voice.rate,
        )
        audio = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                audio.extend(chunk.get("data") or b"")
        return bytes(audio)

    @staticmethod
    def _store_cache(path: Path, audio: bytes) -> None:
        try:
            temp = path.with_suffix(".tmp")
            temp.write_bytes(audio)
            os.replace(temp, path)
        except OSError:
            log.warning("failed to write TTS cache %s", path)
