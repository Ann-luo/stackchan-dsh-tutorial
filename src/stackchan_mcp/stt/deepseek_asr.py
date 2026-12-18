"""DeepSeek cloud speech-to-text engine (POST /v1/tools/asr).

The DSH App uses the same DeepSeek ASR endpoint for its cloud voice input.
It accepts one canonical WAV file in multipart field ``file`` and returns
``{"text": "...", "duration_ms": ...}``. Billing is by audio duration.
"""

from __future__ import annotations

import io
import os
import wave
from typing import Any

from .base import STTEngine

DEFAULT_URL = "https://api.deepseek.com/v1/tools/asr"
MAX_SECONDS = 120
MAX_PCM_BYTES = MAX_SECONDS * 16000 * 2


class DeepSeekASREngine(STTEngine):
    name = "deepseek-asr"

    def __init__(self) -> None:
        self._url = os.getenv("STACKCHAN_DEEPSEEK_ASR_URL", DEFAULT_URL).strip() or DEFAULT_URL

    @staticmethod
    def _api_key() -> str:
        return (
            os.getenv("STACKCHAN_DEEPSEEK_API_KEY")
            or os.getenv("DEEPSEEK_API_KEY")
            or ""
        ).strip()

    async def transcribe(self, pcm: bytes, **opts: Any) -> dict[str, Any]:
        if not pcm:
            raise ValueError("DeepSeek ASR: empty audio")
        if len(pcm) > MAX_PCM_BYTES:
            raise ValueError(
                f"DeepSeek ASR: audio longer than {MAX_SECONDS} seconds"
            )
        api_key = self._api_key()
        if not api_key:
            raise RuntimeError(
                "DeepSeek ASR: missing STACKCHAN_DEEPSEEK_API_KEY / DEEPSEEK_API_KEY"
            )

        # The orchestrator hands us 16 kHz mono signed-16 LE PCM.
        wav = io.BytesIO()
        with wave.open(wav, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(pcm)
        wav_bytes = wav.getvalue()

        try:
            timeout = float(os.getenv("STACKCHAN_DEEPSEEK_ASR_TIMEOUT", "30"))
        except ValueError:
            timeout = 30.0
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "DeepSeek ASR requires httpx (pip install stackchan-mcp[stt])"
            ) from exc

        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                response = await client.post(
                    self._url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    files={
                        "file": ("recording.wav", wav_bytes, "audio/wav"),
                    },
                )
        except Exception as exc:
            raise RuntimeError(f"DeepSeek ASR request failed: {exc}") from exc

        if response.status_code != 200:
            message = ""
            try:
                payload = response.json()
                if isinstance(payload, dict):
                    err = payload.get("error")
                    if isinstance(err, dict):
                        message = str(err.get("message") or "")
            except Exception:
                pass
            message = message[:200]
            suffix = f": {message}" if message else ""
            raise RuntimeError(
                f"DeepSeek ASR failed (HTTP {response.status_code}){suffix}"
            )
        try:
            payload = response.json()
        except Exception as exc:
            raise RuntimeError("DeepSeek ASR returned invalid JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
            raise RuntimeError("DeepSeek ASR response is missing text")
        result: dict[str, Any] = {
            "text": payload["text"],
            "language": "auto",
        }
        duration_ms = payload.get("duration_ms")
        if isinstance(duration_ms, (int, float)):
            result["duration_ms"] = duration_ms
        return result
