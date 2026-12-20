"""Small server-side speech recognizer built on sherpa-onnx SenseVoice.

The browser records a short clip, resamples it to 16 kHz mono PCM and posts
the raw little-endian int16 samples here.  This keeps the audio decoding in
the browser (MediaRecorder may produce webm/opus or mp4/aac) and avoids a
server-side ffmpeg dependency.
"""

from __future__ import annotations

import importlib.util
import logging
import re
import threading
import time
from pathlib import Path

import numpy as np

from .config import Config

log = logging.getLogger("petweb.asr")

SAMPLE_RATE = 16000
MIN_SECONDS = 0.25


class ASRError(RuntimeError):
    """The recognizer is not available or failed to run."""


class ASRInputError(ValueError):
    """The uploaded clip is empty, too short, too long or silent."""


class ASRClient:
    def __init__(self, config: Config, root: Path) -> None:
        self.config = config.asr
        self.root = root
        self.model_path = self._resolve(self.config.model_path)
        self.tokens_path = self._resolve(self.config.tokens_path)
        self._recognizer = None
        self._lock = threading.Lock()

    def _resolve(self, value: str) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.root / path)

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    @property
    def available(self) -> bool:
        if not self.enabled:
            return False
        if not self.model_path.is_file() or not self.tokens_path.is_file():
            return False
        try:
            return importlib.util.find_spec("sherpa_onnx") is not None
        except (ImportError, ValueError):
            return False

    @property
    def ready(self) -> bool:
        return self._recognizer is not None

    @property
    def max_seconds(self) -> float:
        return self.config.max_seconds

    def load(self) -> None:
        """Load the model now; safe to call from a worker thread."""

        with self._lock:
            self._ensure_loaded_locked()

    def _ensure_loaded_locked(self) -> None:
        if self._recognizer is not None:
            return
        if not self.enabled:
            raise ASRError("语音识别没有开启")
        if not self.model_path.is_file() or not self.tokens_path.is_file():
            raise ASRError("语音识别模型文件不完整")
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise ASRError("缺少 sherpa-onnx，请先安装 requirements.txt") from exc

        started = time.time()
        try:
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(self.model_path),
                tokens=str(self.tokens_path),
                num_threads=self.config.num_threads,
                use_itn=self.config.use_itn,
                debug=False,
                provider="cpu",
            )
        except Exception as exc:
            raise ASRError(f"语音识别模型加载失败：{exc}") from exc
        log.info(
            "SenseVoice ASR 已加载：%s（%.1fs）",
            self.model_path.name,
            time.time() - started,
        )

    def recognize(self, pcm: bytes) -> tuple[str, float]:
        if not pcm:
            raise ASRInputError("没有收到录音")
        if len(pcm) % 2:
            raise ASRInputError("音频格式不对")
        duration = len(pcm) / 2 / SAMPLE_RATE
        if duration < MIN_SECONDS:
            raise ASRInputError("录音太短了，再说一次吧")
        if duration > self.max_seconds + 0.1:
            raise ASRInputError(f"录音太长了，最多 {self.max_seconds:g} 秒")

        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
        if rms < 0.002:
            raise ASRInputError("没有听清，再说一次吧")

        with self._lock:
            self._ensure_loaded_locked()
            stream = self._recognizer.create_stream()
            stream.accept_waveform(SAMPLE_RATE, samples)
            self._recognizer.decode_streams([stream])
            text = stream.result.text or ""

        # SenseVoice may emit <|zh|><|NEUTRAL|> style tags depending on the
        # model export; they are metadata, not something the LLM should see.
        text = re.sub(r"<\|.*?\|>", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            raise ASRInputError("没有听清，再说一次吧")
        return text, duration
