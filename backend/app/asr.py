"""Local speech recognition with SenseVoice-Small through sherpa-onnx.

Audio never leaves the machine. The renderer streams mono PCM segments at the actual device rate; each request
decodes one segment (SenseVoice is non-autoregressive, so re-decoding a growing segment for live
partial text is cheap).
"""

from __future__ import annotations

import base64
import logging
import os
import threading
import time
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from .asr_install import FILES, MODEL_ID, install_model
from .capabilities.file_removal import move_to_system_trash
from .core import Settings, UserError

MAX_SECONDS = 60
SAMPLE_RATE = 16000


class AsrStatus(BaseModel):
    available: bool
    state: Literal["missing", "downloading", "verifying", "installed", "disabled", "failed"]
    source: Literal["managed", "external", "bundled"] | None = None
    size_bytes: int = 0
    downloaded_bytes: int = 0
    download_bytes: int = 0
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
        self.lock = threading.RLock()
        self._recognizers: dict[str, object] = {}
        self._transfer: AsrStatus | None = None

    @property
    def managed_dir(self) -> Path:
        return self.settings.directory / "models" / "asr" / MODEL_ID

    def _location(self) -> tuple[Path, Literal["managed", "external", "bundled"]]:
        managed = self.managed_dir
        override = os.getenv("YZPT_ASR_MODEL_DIR")
        external = Path(override) if override else Path(__file__).resolve().parents[2] / "resources/models/asr" / MODEL_ID
        if external != managed and all((external / name).is_file() for name in FILES):
            if override or not all((managed / name).is_file() for name in FILES):
                return external, "external" if override else "bundled"
        return managed, "managed"

    def status(self) -> AsrStatus:
        with self.lock:
            if self._transfer and self._transfer.state != "failed":
                return self._transfer
            directory, source = self._location()
            if not all((directory / name).is_file() for name in FILES):
                return self._transfer or AsrStatus(state="missing", available=False, reason="语音模型未安装")
            size = sum((directory / name).stat().st_size for name in FILES)
            if source != "managed" and self.settings.read().get("asr_external_disabled"):
                return AsrStatus(state="disabled", source=source, available=False, size_bytes=size)
            try:
                import sherpa_onnx  # noqa: F401
            except ImportError:
                return AsrStatus(state="installed", source=source, available=False, size_bytes=size,
                                 reason="语音识别组件不可用")
            return AsrStatus(state="installed", source=source, available=True, size_bytes=size)

    def install(self) -> AsrStatus:
        with self.lock:
            current = self.status()
            if current.state == "disabled":
                self.settings.write({"asr_external_disabled": False})
                return self.status()
            if current.state not in {"missing", "failed"}:
                return current
            self._progress(0, 0, False)
            threading.Thread(target=self._download, daemon=True, name="sensevoice-download").start()
            return self.status()

    def _progress(self, received: int, total: int, verifying: bool) -> None:
        with self.lock:
            self._transfer = AsrStatus(state="verifying" if verifying else "downloading", available=False,
                                       downloaded_bytes=received, download_bytes=total)

    def _download(self) -> None:
        try:
            install_model(self.managed_dir, self._progress)
        except Exception as error:
            logging.getLogger(__name__).exception("SenseVoice installation failed")
            reason = str(error) if isinstance(error, ValueError) else "下载或安装失败，请检查网络和磁盘空间后重试"
            with self.lock:
                self._transfer = AsrStatus(state="failed", available=False, reason=reason)
        else:
            with self.lock:
                self._recognizers.clear()
                self._transfer = None

    def remove(self) -> AsrStatus:
        with self.lock:
            status = self.status()
            if status.state in {"downloading", "verifying"}:
                raise UserError("模型正在安装", "asr_installing", 409)
            if status.state == "installed":
                self._recognizers.clear()
                directory, source = self._location()
                if source == "managed":
                    owned = {*FILES, "model.json"}
                    if all(path.name in owned and path.is_file() for path in directory.iterdir()):
                        move_to_system_trash(directory)
                    else:
                        for name in owned:
                            if (directory / name).is_file():
                                move_to_system_trash(directory / name)
                self.settings.write({"asr_external_disabled": True})
            self._transfer = None
            return self.status()

    def _recognizer(self, language: str):
        if language not in self._recognizers:
            import sherpa_onnx

            directory, _ = self._location()
            self._recognizers[language] = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(directory / "model.int8.onnx"), tokens=str(directory / "tokens.txt"),
                num_threads=min(4, os.cpu_count() or 2), use_itn=True, language=language,
            )
        return self._recognizers[language]

    def transcribe(self, body: AsrRequest) -> AsrResult:
        with self.lock:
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
            recognizer = self._recognizer(body.language)
            stream = recognizer.create_stream()
            stream.accept_waveform(body.sample_rate, samples)
            recognizer.decode_stream(stream)
            text = stream.result.text.strip()
            return AsrResult(text=text, seconds=round(seconds, 3),
                             decode_ms=round((time.perf_counter() - started) * 1000, 1))
