"""Local speech recognition with SenseVoice-Small through sherpa-onnx.

Audio never leaves the machine. The renderer streams mono PCM segments at the actual device rate; each request
decodes one segment (SenseVoice is non-autoregressive, so re-decoding a growing segment for live
partial text is cheap). The model is installed by resources/tools/setup_asr.py.
"""

from __future__ import annotations

import base64
import os
import threading
import time
from pathlib import Path

import numpy as np
from pydantic import BaseModel, Field

from .core import Settings, UserError

MODEL_ID = "sense-voice-small"
MAX_SECONDS = 60
SAMPLE_RATE = 16000


class AsrStatus(BaseModel):
    available: bool
    model: str = "SenseVoice-Small"
    reason: str | None = None
    sample_rate: int = SAMPLE_RATE
    max_seconds: int = MAX_SECONDS


class AsrRequest(BaseModel):
    pcm16_base64: str = Field(min_length=1, max_length=MAX_SECONDS * 48000 * 2 * 4 // 3 + 16)
    sample_rate: int = Field(default=SAMPLE_RATE, ge=8000, le=48000)
    language: str = Field(default="auto", pattern="^(auto|zh|en|ja|ko|yue)$")


class AsrResult(BaseModel):
    text: str
    seconds: float
    decode_ms: float


class SpeechRecognizer:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = threading.Lock()
        self._recognizers: dict[str, object] = {}

    def model_dir(self) -> Path:
        override = os.getenv("YZPT_ASR_MODEL_DIR")
        if override:
            return Path(override)
        candidates = [
            self.settings.directory / "models" / "asr" / MODEL_ID,
            Path(__file__).resolve().parents[2] / "resources" / "models" / "asr" / MODEL_ID,
        ]
        return next((item for item in candidates if (item / "model.int8.onnx").is_file()), candidates[0])

    def status(self) -> AsrStatus:
        directory = self.model_dir()
        if not (directory / "model.int8.onnx").is_file() or not (directory / "tokens.txt").is_file():
            return AsrStatus(available=False, reason="语音模型未安装")
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError:
            return AsrStatus(available=False, reason="语音识别组件不可用")
        return AsrStatus(available=True)

    def _recognizer(self, language: str):
        if language not in self._recognizers:
            import sherpa_onnx

            directory = self.model_dir()
            self._recognizers[language] = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(directory / "model.int8.onnx"), tokens=str(directory / "tokens.txt"),
                num_threads=min(4, os.cpu_count() or 2), use_itn=True, language=language,
            )
        return self._recognizers[language]

    def transcribe(self, body: AsrRequest) -> AsrResult:
        status = self.status()
        if not status.available:
            raise UserError(status.reason or "语音识别不可用", "asr_unavailable", 409)
        try:
            raw = base64.b64decode(body.pcm16_base64, validate=True)
        except ValueError as error:
            raise UserError("音频数据无效", "asr_invalid_audio") from error
        if len(raw) % 2:
            raise UserError("音频数据无效", "asr_invalid_audio")
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        seconds = len(samples) / body.sample_rate
        if seconds > MAX_SECONDS:
            raise UserError("单段语音过长", "asr_too_long", 413)
        if seconds < 0.1:
            return AsrResult(text="", seconds=seconds, decode_ms=0)
        started = time.perf_counter()
        with self.lock:
            recognizer = self._recognizer(body.language)
            stream = recognizer.create_stream()
            stream.accept_waveform(body.sample_rate, samples)
            recognizer.decode_stream(stream)
            text = stream.result.text.strip()
        return AsrResult(text=text, seconds=round(seconds, 3),
                         decode_ms=round((time.perf_counter() - started) * 1000, 1))
