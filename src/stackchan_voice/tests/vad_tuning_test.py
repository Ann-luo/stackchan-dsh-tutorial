#!/usr/bin/env python3
"""Offline tests for the hands-free VAD tuning and interrupt plumbing."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import hands_free_gateway as gw  # noqa: E402
from stackchan_mcp import audio_stream  # noqa: E402
from stackchan_mcp.esp32_client import device_listen_takeover  # noqa: E402


class FakeDecoder:
    def decode_frame(self, frame):
        return b"\x00\x00" * 960


def build_vad(rms_values: list[float], **overrides):
    values = list(rms_values)

    def next_rms(_pcm):
        return values.pop(0) if values else 0.0

    original = gw._rms_int16
    gw._rms_int16 = next_rms
    params = {
        "rms_threshold": gw.DEFAULT_RMS_THRESHOLD,
        "voiced_threshold": gw.DEFAULT_VOICED_RMS_THRESHOLD,
        "silence_ms": gw.DEFAULT_SILENCE_MS,
        "max_speech_ms": gw.DEFAULT_MAX_SPEECH_MS,
        "pre_roll_frames": gw.DEFAULT_PRE_ROLL_FRAMES,
        "min_voiced_ms": gw.DEFAULT_MIN_VOICED_MS,
        "onset_frames": gw.DEFAULT_ONSET_FRAMES,
    }
    params.update(overrides)
    vad = gw._Vad(**params)
    vad.decoder = FakeDecoder()
    return vad, original


def feed(vad: gw._Vad, count: int) -> None:
    for _ in range(count):
        vad.on_frame(b"frame")


def main() -> int:
    original_log = gw.LOG_FILE
    with tempfile.TemporaryDirectory(prefix="stackchan-vad-test-") as temp:
        gw.LOG_FILE = Path(temp) / "vad.log"
        try:
            return _run()
        finally:
            gw.LOG_FILE = original_log


def _run() -> int:
    passed = 0

    assert gw.DEFAULT_RMS_THRESHOLD >= 1200
    assert 300 <= gw.DEFAULT_VOICED_RMS_THRESHOLD < gw.DEFAULT_RMS_THRESHOLD
    assert gw.DEFAULT_MIN_VOICED_MS >= 600
    assert gw.DEFAULT_ONSET_FRAMES >= 3
    passed += 1

    # Two loud frames never start speech (onset needs three).
    vad, original = build_vad([2000, 2000] + [50] * 30)
    try:
        feed(vad, 2)
        assert not vad.speech_started and not vad.done.is_set()
        feed(vad, 30)
        assert not vad.speech_started and not vad.done.is_set()
    finally:
        gw._rms_int16 = original
    passed += 1

    # A short burst resets inside the same listen request; a later sentence in
    # that same request is still accepted.
    vad, original = build_vad(
        [3000, 3000, 3000]
        + [80] * 15
        + [2000] * 20
        + [50] * 15
    )
    try:
        feed(vad, 3)
        assert vad.speech_started
        feed(vad, 15)
        assert not vad.done.is_set()
        assert not vad.speech_started
        assert vad.noise_reset_count == 1
        assert vad.voiced_ms == 0
        assert vad.accepted is False
        feed(vad, 20)
        assert vad.speech_started and not vad.done.is_set()
        feed(vad, 15)
        assert vad.done.is_set()
        assert vad.stop_reason == "silence"
        assert vad.accepted is True
        assert vad.noise_reset_count == 1
    finally:
        gw._rms_int16 = original
    passed += 1

    # Soft speech (between voiced_threshold and onset threshold) still counts
    # once the capture has started.
    vad, original = build_vad(
        [2000, 2000, 2000] + [700] * 15 + [100] * 15
    )
    try:
        feed(vad, 3)
        assert vad.speech_started
        feed(vad, 15)
        assert not vad.done.is_set()
        assert vad.voiced_ms >= gw.DEFAULT_MIN_VOICED_MS
        feed(vad, 15)
        assert vad.done.is_set()
        assert vad.accepted is True
    finally:
        gw._rms_int16 = original
    passed += 1

    # Quiet background above the sustained threshold but below onset never
    # starts a capture.
    vad, original = build_vad([800] * 50)
    try:
        feed(vad, 50)
        assert not vad.speech_started and not vad.done.is_set()
    finally:
        gw._rms_int16 = original
    passed += 1

    # Repeated short bursts keep resetting without finishing the listen request.
    sequence = ([3000] * 3 + [80] * 15) * 3
    vad, original = build_vad(sequence)
    try:
        for cycle in range(3):
            feed(vad, 3)
            feed(vad, 15)
            assert not vad.done.is_set()
            assert not vad.speech_started
            assert vad.noise_reset_count == cycle + 1
    finally:
        gw._rms_int16 = original
    passed += 1

    # The old config value 350 is clamped; an explicit tuning/body value wins.
    key = "STACKCHAN_HANDS_FREE_RMS_THRESHOLD"
    old = os.environ.get(key)
    os.environ[key] = "350"
    try:
        assert gw._resolve_rms_threshold({}, {}) >= 1200
        assert gw._resolve_rms_threshold({}, {"rms_threshold": 900}) == 900
        assert gw._resolve_rms_threshold({"rms_threshold": 300}, {"rms_threshold": 900}) == 300
    finally:
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old
    passed += 1

    # Device-driven listen can interrupt the hands-free owner.
    audio_stream.request_recording_interrupt("hands_free")
    assert audio_stream.consume_recording_interrupt("hands_free") is True
    assert audio_stream.consume_recording_interrupt("hands_free") is False
    passed += 1

    # Firmware echoes listen.start when the gateway starts capture; only an
    # inbound listen.stop (screen tap while listening) may interrupt hands-free.
    assert device_listen_takeover(
        "start", recording_active=True, owner="hands_free"
    ) is False
    assert device_listen_takeover(
        "stop", recording_active=True, owner="hands_free"
    ) is True
    assert device_listen_takeover(
        "stop", recording_active=True, owner="listen"
    ) is False
    assert device_listen_takeover(
        "stop", recording_active=False, owner=None
    ) is False
    passed += 1

    # Firmware echoes of our own listen.stop (next capture just opened, no
    # frames yet) and the firmware's 30s listening auto-stop are not user
    # takeovers; a real tap while audio frames are streaming still is.
    assert gw._device_stop_is_takeover(
        frames=0, listening_since=None, now=1.0
    ) is False
    assert gw._device_stop_is_takeover(
        frames=1, listening_since=None, now=1.0
    ) is False
    assert gw._device_stop_is_takeover(
        frames=498, listening_since=0.0, now=30.1
    ) is False
    assert gw._device_stop_is_takeover(
        frames=5, listening_since=None, now=1.0
    ) is True
    assert gw._device_stop_is_takeover(
        frames=5, listening_since=0.0, now=2.0
    ) is True
    passed += 1

    # Stopping hands-free externally clears the device listening clock so a
    # later session does not inherit an old 30s timeout deadline.
    saved_since = gw._device_listening_since
    saved_session = gw._device_listening_session
    try:
        gw._device_listening_since = 1.0
        gw._device_listening_session = "test-session"
        gw.mark_hands_free_stopped()
        assert gw._device_listening_since is None
        assert gw._device_listening_session is None
    finally:
        gw._device_listening_since = saved_since
        gw._device_listening_session = saved_session
    passed += 1

    # A missing-audio stall is retryable; only a real device listen.stop
    # (screen tap with streaming frames) ends hands-free. A stall must not
    # send listen.stop, so the firmware can resume streaming into the retry.
    class FakeConnection:
        session_id = "test-session"

    class FakeEsp32:
        def __init__(self):
            self.connection = FakeConnection()
            self.calls = []
            self.frame_hook = None
            self.feed_frames = False

        def listen_lock_for(self, _device_id):
            return asyncio.Lock()

        async def send_listen_state(self, state, mode=None):
            self.calls.append(state)
            if state == "start" and self.feed_frames and self.frame_hook:
                for _ in range(5):
                    self.frame_hook(b"frame")
            return None

    class FakeGateway:
        def __init__(self):
            self.esp32 = FakeEsp32()

    class DummyCaptureLock:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *args):
            return False

    old_is_recording = gw.is_recording
    old_start_recording = gw.start_recording
    old_stop_recording = gw.stop_recording_if_owner
    old_capture_lock = gw.capture_lock
    old_consume = gw.consume_recording_interrupt
    old_decoder = gw.StreamingOpusDecoder
    old_listening_since = gw._device_listening_since
    old_listening_session = gw._device_listening_session
    try:
        gw.StreamingOpusDecoder = FakeDecoder
        gw.is_recording = lambda: False
        holder = {}

        def fake_start_recording(*args, **kwargs):
            holder["hook"] = kwargs.get("frame_hook")
            if "gateway" in holder:
                holder["gateway"].esp32.frame_hook = holder["hook"]

        gw.start_recording = fake_start_recording
        gw.stop_recording_if_owner = lambda *args, **kwargs: None
        gw.capture_lock = lambda: DummyCaptureLock()
        gw.consume_recording_interrupt = lambda owner: False
        gw._device_listening_since = None
        gateway = FakeGateway()
        holder["gateway"] = gateway
        stalled = asyncio.run(
            gw._listen_until_silence(
                gateway,
                wait_ms=12000,
                max_speech_ms=15000,
                silence_ms=900,
                rms_threshold=350,
                voiced_threshold=350,
                pre_roll_frames=5,
                min_voiced_ms=120,
                onset_frames=2,
                stall_seconds=0.05,
            )
        )
        assert stalled["reason"] == "stalled", stalled
        assert stalled["interrupted"] is False, stalled
        assert stalled["speech"] is False, stalled
        assert "stop" not in gateway.esp32.calls, gateway.esp32.calls

        # A stop echo with no audio frames is ignored (stall, not takeover).
        gateway.esp32.calls.clear()
        gw._device_listening_since = None
        remaining = {"count": 1}

        def one_shot_interrupt(owner):
            if remaining["count"] > 0:
                remaining["count"] -= 1
                return True
            return False

        gw.consume_recording_interrupt = one_shot_interrupt
        echo = asyncio.run(
            gw._listen_until_silence(
                gateway,
                wait_ms=12000,
                max_speech_ms=15000,
                silence_ms=900,
                rms_threshold=350,
                voiced_threshold=350,
                pre_roll_frames=5,
                min_voiced_ms=120,
                onset_frames=2,
                stall_seconds=0.05,
            )
        )
        assert echo["reason"] == "stalled", echo
        assert echo["interrupted"] is False, echo

        # The firmware's 30s listening timeout is ignored too.
        gateway.esp32.calls.clear()
        gateway.esp32.feed_frames = True
        gw._device_listening_since = time.monotonic() - 29.0
        remaining["count"] = 1
        timed_out = asyncio.run(
            gw._listen_until_silence(
                gateway,
                wait_ms=12000,
                max_speech_ms=15000,
                silence_ms=900,
                rms_threshold=350,
                voiced_threshold=350,
                pre_roll_frames=5,
                min_voiced_ms=120,
                onset_frames=2,
                stall_seconds=0.05,
            )
        )
        assert timed_out["reason"] == "stalled", timed_out
        assert timed_out["interrupted"] is False, timed_out
        assert timed_out["frames"] >= 2, timed_out

        # A real tap while frames are streaming still takes over.
        gateway.esp32.calls.clear()
        gateway.esp32.feed_frames = True
        gw._device_listening_since = None
        remaining["count"] = 1
        taken = asyncio.run(
            gw._listen_until_silence(
                gateway,
                wait_ms=12000,
                max_speech_ms=15000,
                silence_ms=900,
                rms_threshold=350,
                voiced_threshold=350,
                pre_roll_frames=5,
                min_voiced_ms=120,
                onset_frames=2,
                stall_seconds=2.0,
            )
        )
        assert taken["reason"] == "device-stop", taken
        assert taken["interrupted"] is True, taken
        assert "stop" in gateway.esp32.calls, gateway.esp32.calls
    finally:
        gw.is_recording = old_is_recording
        gw.start_recording = old_start_recording
        gw.stop_recording_if_owner = old_stop_recording
        gw.capture_lock = old_capture_lock
        gw.consume_recording_interrupt = old_consume
        gw.StreamingOpusDecoder = old_decoder
        gw._device_listening_since = old_listening_since
        gw._device_listening_session = old_listening_session
    passed += 1

    print(f"{passed} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
