"""MiniMax T2A v2 synthesis for the StackChan auto-voice loop.

Uses the existing MiniMax key in ``tools/voice-terminal/secrets/minimax.env``
and the voice the user selected for 角色B:
``Chinese (Mandarin)_Reliable_Executive`` with ``speech-2.8-turbo``.

MiniMax returns PCM as a hex string. We request 24 kHz mono PCM and resample
it to the device's 16 kHz rate before handing it to the gateway /pcm endpoint.
"""

from __future__ import annotations

import os
from pathlib import Path

from stackchan_mcp.tts.audio_utils import DEVICE_SAMPLE_RATE, resample_pcm16_linear

DEFAULT_URL = "https://api.minimaxi.com/v1/t2a_v2"
DEFAULT_MODEL = "speech-2.8-turbo"
DEFAULT_VOICE = "Chinese (Mandarin)_Reliable_Executive"
DEFAULT_KEY_FILE = "/root/workspace/tools/voice-terminal/secrets/minimax.env"
SOURCE_SAMPLE_RATE = 24000


def _read_api_key() -> str:
    key = (
        os.getenv("STACKCHAN_MINIMAX_API_KEY")
        or os.getenv("MINIMAX_API_KEY")
        or ""
    ).strip()
    if key:
        return key

    path = Path(
        os.getenv("STACKCHAN_MINIMAX_KEY_FILE", DEFAULT_KEY_FILE)
    )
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
        if line.startswith("MINIMAX_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


async def synthesize_minimax(
    text: str,
    *,
    voice_id: str | None = None,
    model: str | None = None,
    speed: float = 1.0,
) -> bytes:
    """Synthesize ``text`` and return 16 kHz mono signed-16-bit PCM."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("MiniMax TTS: text is required")
    api_key = _read_api_key()
    if not api_key:
        raise RuntimeError("MiniMax TTS: missing MiniMax API key")

    url = (
        os.getenv("STACKCHAN_MINIMAX_URL", "").strip()
        or DEFAULT_URL
    )
    model_name = (
        model
        or os.getenv("STACKCHAN_MINIMAX_MODEL", "").strip()
        or DEFAULT_MODEL
    )
    voice = (
        voice_id
        or os.getenv("STACKCHAN_MINIMAX_VOICE", "").strip()
        or DEFAULT_VOICE
    )

    payload = {
        "model": model_name,
        "text": text,
        "stream": False,
        "voice_setting": {
            "voice_id": voice,
            "speed": speed,
            "vol": 1,
            "pitch": 0,
        },
        "audio_setting": {
            "sample_rate": SOURCE_SAMPLE_RATE,
            "bitrate": 128000,
            "format": "pcm",
            "channel": 1,
        },
        "output_format": "hex",
    }

    try:
        import httpx
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("MiniMax TTS requires httpx") from exc

    try:
        timeout = float(os.getenv("STACKCHAN_MINIMAX_TIMEOUT", "90"))
    except ValueError:
        timeout = 90.0

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except Exception as exc:
        raise RuntimeError(f"MiniMax TTS request failed: {exc}") from exc

    if response.status_code != 200:
        raise RuntimeError(
            f"MiniMax TTS failed (HTTP {response.status_code}): "
            f"{response.text[:200]}"
        )
    try:
        body = response.json()
    except Exception as exc:
        raise RuntimeError("MiniMax TTS returned invalid JSON") from exc
    if not isinstance(body, dict):
        raise RuntimeError("MiniMax TTS returned an unexpected response")

    base_resp = body.get("base_resp") or {}
    status_code = base_resp.get("status_code", 0)
    if status_code not in (0, None):
        raise RuntimeError(
            "MiniMax TTS error: "
            f"{status_code} {base_resp.get('status_msg', '')}".strip()
        )

    data = body.get("data") or {}
    audio_hex = data.get("audio") if isinstance(data, dict) else None
    if not isinstance(audio_hex, str) or not audio_hex:
        raise RuntimeError("MiniMax TTS returned no audio")
    try:
        pcm = bytes.fromhex(audio_hex)
    except ValueError as exc:
        raise RuntimeError("MiniMax TTS returned non-hex audio") from exc
    if len(pcm) < 2:
        raise RuntimeError("MiniMax TTS returned empty PCM")
    return resample_pcm16_linear(pcm, SOURCE_SAMPLE_RATE, DEVICE_SAMPLE_RATE)
