"""Alibaba Cloud Bailian Qwen3-ASR speech-to-text engine.

Uses the OpenAI-compatible DashScope endpoint with a base64 WAV data URI.
The DSH Feishu voice plugin uses the same endpoint/model and credential
class; the robot reuses the existing Bailian API key.
"""

from __future__ import annotations

import base64
import io
import os
import wave
from typing import Any

from .base import STTEngine

DEFAULT_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
DEFAULT_MODEL = "qwen3-asr-flash"
DEFAULT_CONTEXT = ""
MAX_SECONDS = 120
MAX_PCM_BYTES = MAX_SECONDS * 16000 * 2


class AliyunASREngine(STTEngine):
    name = "aliyun-asr"

    def __init__(self) -> None:
        self._url = (
            os.getenv("STACKCHAN_ALIYUN_ASR_URL", DEFAULT_URL).strip()
            or DEFAULT_URL
        )

    @staticmethod
    def _api_key() -> str:
        return (
            os.getenv("STACKCHAN_ALIYUN_ASR_API_KEY")
            or os.getenv("STACKCHAN_ALIYUN_API_KEY")
            or os.getenv("DASHSCOPE_API_KEY")
            or ""
        ).strip()

    async def transcribe(self, pcm: bytes, **opts: Any) -> dict[str, Any]:
        if not pcm:
            raise ValueError("Aliyun ASR: empty audio")
        if len(pcm) > MAX_PCM_BYTES:
            raise ValueError(
                f"Aliyun ASR: audio longer than {MAX_SECONDS} seconds"
            )
        api_key = self._api_key()
        if not api_key:
            raise RuntimeError(
                "Aliyun ASR: missing STACKCHAN_ALIYUN_ASR_API_KEY / DASHSCOPE_API_KEY"
            )

        wav = io.BytesIO()
        with wave.open(wav, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(pcm)
        data_uri = (
            "data:audio/wav;base64,"
            + base64.b64encode(wav.getvalue()).decode("ascii")
        )
        model = os.getenv("STACKCHAN_ALIYUN_ASR_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        language = opts.get("language")
        asr_options: dict[str, Any] = {"enable_itn": False}
        if isinstance(language, str) and language.strip() and language.strip().lower() != "auto":
            asr_options["language"] = language.strip().lower()
        messages: list[dict[str, Any]] = []
        context = os.getenv("STACKCHAN_ALIYUN_ASR_CONTEXT", DEFAULT_CONTEXT).strip()
        if context:
            # Qwen3-ASR only accepts system context as a text-content array.
            messages.append(
                {
                    "role": "system",
                    "content": [{"type": "text", "text": context}],
                }
            )
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_audio",
                        "input_audio": {"data": data_uri},
                    }
                ],
            }
        )
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "asr_options": asr_options,
        }

        try:
            timeout = float(os.getenv("STACKCHAN_ALIYUN_ASR_TIMEOUT", "60"))
        except ValueError:
            timeout = 60.0
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "Aliyun ASR requires httpx (pip install stackchan-mcp[stt])"
            ) from exc

        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                response = await client.post(
                    self._url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except Exception as exc:
            raise RuntimeError(f"Aliyun ASR request failed: {exc}") from exc

        if response.status_code != 200:
            message = ""
            try:
                body = response.json()
                if isinstance(body, dict):
                    err = body.get("error")
                    if isinstance(err, dict):
                        message = str(err.get("message") or "")
                    elif err:
                        message = str(err)
                    message = message or str(body.get("message") or "")
            except Exception:
                pass
            suffix = f": {message[:200]}" if message else ""
            raise RuntimeError(
                f"Aliyun ASR failed (HTTP {response.status_code}){suffix}"
            )
        try:
            body = response.json()
        except Exception as exc:
            raise RuntimeError("Aliyun ASR returned invalid JSON") from exc
        try:
            text = body["choices"][0]["message"]["content"]
        except Exception:
            text = None
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("Aliyun ASR response is missing text")
        result: dict[str, Any] = {
            "text": text.strip(),
            "language": language if isinstance(language, str) and language else "auto",
        }
        usage = body.get("usage") if isinstance(body, dict) else None
        if isinstance(usage, dict):
            seconds = usage.get("seconds")
            if isinstance(seconds, (int, float)):
                result["duration_ms"] = int(round(seconds * 1000))
        return result
