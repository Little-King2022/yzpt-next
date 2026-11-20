"""Stream raw DeepSeek audio through the authenticated local backend."""

from __future__ import annotations

import anyio
import httpx
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..core import UserError
from ..schemas import TtsVoice
from .config import ModelConfiguration

ENDPOINT = "https://api.deepseek.com/v1/tools/tts"


class SpeechText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=10000)


async def synthesize(config: ModelConfiguration, text: str, voice: TtsVoice) -> StreamingResponse:
    text = text.strip()
    if not text:
        raise UserError("此回答没有可朗读的正文", "tts_empty", 400)
    if len(text) + sum("\u3400" <= char <= "\u9fff" or "\U00020000" <= char <= "\U000323af"
                       for char in text) > 10000:
        raise UserError("文本超过单次语音合成长度", "tts_text_too_long", 413)
    key = config.deepseek_key()
    if not key:
        raise UserError("请在模型设置中启用带 API 密钥的 DeepSeek 模型", "tts_key_missing", 409)

    client = httpx.AsyncClient(timeout=httpx.Timeout(65, connect=12), follow_redirects=False)
    try:
        request = client.build_request("POST", ENDPOINT, headers={"Authorization": f"Bearer {key}"},
                                       json={"text": text, "voice_id": voice, "format": "pcm",
                                             "filter_markdown": True})
        response = await client.send(request, stream=True)
    except BaseException as error:
        with anyio.CancelScope(shield=True):
            await client.aclose()
        if isinstance(error, httpx.RequestError):
            raise UserError("无法连接 DeepSeek 语音服务", "tts_offline", 502) from None
        raise
    if not response.is_success:
        await response.aclose()
        await client.aclose()
        code = response.status_code
        message = {
            400: "DeepSeek 无法朗读这段内容",
            401: "DeepSeek API 密钥无效",
            402: "DeepSeek API 余额不足",
            403: "DeepSeek API 密钥没有语音合成权限",
            429: "DeepSeek 语音请求过多，请稍后重试",
            503: "DeepSeek 语音服务繁忙，请稍后重试",
            504: "DeepSeek 语音合成超时",
        }.get(code, "DeepSeek 语音合成失败")
        raise UserError(message, "tts_provider_error", 502)

    async def audio():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            with anyio.CancelScope(shield=True):
                await response.aclose()
                await client.aclose()

    return StreamingResponse(audio(), media_type="application/octet-stream",
                             headers={"Cache-Control": "no-store"})
