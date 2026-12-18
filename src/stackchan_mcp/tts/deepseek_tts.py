"""DeepSeek cloud text-to-speech engine (POST /v1/tools/tts).

The DSH App uses the same DeepSeek TTS endpoint for its read-aloud /
voice-call output. The API streams 24 kHz mono signed-16-bit PCM; the
StackChan device expects 16 kHz mono PCM, so the result is resampled.
"""

from __future__ import annotations

import os
from typing import Any

from .audio_utils import DEVICE_SAMPLE_RATE, resample_pcm16_linear
from .base import TTSEngine

DEFAULT_URL = "https://api.deepseek.com/v1/tools/tts"
SOURCE_SAMPLE_RATE = 24000
VOICES = ("stella", "tide")


class DeepSeekTTSEngine(TTSEngine):
    name = "deepseek-tts"

    def __init__(self) -> None:
        self._url = (
            os.getenv("STACKCHAN_DEEPSEEK_TTS_URL", DEFAULT_URL).strip()
            or DEFAULT_URL
        )

    @staticmethod
    def _api_key() -> str:
        return (
            os.getenv("STACKCHAN_DEEPSEEK_API_KEY")
            or os.getenv("DEEPSEEK_API_KEY")
            or ""
        ).strip()

    async def synthesize(self, text: str, **opts: Any) -> bytes:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("DeepSeek TTS: text is required")
        api_key = self._api_key()
        if not api_key:
            raise RuntimeError(
                "DeepSeek TTS: missing STACKCHAN_DEEPSEEK_API_KEY / DEEPSEEK_API_KEY"
            )

        voice = opts.get("speaker_name")
        if not isinstance(voice, str) or not voice.strip():
            voice = os.getenv("STACKCHAN_DEEPSEEK_TTS_VOICE", "stella")
        voice = voice.strip().lower()
        if voice not in VOICES:
            raise ValueError(
                f"DeepSeek TTS: voice must be one of {VOICES}, got {voice!r}"
            )

        try:
            timeout = float(os.getenv("STACKCHAN_DEEPSEEK_TTS_TIMEOUT", "30"))
        except ValueError:
            timeout = 30.0
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "DeepSeek TTS requires httpx (pip install stackchan-mcp[tts])"
            ) from exc

        payload = {
            "text": text,
            "voice_id": voice,
            "format": "pcm",
            "filter_markdown": False,
        }
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                response = await client.post(
                    self._url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=payload,
                )
        except Exception as exc:
            raise RuntimeError(f"DeepSeek TTS request failed: {exc}") from exc

        if response.status_code != 200:
            message = ""
            try:
                body = response.json()
                if isinstance(body, dict):
                    err = body.get("error")
                    if isinstance(err, dict):
                        message = str(err.get("message") or "")
            except Exception:
                pass
            message = message[:200]
            suffix = f": {message}" if message else ""
            raise RuntimeError(
                f"DeepSeek TTS failed (HTTP {response.status_code}){suffix}"
            )

        content_type = response.headers.get("content-type", "")
        if "json" in content_type.lower():
            message = ""
            try:
                body = response.json()
                if isinstance(body, dict):
                    err = body.get("error")
                    if isinstance(err, dict):
                        message = str(err.get("message") or "")
            except Exception:
                pass
            raise RuntimeError(
                f"DeepSeek TTS returned an error report: {message[:200]}"
            )
        pcm = response.content
        if not pcm:
            raise RuntimeError("DeepSeek TTS returned no audio")
        return resample_pcm16_linear(pcm, SOURCE_SAMPLE_RATE, DEVICE_SAMPLE_RATE)
