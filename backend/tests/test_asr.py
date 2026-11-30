"""Local SenseVoice-Small transcription through the real sherpa-onnx runtime."""

import base64
import os
import threading
import time
import wave
from pathlib import Path

import pytest

MODEL = Path(os.getenv("YZPT_ASR_MODEL_DIR") or Path(os.getenv("APPDATA", "")) / "YZPT/models/asr/sense-voice-small")
SAMPLE = Path(__file__).with_name("asr-zh.wav")  # sherpa-onnx release test clip (16 kHz, zh)


def test_asr_reports_missing_model(client, monkeypatch, tmp_path):
    monkeypatch.setenv("YZPT_ASR_MODEL_DIR", str(tmp_path / "missing"))
    status = client.get("/api/v1/asr/status").json()
    assert status == status | {"available": False, "reason": "语音模型未安装"}
    response = client.post("/api/v1/asr/transcribe", json={"pcm16_base64": "AAAA"})
    assert response.status_code == 409 and response.json()["code"] == "asr_unavailable"


@pytest.mark.skipif(not (MODEL / "model.int8.onnx").is_file(), reason="SenseVoice model not installed")
def test_asr_transcribes_chinese_speech(client, monkeypatch):
    monkeypatch.setenv("YZPT_ASR_MODEL_DIR", str(MODEL))
    assert client.get("/api/v1/asr/status").json()["available"] is True
    with wave.open(str(SAMPLE)) as clip:
        assert clip.getframerate() == 16000 and clip.getnchannels() == 1
        pcm = clip.readframes(clip.getnframes())
    result = client.post("/api/v1/asr/transcribe", json={
        "pcm16_base64": base64.b64encode(pcm).decode(), "sample_rate": 16000})
    assert result.status_code == 200, result.text
    body = result.json()
    assert "早上" in body["text"] and "下午" in body["text"]
    assert 5 < body["seconds"] < 6 and body["decode_ms"] < 5000
    # Devices may report 48 kHz even when a lower AudioContext rate was requested.
    import numpy as np
    from scipy.signal import resample_poly

    upsampled = resample_poly(np.frombuffer(pcm, dtype="<i2").astype(np.float32), 3, 1)
    high_rate_pcm = np.clip(upsampled, -32768, 32767).astype("<i2").tobytes()
    high_rate = client.post("/api/v1/asr/transcribe", json={
        "pcm16_base64": base64.b64encode(high_rate_pcm).decode(), "sample_rate": 48000})
    assert high_rate.status_code == 200, high_rate.text
    assert "早上" in high_rate.json()["text"] and "下午" in high_rate.json()["text"]
    # A partial (first half) decodes independently, as live dictation does.
    half = client.post("/api/v1/asr/transcribe", json={
        "pcm16_base64": base64.b64encode(pcm[: len(pcm) // 2]).decode()}).json()
    assert half["text"] and half["text"] != body["text"]
    silence = client.post("/api/v1/asr/transcribe", json={
        "pcm16_base64": base64.b64encode(b"\0\0" * 800).decode()}).json()
    assert silence["text"] == ""
    odd = client.post("/api/v1/asr/transcribe", json={"pcm16_base64": base64.b64encode(b"\0").decode()})
    assert odd.status_code == 400


def test_asr_accepts_valid_48khz_segment_size():
    from app.asr import AsrRequest

    pcm = base64.b64encode(b'\0\0' * (48000 * 25)).decode()
    assert AsrRequest(pcm16_base64=pcm, sample_rate=48000).sample_rate == 48000


def test_model_install_failure_and_retry(client, monkeypatch, tmp_path):
    from app.asr_install import FILES

    entered, release = threading.Event(), threading.Event()
    attempts = []

    def install(target, progress):
        attempts.append(target)
        progress(16, 32, False)
        entered.set()
        assert release.wait(5)
        if len(attempts) == 1:
            raise ValueError("语音模型校验失败")
        target.mkdir(parents=True)
        for name in FILES:
            (target / name).write_bytes(b"checked")

    def wait_state(state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = client.get("/api/v1/asr/status").json()
            if result["state"] == state:
                return result
            time.sleep(0.02)
        pytest.fail(f"Expected {state}, got {result}")

    monkeypatch.setenv("YZPT_ASR_MODEL_DIR", str(tmp_path / "absent"))
    monkeypatch.setattr("app.asr.install_model", install)
    assert client.post("/api/v1/asr/model").json()["state"] == "downloading"
    assert entered.wait(5)
    assert client.post("/api/v1/asr/model").json()["downloaded_bytes"] == 16
    assert client.delete("/api/v1/asr/model").status_code == 409
    release.set()
    assert wait_state("failed")["reason"] == "语音模型校验失败"
    assert not attempts[0].exists()
    client.post("/api/v1/asr/model")
    assert wait_state("installed")["source"] == "managed"
    assert len(attempts) == 2


def test_external_model_stays_on_disk_when_disabled(client, monkeypatch, tmp_path):
    from app.asr_install import FILES

    for name in FILES:
        (tmp_path / name).write_bytes(b"external")
    monkeypatch.setenv("YZPT_ASR_MODEL_DIR", str(tmp_path))
    assert client.get("/api/v1/asr/status").json()["source"] == "external"
    assert client.delete("/api/v1/asr/model").json()["state"] == "disabled"
    assert all((tmp_path / name).is_file() for name in FILES)
    assert client.post("/api/v1/asr/model").json()["state"] == "installed"
