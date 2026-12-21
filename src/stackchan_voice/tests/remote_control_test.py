#!/usr/bin/env python3
"""Offline tests for StackChan's independent 2.16 remote mute."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from aiohttp import web

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

_REMOTE_TEST_DIR = tempfile.TemporaryDirectory(prefix="stackchan-remote-mute-")
_REMOTE_TEST_FILE = Path(_REMOTE_TEST_DIR.name) / "remote_control.json"
os.environ["STACKCHAN_REMOTE_CONTROL"] = str(_REMOTE_TEST_FILE)

import auto_voice  # noqa: E402


def response_json(response: web.Response) -> dict:
    body = response.body
    if isinstance(body, bytes):
        body = body.decode("utf-8")
    return json.loads(body)


class JsonRequest:
    def __init__(self, app: web.Application, body: object):
        self.app = app
        self.headers = {"Authorization": "Bearer test-token"}
        self._body = body

    async def json(self):
        return self._body


class VoiceRequest:
    def __init__(self, app: web.Application, body: bytes):
        self.app = app
        self.headers = {"Authorization": "Bearer test-token"}
        self.remote = "test"
        self._body = body

    async def read(self):
        return self._body


def make_voice_app() -> web.Application:
    app = web.Application()
    app["token"] = "test-token"
    app[auto_voice.STATE_KEY] = {"busy": False}
    app[auto_voice.QUEUE_KEY] = asyncio.Queue()
    app[auto_voice.SESSION_KEY] = object()
    app[auto_voice.HANDS_FREE_KEY] = {
        "armed": False,
        "engaged": False,
        "status": "off",
        "role": None,
        "session_id": None,
        "stop_event": asyncio.Event(),
    }
    return app


def write_remote(enabled: bool) -> None:
    _REMOTE_TEST_FILE.write_text(
        json.dumps({"enabled": enabled, "modeId": "test-mode" if enabled else None}),
        encoding="utf-8",
    )


async def main() -> int:
    passed = 0
    try:
        _REMOTE_TEST_FILE.unlink(missing_ok=True)
        assert auto_voice._remote_control_enabled() is False
        passed += 1

        write_remote(True)
        assert auto_voice._read_remote_control()["enabled"] is True
        route = await auto_voice._resolve_route(None)
        assert route["active"] is False and route["reason"] == "remote-control"
        passed += 1

        app = make_voice_app()
        response = await auto_voice._handle_speak(
            JsonRequest(app, {"text": "你好"})
        )
        assert response.status == 409
        assert "静音" in response_json(response)["error"]
        assert app[auto_voice.STATE_KEY]["busy"] is False
        passed += 1

        response = await auto_voice._handle_hands_free_start(
            JsonRequest(app, {})
        )
        assert response.status == 409
        assert app[auto_voice.HANDS_FREE_KEY]["armed"] is False
        passed += 1

        response = await auto_voice._handle_voice(
            VoiceRequest(app, b"OggS" + b"\x00" * 16)
        )
        assert response.status == 200
        assert response_json(response).get("ignored") == "remote-control"
        assert app[auto_voice.QUEUE_KEY].empty()
        passed += 1

        write_remote(False)
        watch_app = web.Application()
        hs = {
            "armed": True,
            "engaged": True,
            "status": "listening",
            "role": "测试角色",
            "session_id": "session-test",
            "stop_event": asyncio.Event(),
        }
        watch_app[auto_voice.HANDS_FREE_KEY] = hs
        task = asyncio.create_task(auto_voice._watch_remote_mode(watch_app))
        await asyncio.sleep(0.1)
        write_remote(True)
        try:
            for _ in range(20):
                await asyncio.sleep(0.1)
                if not hs["armed"] and hs["stop_event"].is_set():
                    break
            assert hs["armed"] is False
            assert hs["stop_event"].is_set()
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        passed += 1

        print(f"{passed} passed, 0 failed")
        return 0
    finally:
        _REMOTE_TEST_DIR.cleanup()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
