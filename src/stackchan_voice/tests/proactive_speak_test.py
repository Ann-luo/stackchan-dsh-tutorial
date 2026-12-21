#!/usr/bin/env python3
"""Offline tests for proactive speech: auto_voice /speak and the MCP speak tool."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

_REMOTE_TEST_DIR = tempfile.TemporaryDirectory(prefix="stackchan-proactive-remote-")
_REMOTE_TEST_FILE = Path(_REMOTE_TEST_DIR.name) / "remote.json"
_REMOTE_TEST_FILE.write_text('{"enabled": false}', encoding="utf-8")
os.environ["STACKCHAN_REMOTE_CONTROL"] = str(_REMOTE_TEST_FILE)

import auto_voice  # noqa: E402
from stackchan_mcp import stdio_server  # noqa: E402


def response_json(response: web.Response) -> dict:
    body = response.body
    if isinstance(body, bytes):
        body = body.decode("utf-8")
    return json.loads(body)


class FakeRequest:
    def __init__(self, app: web.Application, body: object):
        self.app = app
        self.headers = {"Authorization": "Bearer test-token"}
        self._body = body

    async def json(self):
        return self._body


def make_voice_app() -> web.Application:
    app = web.Application()
    app["token"] = "test-token"
    app[auto_voice.STATE_KEY] = {"busy": False}
    app[auto_voice.QUEUE_KEY] = asyncio.Queue()
    app[auto_voice.HANDS_FREE_KEY] = {
        "armed": False,
        "engaged": False,
        "status": "off",
        "role": None,
        "session_id": None,
        "stop_event": asyncio.Event(),
    }
    app[auto_voice.SESSION_KEY] = object()
    return app


async def test_voice_handler() -> int:
    passed = 0
    app = make_voice_app()
    calls: dict[str, object] = {"synth": 0, "push": 0, "last_engine": None}

    async def active_route(session):
        return {
            "active": True,
            "role": "测试角色",
            "session_id": "test-session",
            "tts_engine": "test-engine",
        }

    async def fake_synth(text, engine):
        calls["synth"] = int(calls["synth"]) + 1
        calls["last_engine"] = engine
        calls["last_text"] = text
        return b"\x00\x00" * 1600  # 0.1 s at 16 kHz mono 16-bit

    async def fake_push(session, pcm, *, token):
        calls["push"] = int(calls["push"]) + 1
        assert token == "test-token"
        return {"frame_count": 5}

    original_route = auto_voice._resolve_route
    original_synth = auto_voice._synthesize_reply
    original_push = auto_voice._push_pcm
    auto_voice._resolve_route = active_route
    auto_voice._synthesize_reply = fake_synth
    auto_voice._push_pcm = fake_push
    try:
        response = await auto_voice._handle_speak(
            FakeRequest(app, {"text": "  你好，用户  "})
        )
        assert response.status == 200
        data = response_json(response)
        assert data["ok"] is True and data["role"] == "测试角色"
        assert calls["synth"] == 1 and calls["push"] == 1
        assert calls["last_engine"] == "test-engine"
        assert calls["last_text"] == "你好，用户"
        assert app[auto_voice.STATE_KEY]["busy"] is False
        passed += 1

        app[auto_voice.STATE_KEY]["busy"] = True
        response = await auto_voice._handle_speak(FakeRequest(app, {"text": "别说话"}))
        assert response.status == 409
        assert response_json(response)["ok"] is False
        assert calls["synth"] == 1
        app[auto_voice.STATE_KEY]["busy"] = False
        passed += 1

        app[auto_voice.HANDS_FREE_KEY]["armed"] = True
        response = await auto_voice._handle_speak(FakeRequest(app, {"text": "别说话"}))
        assert response.status == 409
        assert calls["synth"] == 1
        app[auto_voice.HANDS_FREE_KEY]["armed"] = False
        passed += 1

        for bad in ({}, {"text": "   "}, {"text": "字" * 201}):
            response = await auto_voice._handle_speak(FakeRequest(app, bad))
            assert response.status == 400
            assert calls["synth"] == 1
        passed += 1

        async def inactive_route(session):
            return {"active": False, "reason": "not-a-role"}

        auto_voice._resolve_route = inactive_route
        response = await auto_voice._handle_speak(FakeRequest(app, {"text": "你好"}))
        assert response.status == 409
        assert app[auto_voice.STATE_KEY]["busy"] is False
        passed += 1

        async def failing_synth(text, engine):
            raise RuntimeError("test synthesis failure")

        auto_voice._resolve_route = active_route
        auto_voice._synthesize_reply = failing_synth
        response = await auto_voice._handle_speak(FakeRequest(app, {"text": "你好"}))
        assert response.status == 502
        assert response_json(response)["ok"] is False
        assert app[auto_voice.STATE_KEY]["busy"] is False
        passed += 1
    finally:
        auto_voice._resolve_route = original_route
        auto_voice._synthesize_reply = original_synth
        auto_voice._push_pcm = original_push
    return passed


async def test_mcp_tool() -> int:
    passed = 0
    requests: list[dict] = []

    async def speak_handler(request: web.Request) -> web.Response:
        body = await request.json()
        requests.append(
            {
                "auth": request.headers.get("Authorization", ""),
                "body": body,
            }
        )
        if body.get("text") == "busy":
            return web.json_response(
                {"ok": False, "error": "机器人正忙（正在听或说话），稍后再试"},
                status=409,
            )
        return web.json_response(
            {"ok": True, "role": "测试角色", "seconds": 1.23, "frames": 10}
        )

    server_app = web.Application()
    server_app.router.add_post("/speak", speak_handler)
    runner = web.AppRunner(server_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}/speak"

    saved = {
        "STACKCHAN_AUTO_VOICE_SPEAK_URL": os.environ.get("STACKCHAN_AUTO_VOICE_SPEAK_URL"),
        "STACKCHAN_AUTO_VOICE_TOKEN": os.environ.get("STACKCHAN_AUTO_VOICE_TOKEN"),
    }
    os.environ["STACKCHAN_AUTO_VOICE_SPEAK_URL"] = url
    os.environ["STACKCHAN_AUTO_VOICE_TOKEN"] = "test-token"
    connected_gateway = SimpleNamespace(
        esp32=SimpleNamespace(get_status=lambda: {"connected": True})
    )
    offline_gateway = SimpleNamespace(
        esp32=SimpleNamespace(get_status=lambda: {"connected": False})
    )
    try:
        result = await stdio_server._dispatch_mcp_tool(
            "speak", {"text": "你好"}, connected_gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is True and data["role"] == "测试角色"
        assert requests[-1]["auth"] == "Bearer test-token"
        assert requests[-1]["body"] == {"text": "你好"}
        passed += 1

        result = await stdio_server._dispatch_mcp_tool(
            "speak", {"text": "busy"}, connected_gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is False and "正忙" in data["error"]
        passed += 1

        before = len(requests)
        result = await stdio_server._dispatch_mcp_tool(
            "speak", {"text": "你好"}, offline_gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is False and "没有连上" in data["error"]
        assert len(requests) == before
        passed += 1

        for bad_args in ({}, {"text": "   "}, {"text": "字" * 201}):
            result = await stdio_server._dispatch_mcp_tool(
                "speak", bad_args, connected_gateway
            )
            data = json.loads(result[0].text)
            assert data["ok"] is False
        passed += 1

        assert "speak" in stdio_server.DEVICE_ID_EXEMPT_TOOLS
        passed += 1
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        await runner.cleanup()
    return passed


async def main() -> int:
    total = await test_voice_handler() + await test_mcp_tool()
    print(f"{total} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
