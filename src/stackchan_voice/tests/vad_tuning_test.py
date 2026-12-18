#!/usr/bin/env python3
"""Offline tests for the hands-free VAD tuning and interrupt plumbing."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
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

    # A missing-audio stall is retryable; only an explicit device listen.stop
    # (screen tap) is treated as a microphone takeover that ends hands-free.
    class FakeConnection:
        session_id = "test-session"

    class FakeEsp32:
        connection = FakeConnection()

        def listen_lock_for(self, _device_id):
            return asyncio.Lock()

        async def send_listen_state(self, state, mode=None):
            return None

    class FakeGateway:
        esp32 = FakeEsp32()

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
    try:
        gw.is_recording = lambda: False
        gw.start_recording = lambda *args, **kwargs: None
        gw.stop_recording_if_owner = lambda *args, **kwargs: None
        gw.capture_lock = lambda: DummyCaptureLock()
        gw.consume_recording_interrupt = lambda owner: False
        stalled = asyncio.run(
            gw._listen_until_silence(
                FakeGateway(),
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

        gw.consume_recording_interrupt = lambda owner: True
        taken = asyncio.run(
            gw._listen_until_silence(
                FakeGateway(),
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
    finally:
        gw.is_recording = old_is_recording
        gw.start_recording = old_start_recording
        gw.stop_recording_if_owner = old_stop_recording
        gw.capture_lock = old_capture_lock
        gw.consume_recording_interrupt = old_consume
    passed += 1

    print(f"{passed} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
