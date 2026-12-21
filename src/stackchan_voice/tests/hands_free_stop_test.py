#!/usr/bin/env python3
"""Offline tests for the hands-free prompt-stop behavior in auto_voice.py."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp import web

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

_REMOTE_TEST_DIR = tempfile.TemporaryDirectory(prefix="stackchan-stop-remote-")
_REMOTE_TEST_FILE = Path(_REMOTE_TEST_DIR.name) / "remote.json"
_REMOTE_TEST_FILE.write_text('{"enabled": false}', encoding="utf-8")
os.environ["STACKCHAN_REMOTE_CONTROL"] = str(_REMOTE_TEST_FILE)

import auto_voice  # noqa: E402


async def main() -> int:
    passed = 0

    async def quick_listen(session, token):
        return {"ok": True, "speech": True, "pcm": "AA=="}

    auto_voice._gateway_listen_utterance = quick_listen
    result = await auto_voice._hands_free_listen_or_stop(
        None, "test-token", asyncio.Event()
    )
    assert result == {"ok": True, "speech": True, "pcm": "AA=="}
    passed += 1

    async def must_not_start(session, token):
        raise AssertionError("listen request should not start when stop is set")

    auto_voice._gateway_listen_utterance = must_not_start
    already_stopped = asyncio.Event()
    already_stopped.set()
    assert (
        await auto_voice._hands_free_listen_or_stop(
            None, "test-token", already_stopped
        )
        is None
    )
    passed += 1

    cancelled = False

    async def slow_listen(session, token):
        nonlocal cancelled
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled = True
            raise
        return {"ok": True, "speech": True}

    auto_voice._gateway_listen_utterance = slow_listen
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        auto_voice._hands_free_listen_or_stop(None, "test-token", stop_event)
    )
    await asyncio.sleep(0.05)
    stop_event.set()
    assert await asyncio.wait_for(task, 2) is None
    assert cancelled
    passed += 1

    app = web.Application()
    app["token"] = "test-token"
    app[auto_voice.HANDS_FREE_KEY] = {
        "armed": True,
        "engaged": True,
        "status": "listening",
        "role": "test-role",
        "session_id": "test-session",
        "stop_event": stop_event,
    }

    class FakeRequest:
        def __init__(self, target_app):
            self.app = target_app
            self.headers = {"Authorization": "Bearer test-token"}

    response = await auto_voice._handle_hands_free_stop(FakeRequest(app))
    assert response.status == 200
    assert app[auto_voice.HANDS_FREE_KEY]["armed"] is False
    assert stop_event.is_set()
    assert app.get(auto_voice.HANDS_FREE_ACK_TASK_KEY) is None
    passed += 1

    # An external stop of an active session plays a short role-voice ack.
    ack_app = web.Application()
    ack_app["token"] = "test-token"
    ack_app[auto_voice.STATE_KEY] = {"busy": False}
    ack_app[auto_voice.QUEUE_KEY] = asyncio.Queue()
    ack_app[auto_voice.SESSION_KEY] = object()
    ack_stop = asyncio.Event()
    ack_app[auto_voice.HANDS_FREE_KEY] = {
        "armed": True,
        "engaged": True,
        "status": "listening",
        "role": "测试角色",
        "session_id": "test-session",
        "stop_event": ack_stop,
    }
    played: dict[str, object] = {}

    async def active_route(session):
        return {
            "active": True,
            "role": "测试角色",
            "session_id": "test-session",
            "tts_engine": "test-engine",
        }

    async def ack_synth(text, engine):
        played["text"] = text
        played["engine"] = engine
        return b"\x00\x00" * 1600

    async def ack_push(session, pcm, *, token):
        played["pushed"] = True
        return {"frame_count": 2}

    original_route = auto_voice._resolve_route
    original_synth = auto_voice._synthesize_reply
    original_push = auto_voice._push_pcm
    ack_text_key = "STACKCHAN_HANDS_FREE_STOP_ACK_TEXT"
    old_ack_text = os.environ.get(ack_text_key)
    os.environ[ack_text_key] = "好，停了。"
    auto_voice._resolve_route = active_route
    auto_voice._synthesize_reply = ack_synth
    auto_voice._push_pcm = ack_push
    try:
        response = await auto_voice._handle_hands_free_stop(
            FakeRequest(ack_app)
        )
        assert response.status == 200
        assert ack_stop.is_set()
        ack_task = ack_app.get(auto_voice.HANDS_FREE_ACK_TASK_KEY)
        assert ack_task is not None
        await asyncio.wait_for(ack_task, 2)
        assert played.get("pushed") is True
        assert played.get("text") == "好，停了。"
        assert played.get("engine") == "test-engine"
        assert ack_app[auto_voice.STATE_KEY]["busy"] is False
    finally:
        auto_voice._resolve_route = original_route
        auto_voice._synthesize_reply = original_synth
        auto_voice._push_pcm = original_push
        if old_ack_text is None:
            os.environ.pop(ack_text_key, None)
        else:
            os.environ[ack_text_key] = old_ack_text
    passed += 1

    dummy_task = asyncio.create_task(asyncio.sleep(30))
    app[auto_voice.HANDS_FREE_TASK_KEY] = dummy_task
    app[auto_voice.HANDS_FREE_KEY]["armed"] = False
    stop_event.set()
    auto_voice._arm_hands_free(app)
    assert app[auto_voice.HANDS_FREE_KEY]["armed"] is True
    assert not stop_event.is_set()
    dummy_task.cancel()
    try:
        await dummy_task
    except asyncio.CancelledError:
        pass
    passed += 1

    # While the voice bridge is waiting for DSH, /health exposes the turn
    # so the takeover plugin does not mistake it for a typed command.
    original_ask_inner = auto_voice._ask_dsh_inner

    async def fake_ask_inner(session, user_text, session_id):
        assert auto_voice._DSH_VOICE_TURN["waiting"] is True
        assert auto_voice._DSH_VOICE_TURN["session_id"] == session_id
        return "ok"

    auto_voice._ask_dsh_inner = fake_ask_inner
    try:
        assert await auto_voice._ask_dsh(None, "hi", "session-test") == "ok"
        assert auto_voice._DSH_VOICE_TURN["waiting"] is False
        assert auto_voice._DSH_VOICE_TURN["session_id"] is None
    finally:
        auto_voice._ask_dsh_inner = original_ask_inner
    passed += 1

    # The fixed stop line is off by default; the plugin voices the role's
    # own reply instead.
    no_ack_app = web.Application()
    old_ack_env = os.environ.pop("STACKCHAN_HANDS_FREE_STOP_ACK_TEXT", None)
    original_synth = auto_voice._synthesize_reply

    async def fail_synth(*args, **kwargs):
        raise AssertionError("default stop ack must not synthesize")

    auto_voice._synthesize_reply = fail_synth
    try:
        await auto_voice._play_hands_free_stop_ack(no_ack_app)
    finally:
        auto_voice._synthesize_reply = original_synth
        if old_ack_env is not None:
            os.environ["STACKCHAN_HANDS_FREE_STOP_ACK_TEXT"] = old_ack_env
    passed += 1

    # Short bare interjections from noise are dropped before becoming a
    # role turn; real short replies and longer speech pass through.
    for text in ("哇。", "哦", "呜。", "嗯嗯", "啊呀"):
        assert auto_voice._is_short_interjection(text), text
    for text in ("好", "不要", "嗯，知道了。", "哇塞", "可能进不去。"):
        assert not auto_voice._is_short_interjection(text), text
    assert auto_voice._is_hands_free_stop_command("关闭主动听")
    passed += 1

    # Long replies get extra time for the device decode queue to drain
    # before the next listen resets it; short replies keep the 0.6 s pace.
    post_delay_key = "STACKCHAN_HANDS_FREE_POST_PLAYBACK_DELAY_S"
    old_post_delay = os.environ.pop(post_delay_key, None)
    try:
        assert abs(auto_voice._hands_free_post_playback_delay_s(2.0) - 0.6) < 1e-6
        assert abs(auto_voice._hands_free_post_playback_delay_s(5.0) - 1.0) < 1e-6
        assert abs(auto_voice._hands_free_post_playback_delay_s(10.24) - 3.096) < 1e-6
        assert abs(auto_voice._hands_free_post_playback_delay_s(13.44) - 3.6) < 1e-6
    finally:
        if old_post_delay is not None:
            os.environ[post_delay_key] = old_post_delay
    passed += 1

    print(f"{passed} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
