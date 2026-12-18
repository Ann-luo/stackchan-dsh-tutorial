"""Bailian/Qwen TTS synthesis for the StackChan auto-voice loop.

Uses the existing Bailian key from
``tools/voice-terminal/secrets/dashscope.env`` and the voice selected for 角色C:
``Ethan`` with ``qwen3-tts-flash``.

The DashScope streaming endpoint returns SSE events containing base64 PCM at
24 kHz mono. We collect the chunks, strip an optional RIFF header and resample
to the robot's 16 kHz rate.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from stackchan_mcp.tts.audio_utils import DEVICE_SAMPLE_RATE, resample_pcm16_linear

DEFAULT_MODEL = "qwen3-tts-flash"
DEFAULT_VOICE = "Ethan"
DEFAULT_KEY_FILE = "/root/workspace/tools/voice-terminal/secrets/dashscope.env"
DEFAULT_CONFIG_FILE = "/root/workspace/tools/voice-terminal/config.json"
DEFAULT_PUBLIC_HOST = "dashscope.aliyuncs.com"
GENERATION_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
SOURCE_SAMPLE_RATE = 24000


def _read_api_key() -> str:
    key = (
        os.getenv("STACKCHAN_QWEN_API_KEY")
        or os.getenv("DASHSCOPE_API_KEY")
        or ""
    ).strip()
    if key:
        return key
    path = Path(os.getenv("STACKCHAN_QWEN_KEY_FILE", DEFAULT_KEY_FILE))
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("DASHSCOPE_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _api_host() -> str:
    host = os.getenv("STACKCHAN_QWEN_HOST", "").strip()
    if host:
        return host
    try:
        cfg = json.loads(
            Path(
                os.getenv("STACKCHAN_QWEN_CONFIG", DEFAULT_CONFIG_FILE)
            ).read_text(encoding="utf-8")
        )
        custom = cfg.get("dashscopeHost") if isinstance(cfg, dict) else None
        if isinstance(custom, str) and custom.strip():
            return custom.strip()
    except Exception:
        pass
    return DEFAULT_PUBLIC_HOST


async def synthesize_qwen(
    text: str,
    *,
    voice: str | None = None,
    model: str | None = None,
) -> bytes:
    """Synthesize ``text`` and return 16 kHz mono signed-16-bit PCM."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Qwen TTS: text is required")
    api_key = _read_api_key()
    if not api_key:
        raise RuntimeError("Qwen TTS: missing Bailian API key")

    host = _api_host()
    url = f"https://{host}{GENERATION_PATH}"
    model_name = (
        model
        or os.getenv("STACKCHAN_QWEN_MODEL", "").strip()
        or DEFAULT_MODEL
    )
    voice_name = (
        voice
        or os.getenv("STACKCHAN_QWEN_VOICE", "").strip()
        or DEFAULT_VOICE
    )
    payload = {
        "model": model_name,
        "input": {
            "text": text,
            "voice": voice_name,
            "language_type": "Chinese",
        },
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-DashScope-SSE": "enable",
    }

    try:
        import httpx
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Qwen TTS requires httpx") from exc
    try:
        timeout = float(os.getenv("STACKCHAN_QWEN_TIMEOUT", "90"))
    except ValueError:
        timeout = 90.0

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, headers=headers, json=payload)
    except Exception as exc:
        raise RuntimeError(f"Qwen TTS request failed: {exc}") from exc
    if response.status_code != 200:
        raise RuntimeError(
            f"Qwen TTS failed (HTTP {response.status_code}): "
            f"{response.text[:200]}"
        )

    chunks: list[bytes] = []
    header_checked = False
    for line in response.text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:].strip())
        except Exception:
            continue
        output = event.get("output") if isinstance(event, dict) else None
        audio = output.get("audio") if isinstance(output, dict) else None
        encoded = audio.get("data") if isinstance(audio, dict) else None
        if not isinstance(encoded, str) or not encoded:
            continue
        try:
            chunk = base64.b64decode(encoded)
        except Exception:
            continue
        if not header_checked:
            header_checked = True
            if chunk[:4] == b"RIFF":
                chunk = chunk[44:]
        if chunk:
            chunks.append(chunk)

    pcm = b"".join(chunks)
    if len(pcm) < 2:
        raise RuntimeError("Qwen TTS returned no audio")
    return resample_pcm16_linear(pcm, SOURCE_SAMPLE_RATE, DEVICE_SAMPLE_RATE)
