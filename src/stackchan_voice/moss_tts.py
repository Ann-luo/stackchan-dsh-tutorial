"""MOSS TTS synthesis for the StackChan auto-voice loop.

Uses the existing MOSS key in ``tools/voice-terminal/secrets/mosi.env`` and
the voice selected via ``STACKCHAN_MOSS_VOICE`` / ``STACKCHAN_AUTO_MOSS_VOICE``
with ``moss-tts-2.0-flash-preview``. No personal voice ID ships in this repo.

MOSS streams raw 48 kHz stereo signed-16-bit PCM. We collect one utterance,
downmix to mono and resample to the robot's 16 kHz rate.
"""

from __future__ import annotations

import array
import os
import sys
from pathlib import Path

from stackchan_mcp.tts.audio_utils import DEVICE_SAMPLE_RATE, resample_pcm16_linear

DEFAULT_URL = "https://api.mosi.cn/v1/audio/speech"
DEFAULT_MODEL = "moss-tts-2.0-flash-preview"
DEFAULT_VOICE = ""
DEFAULT_KEY_FILE = "/root/workspace/tools/voice-terminal/secrets/mosi.env"
SOURCE_SAMPLE_RATE = 48000


def _read_api_key() -> str:
    key = (
        os.getenv("STACKCHAN_MOSS_API_KEY")
        or os.getenv("MOSI_API_KEY")
        or os.getenv("MOSS_API_KEY")
        or ""
    ).strip()
    if key:
        return key
    path = Path(os.getenv("STACKCHAN_MOSS_KEY_FILE", DEFAULT_KEY_FILE))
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
        for name in ("MOSI_API_KEY", "MOSS_API_KEY"):
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _stereo_to_mono_16k(pcm: bytes) -> bytes:
    usable = len(pcm) - (len(pcm) % 4)
    samples = array.array("h")
    samples.frombytes(pcm[:usable])
    if sys.byteorder != "little":
        samples.byteswap()
    mono = array.array("h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2)))
    if sys.byteorder != "little":
        mono.byteswap()
    return resample_pcm16_linear(
        mono.tobytes(), SOURCE_SAMPLE_RATE, DEVICE_SAMPLE_RATE
    )


async def synthesize_moss(
    text: str,
    *,
    voice_id: str | None = None,
    model: str | None = None,
) -> bytes:
    """Synthesize ``text`` and return 16 kHz mono signed-16-bit PCM."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("MOSS TTS: text is required")
    api_key = _read_api_key()
    if not api_key:
        raise RuntimeError("MOSS TTS: missing MOSS/MOSI API key")

    url = os.getenv("STACKCHAN_MOSS_URL", "").strip() or DEFAULT_URL
    model_name = (
        model
        or os.getenv("STACKCHAN_MOSS_MODEL", "").strip()
        or DEFAULT_MODEL
    )
    voice = (
        voice_id
        or os.getenv("STACKCHAN_MOSS_VOICE", "").strip()
        or DEFAULT_VOICE
    )
    if not voice:
        raise RuntimeError(
            "MOSS TTS: voice_id is not set; set STACKCHAN_AUTO_MOSS_VOICE "
            "or STACKCHAN_MOSS_VOICE to your own MOSS voice ID"
        )
    payload = {
        "model": model_name,
        "input": text,
        "voice_id": voice,
        "stream": True,
        "response_format": "pcm",
        "stream_format": "audio",
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        import httpx
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("MOSS TTS requires httpx") from exc
    try:
        timeout = float(os.getenv("STACKCHAN_MOSS_TIMEOUT", "90"))
    except ValueError:
        timeout = 90.0

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST", url, headers=headers, json=payload
            ) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    raise RuntimeError(
                        f"MOSS TTS failed (HTTP {response.status_code}): "
                        f"{body[:200]!r}"
                    )
                chunks = [chunk async for chunk in response.aiter_bytes()]
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"MOSS TTS request failed: {exc}") from exc

    pcm = b"".join(chunks)
    if len(pcm) < 4:
        raise RuntimeError("MOSS TTS returned no audio")
    return _stereo_to_mono_16k(pcm)
