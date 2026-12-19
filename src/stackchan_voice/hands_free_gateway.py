"""Server-driven, VAD-terminated microphone capture for hands-free chat.

This module is loaded by the StackChan gateway's capture HTTP server. It lets
the local auto-voice service open the robot microphone without a screen tap,
wait for speech, stop after trailing silence, and receive the captured PCM.
The DSH session / model / TTS work remains in auto_voice.py.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import sys
import time
from array import array
from collections import deque
from pathlib import Path
from typing import Any

from aiohttp import web

from stackchan_mcp.audio_stream import (
    capture_lock,
    consume_recording_interrupt,
    is_recording,
    start_recording,
    stop_recording_if_owner,
)
from stackchan_mcp.stt.audio_utils import (
    DEVICE_FRAME_DURATION_MS,
    StreamingOpusDecoder,
)
from stackchan_mcp.wifi_power_save import (
    acquire_wifi_power_save,
    release_wifi_power_save,
)

logger = logging.getLogger(__name__)

LOG_FILE = Path(
    os.getenv(
        "STACKCHAN_HANDS_FREE_LOG",
        "/root/workspace/tools/stackchan-mcp/logs/hands-free-gateway.log",
    )
)
DEFAULT_WAIT_MS = 12000
DEFAULT_MAX_SPEECH_MS = 15000
DEFAULT_SILENCE_MS = 900
DEFAULT_RMS_THRESHOLD = 1200.0
DEFAULT_VOICED_RMS_THRESHOLD = 500.0
DEFAULT_MIN_VOICED_MS = 700
DEFAULT_ONSET_FRAMES = 3
DEFAULT_PRE_ROLL_FRAMES = 5
DEFAULT_STALL_SECONDS = 2.0
DEFAULT_TUNING_FILE = "/root/workspace/tools/stackchan-mcp/hands_free_tuning.json"
OWNER = "hands_free"
DEVICE_LISTEN_TIMEOUT_S = 30.0
DEVICE_LISTEN_TIMEOUT_MARGIN_S = 2.0
DEVICE_STOP_ECHO_MAX_FRAMES = 2
DEVICE_LISTEN_STALE_S = 6.0
_device_listening_since: float | None = None
_device_listening_session: str | None = None
_device_listening_last_attempt: float = 0.0
_wifi_hold_lease: bool = False
_wifi_hold_inflight: bool = False


def wifi_hold_covers_audio() -> bool:
    """True while the whole-session Wi-Fi power-save hold is active/pending."""
    return _wifi_hold_lease or _wifi_hold_inflight


def mark_hands_free_stopped() -> None:
    """Forget the device listening clock when hands-free is stopped externally."""
    global _device_listening_since, _device_listening_session
    _device_listening_since = None
    _device_listening_session = None


def _device_stop_is_takeover(
    *,
    frames: int,
    listening_since: float | None,
    now: float,
) -> bool:
    """Whether an inbound device listen.stop is a real screen-tap takeover.

    Two device-originated stops look exactly like a tap on the wire and must
    not end hands-free listening:

    * the firmware echoes the server-driven ``listen.stop`` we send at the
      end of a capture; the echo often lands ~50ms later, in the next
      capture (which has no audio frames yet);
    * the StackChan firmware stops listening by itself after 30 seconds in
      ``kDeviceStateListening`` (``PollTouchpad`` -> ``StopListening`` ->
      ``SendStopListening``).

    A real tap happens while the microphone is actually streaming frames, so
    require a few frames and guard against the 30s firmware timeout.
    """
    if frames < DEVICE_STOP_ECHO_MAX_FRAMES:
        return False
    if (
        listening_since is not None
        and now - listening_since
        >= DEVICE_LISTEN_TIMEOUT_S - DEVICE_LISTEN_TIMEOUT_MARGIN_S
    ):
        return False
    return True


def _log(event: str, **fields: Any) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": time.time(), "event": event, **fields}
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _override_int(body: dict[str, Any], key: str, env_name: str, default: int, low: int, high: int) -> int:
    if key in body:
        try:
            return max(low, min(high, int(body[key])))
        except (TypeError, ValueError):
            pass
    return _env_int(env_name, default, low, high)


def _override_float(body: dict[str, Any], key: str, env_name: str, default: float, low: float, high: float) -> float:
    if key in body:
        try:
            return max(low, min(high, float(body[key])))
        except (TypeError, ValueError):
            pass
    return _env_float(env_name, default, low, high)


def _load_tuning() -> dict[str, Any]:
    """Optional local tuning file, read per listen request (no restart needed)."""
    path = Path(
        os.getenv("STACKCHAN_HANDS_FREE_TUNING_FILE", DEFAULT_TUNING_FILE)
    )
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _setting(
    body: dict[str, Any],
    tuning: dict[str, Any],
    key: str,
    env_name: str,
    default: float | int,
    low: float | int,
    high: float | int,
    kind: str,
) -> float | int:
    for source in (body, tuning):
        if not isinstance(source, dict) or key not in source:
            continue
        try:
            value = float(source[key])
            if kind == "int":
                value = int(value)
            return max(low, min(high, value))
        except (TypeError, ValueError):
            pass
    if kind == "int":
        return _env_int(env_name, int(default), int(low), int(high))
    return _env_float(env_name, float(default), float(low), float(high))


def _resolve_rms_threshold(
    body: dict[str, Any], tuning: dict[str, Any]
) -> float:
    value = _setting(
        body,
        tuning,
        "rms_threshold",
        "STACKCHAN_HANDS_FREE_RMS_THRESHOLD",
        DEFAULT_RMS_THRESHOLD,
        200.0,
        5000.0,
        "float",
    )
    if "rms_threshold" not in body and "rms_threshold" not in tuning:
        value = max(DEFAULT_RMS_THRESHOLD, float(value))
    return float(value)


def _rms_int16(pcm: bytes) -> float:
    if len(pcm) < 2:
        return 0.0
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0.0
    return math.sqrt(sum(float(s) * float(s) for s in samples) / len(samples))


class _Vad:
    def __init__(
        self,
        *,
        rms_threshold: float,
        voiced_threshold: float,
        silence_ms: int,
        max_speech_ms: int,
        pre_roll_frames: int,
        min_voiced_ms: int,
        onset_frames: int,
    ) -> None:
        self.decoder = StreamingOpusDecoder()
        self.done = asyncio.Event()
        self.rms_threshold = rms_threshold
        self.voiced_threshold = voiced_threshold
        self.silence_limit_ms = silence_ms
        self.max_speech_ms = max_speech_ms
        self.min_voiced_ms = min_voiced_ms
        self.onset_frames = max(1, onset_frames)
        self.pre_roll = deque(maxlen=max(0, pre_roll_frames))
        self.pcm = bytearray()
        self.speech_started = False
        self.accepted = False
        self.on_count = 0
        self.voiced_ms = 0
        self.speech_ms = 0
        self.silence_ms = 0
        self.frames = 0
        self.rms_max = 0.0
        self.stop_reason: str | None = None
        self.interrupted = False
        self.noise_reset_count = 0
        self.last_frame_at = time.monotonic()

    def _finish(self, reason: str) -> None:
        if self.done.is_set():
            return
        if reason in ("silence", "max-speech") and self.voiced_ms < self.min_voiced_ms:
            reason = "too-short"
        self.stop_reason = reason
        self.accepted = reason in ("silence", "max-speech")
        self.done.set()
        _log(
            "speech-end",
            reason=reason,
            speech_ms=self.speech_ms,
            voiced_ms=self.voiced_ms,
            min_voiced_ms=self.min_voiced_ms,
            frames=self.frames,
            rms_max=round(self.rms_max, 1),
            noise_resets=self.noise_reset_count,
        )

    def _reset_speech(self) -> None:
        """Drop a short noise burst but keep the same listen request open."""
        self.noise_reset_count += 1
        _log(
            "noise-reset",
            voiced_ms=self.voiced_ms,
            frames=self.frames,
            rms_max=round(self.rms_max, 1),
            noise_resets=self.noise_reset_count,
        )
        self.speech_started = False
        self.accepted = False
        self.on_count = 0
        self.voiced_ms = 0
        self.speech_ms = 0
        self.silence_ms = 0
        self.pcm.clear()
        self.pre_roll.clear()
        self.rms_max = 0.0

    def on_frame(self, frame: bytes) -> None:
        try:
            pcm = self.decoder.decode_frame(frame)
        except Exception as exc:
            logger.warning("hands-free Opus decode failed: %s", exc)
            return
        if not pcm:
            return
        rms = _rms_int16(pcm)
        self.frames += 1
        self.last_frame_at = time.monotonic()
        self.rms_max = max(self.rms_max, rms)
        if not self.speech_started:
            if rms >= self.rms_threshold:
                self.on_count += 1
                self.pre_roll.append(pcm)
                if self.on_count >= self.onset_frames:
                    self.speech_started = True
                    self.voiced_ms = self.on_count * DEVICE_FRAME_DURATION_MS
                    self.on_count = 0
                    self.silence_ms = 0
                    self.pcm.extend(b"".join(self.pre_roll))
                    self.speech_ms = len(self.pre_roll) * DEVICE_FRAME_DURATION_MS
                    _log(
                        "speech-start",
                        rms=round(rms, 1),
                        threshold=round(self.rms_threshold, 1),
                        voiced_threshold=round(self.voiced_threshold, 1),
                        onset_frames=self.onset_frames,
                        frames=self.frames,
                    )
            else:
                self.on_count = 0
                self.pre_roll.append(pcm)
            return

        self.pcm.extend(pcm)
        self.speech_ms += DEVICE_FRAME_DURATION_MS
        if rms >= self.voiced_threshold:
            self.voiced_ms += DEVICE_FRAME_DURATION_MS
            self.silence_ms = 0
        else:
            self.silence_ms += DEVICE_FRAME_DURATION_MS
            if self.silence_ms >= self.silence_limit_ms:
                if self.voiced_ms < self.min_voiced_ms:
                    self._reset_speech()
                    return
                self._finish("silence")
        if self.speech_ms >= self.max_speech_ms:
            self._finish("max-speech")


async def _listen_until_silence(
    gateway: Any,
    *,
    wait_ms: int,
    max_speech_ms: int,
    silence_ms: int,
    rms_threshold: float,
    voiced_threshold: float,
    pre_roll_frames: int,
    min_voiced_ms: int,
    onset_frames: int,
    stall_seconds: float,
) -> dict[str, Any]:
    global _device_listening_since, _device_listening_session
    global _device_listening_last_attempt
    esp32 = getattr(gateway, "esp32", None)
    if esp32 is None:
        raise RuntimeError("gateway has no ESP32 manager")
    if is_recording():
        raise RuntimeError("microphone busy: another recording slot is active")
    connection = getattr(esp32, "connection", None)
    if connection is None:
        raise RuntimeError("No ESP32 device connected")
    session_id = getattr(connection, "session_id", "")
    lock_getter = getattr(esp32, "listen_lock_for", None)
    listen_lock = (
        lock_getter(None)
        if callable(lock_getter)
        else getattr(esp32, "listen_lock", None)
    )
    if listen_lock is None:
        listen_lock = asyncio.Lock()

    async with listen_lock, capture_lock():
        if is_recording():
            raise RuntimeError("microphone busy: another recording slot is active")
        vad = _Vad(
            rms_threshold=rms_threshold,
            voiced_threshold=voiced_threshold,
            silence_ms=silence_ms,
            max_speech_ms=max_speech_ms,
            pre_roll_frames=pre_roll_frames,
            min_voiced_ms=min_voiced_ms,
            onset_frames=onset_frames,
        )
        _log(
            "capture-start",
            rms_threshold=round(rms_threshold, 1),
            voiced_threshold=round(voiced_threshold, 1),
            onset_frames=onset_frames,
            min_voiced_ms=min_voiced_ms,
            stall_s=stall_seconds,
        )
        start_recording(
            session_id,
            owner=OWNER,
            frame_hook=vad.on_frame,
            buffer_frames=False,
        )
        listen_started = False
        wifi_ps_leased = False
        loop = asyncio.get_running_loop()
        try:
            if hasattr(esp32, "call_tool") and not wifi_hold_covers_audio():
                try:
                    ps = await acquire_wifi_power_save(esp32)
                    wifi_ps_leased = True
                    _log(
                        "wifi-ps-acquire",
                        ok=ps.get("ok"),
                        previous=ps.get("previous"),
                        current=ps.get("current"),
                    )
                except Exception as exc:
                    _log("wifi-ps-acquire-error", error=str(exc))
            started_at = loop.time()
            await esp32.send_listen_state("start", mode="manual")
            listen_started = True
            if (
                _device_listening_since is None
                or _device_listening_session != session_id
                or started_at - _device_listening_last_attempt
                > DEVICE_LISTEN_STALE_S
            ):
                _device_listening_since = started_at
                _device_listening_session = session_id
            _device_listening_last_attempt = started_at
            await asyncio.sleep(0.05)
            while not vad.done.is_set():
                now = loop.time()
                if consume_recording_interrupt(OWNER):
                    if _device_stop_is_takeover(
                        frames=vad.frames,
                        listening_since=_device_listening_since,
                        now=now,
                    ):
                        vad.stop_reason = "device-stop"
                        vad.interrupted = True
                        _device_listening_since = None
                        _device_listening_session = None
                        break
                    timed_out = (
                        _device_listening_since is not None
                        and now - _device_listening_since
                        >= DEVICE_LISTEN_TIMEOUT_S
                        - DEVICE_LISTEN_TIMEOUT_MARGIN_S
                    )
                    if timed_out:
                        # The firmware's 30s listening timeout leaves it idle.
                        _device_listening_since = None
                        _device_listening_session = None
                    _log(
                        "device-stop-ignored",
                        frames=vad.frames,
                        elapsed_ms=round((now - started_at) * 1000),
                        reason="firmware-timeout" if timed_out else "echo",
                    )
                if time.monotonic() - vad.last_frame_at >= stall_seconds:
                    vad.stop_reason = "stalled"
                    break
                if not vad.speech_started and (now - started_at) * 1000 >= wait_ms:
                    vad.stop_reason = "no-speech"
                    break
                if vad.speech_started and vad.speech_ms >= max_speech_ms:
                    vad._finish("max-speech")
                    break
                try:
                    await asyncio.wait_for(vad.done.wait(), timeout=0.15)
                except asyncio.TimeoutError:
                    pass
            speech = bool(
                vad.speech_started
                and vad.pcm
                and vad.accepted
                and not vad.interrupted
            )
            _log(
                "capture-done",
                speech=speech,
                reason=vad.stop_reason,
                speech_ms=vad.speech_ms,
                voiced_ms=vad.voiced_ms,
                min_voiced_ms=min_voiced_ms,
                frames=vad.frames,
                rms_max=round(vad.rms_max, 1),
                threshold=round(rms_threshold, 1),
                voiced_threshold=round(voiced_threshold, 1),
                noise_resets=vad.noise_reset_count,
                interrupted=vad.interrupted,
            )
            result: dict[str, Any] = {
                "ok": True,
                "speech": speech,
                "duration_ms": vad.speech_ms,
                "reason": vad.stop_reason,
                "frames": vad.frames,
                "rms_max": round(vad.rms_max, 1),
                "interrupted": bool(vad.interrupted),
                "noise_resets": vad.noise_reset_count,
            }
            if speech:
                result["pcm"] = base64.b64encode(bytes(vad.pcm)).decode("ascii")
            return result
        finally:
            if listen_started:
                if vad.stop_reason == "stalled":
                    # Keep the device in listening across a missing-audio
                    # stall. Sending stop here flips the firmware to Idle and
                    # a delayed stop echo can then be mistaken for a tap;
                    # leaving it listening lets the retry start streaming as
                    # soon as the audio pipeline recovers.
                    _log("listen-stop-skipped", reason="stalled")
                else:
                    try:
                        await asyncio.shield(esp32.send_listen_state("stop"))
                        _device_listening_since = None
                        _device_listening_session = None
                    except Exception as exc:
                        logger.warning("hands-free listen.stop failed: %s", exc)
                        _log("listen-stop-failed", error=str(exc))
            stop_recording_if_owner(OWNER)
            if wifi_ps_leased:
                try:
                    result = await release_wifi_power_save(
                        esp32, restore_mode="max_modem"
                    )
                    _log(
                        "wifi-ps-release",
                        ok=result.get("ok"),
                        current=result.get("current"),
                    )
                except Exception as exc:
                    _log("wifi-ps-release-error", error=str(exc))


async def handle_hands_free_listen(request: web.Request) -> web.Response:
    from stackchan_mcp.capture_server import (
        GATEWAY_KEY,
        PCM_TOKEN_KEY,
        _is_authorized,
    )

    expected = request.app[PCM_TOKEN_KEY]
    if expected and not _is_authorized(
        request.headers.get("Authorization", ""), expected
    ):
        logger.warning("hands-free listen auth rejected")
        return web.json_response({"error": "Unauthorized"}, status=401)
    gateway = request.app.get(GATEWAY_KEY)
    if gateway is None:
        return web.json_response(
            {"ok": False, "error": "gateway is not ready"}, status=503
        )

    body: dict[str, Any] = {}
    if request.can_read_body:
        try:
            raw = await request.read()
            if raw:
                value = json.loads(raw)
                if isinstance(value, dict):
                    body = value
        except Exception:
            body = {}

    tuning = _load_tuning()
    wait_ms = _setting(body, tuning, "wait_ms", "STACKCHAN_HANDS_FREE_WAIT_MS", DEFAULT_WAIT_MS, 1000, 60000, "int")
    max_speech_ms = _setting(body, tuning, "max_speech_ms", "STACKCHAN_HANDS_FREE_MAX_MS", DEFAULT_MAX_SPEECH_MS, 2000, 60000, "int")
    silence_ms = _setting(body, tuning, "silence_ms", "STACKCHAN_HANDS_FREE_SILENCE_MS", DEFAULT_SILENCE_MS, 300, 3000, "int")
    # The onset threshold is the high bar for starting a capture. A tuning
    # file or request body may set it lower; the old env value 350 alone is
    # treated as too low and raised to the safe default.
    rms_threshold = _resolve_rms_threshold(body, tuning)
    voiced_threshold = _setting(
        body,
        tuning,
        "voiced_rms_threshold",
        "STACKCHAN_HANDS_FREE_VOICED_RMS_THRESHOLD",
        DEFAULT_VOICED_RMS_THRESHOLD,
        50.0,
        5000.0,
        "float",
    )
    min_voiced_ms = _setting(
        body,
        tuning,
        "min_voiced_ms",
        "STACKCHAN_HANDS_FREE_MIN_VOICED_MS",
        DEFAULT_MIN_VOICED_MS,
        120,
        5000,
        "int",
    )
    onset_frames = _setting(
        body,
        tuning,
        "onset_frames",
        "STACKCHAN_HANDS_FREE_ONSET_FRAMES",
        DEFAULT_ONSET_FRAMES,
        1,
        10,
        "int",
    )
    pre_roll_frames = _setting(
        body,
        tuning,
        "pre_roll_frames",
        "STACKCHAN_HANDS_FREE_PRE_ROLL_FRAMES",
        DEFAULT_PRE_ROLL_FRAMES,
        0,
        20,
        "int",
    )
    stall_seconds = _setting(
        body,
        tuning,
        "stall_s",
        "STACKCHAN_HANDS_FREE_STALL_S",
        DEFAULT_STALL_SECONDS,
        0.5,
        10.0,
        "float",
    )

    try:
        result = await _listen_until_silence(
            gateway,
            wait_ms=wait_ms,
            max_speech_ms=max_speech_ms,
            silence_ms=silence_ms,
            rms_threshold=rms_threshold,
            voiced_threshold=voiced_threshold,
            pre_roll_frames=pre_roll_frames,
            min_voiced_ms=min_voiced_ms,
            onset_frames=onset_frames,
            stall_seconds=stall_seconds,
        )
    except RuntimeError as exc:
        status = 409 if "busy" in str(exc).lower() else 503
        _log("listen-error", error=str(exc))
        return web.json_response({"ok": False, "error": str(exc)}, status=status)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("hands-free listen failed")
        _log("listen-failed", error=str(exc))
        return web.json_response(
            {"ok": False, "error": str(exc)}, status=500
        )
    return web.json_response(result)


async def handle_hands_free_wifi_hold(request: web.Request) -> web.Response:
    """Keep Wi-Fi power-save off for the whole hands-free session."""
    from stackchan_mcp.capture_server import (
        GATEWAY_KEY,
        PCM_TOKEN_KEY,
        _is_authorized,
    )

    global _wifi_hold_lease, _wifi_hold_inflight
    expected = request.app[PCM_TOKEN_KEY]
    if expected and not _is_authorized(
        request.headers.get("Authorization", ""), expected
    ):
        return web.json_response({"error": "Unauthorized"}, status=401)
    gateway = request.app.get(GATEWAY_KEY)
    if gateway is None:
        return web.json_response(
            {"ok": False, "error": "gateway is not ready"}, status=503
        )
    esp32 = getattr(gateway, "esp32", None)
    if esp32 is None or not hasattr(esp32, "call_tool"):
        return web.json_response(
            {"ok": False, "error": "device does not expose wifi power-save"}
        )

    body: dict[str, Any] = {}
    try:
        if request.can_read_body:
            raw = await request.read()
            if raw:
                value = json.loads(raw)
                if isinstance(value, dict):
                    body = value
    except Exception:
        body = {}
    hold = bool(body.get("hold", True))
    try:
        if hold:
            if _wifi_hold_lease:
                return web.json_response({"ok": True, "held": True})
            _wifi_hold_inflight = True
            try:
                result = await acquire_wifi_power_save(esp32)
            finally:
                _wifi_hold_inflight = False
            _wifi_hold_lease = True
            _log("wifi-ps-hold", ok=result.get("ok"),
                 previous=result.get("previous"),
                 current=result.get("current"))
            return web.json_response({"ok": True, "held": True, "result": result})
        if not _wifi_hold_lease:
            return web.json_response({"ok": True, "held": False})
        result = await release_wifi_power_save(
            esp32, restore_mode="max_modem"
        )
        _wifi_hold_lease = False
        _log("wifi-ps-hold-release", ok=result.get("ok"),
             current=result.get("current"))
        return web.json_response({"ok": True, "held": False, "result": result})
    except Exception as exc:
        return web.json_response(
            {"ok": False, "error": str(exc)}, status=500
        )
