#!/usr/bin/env python3
"""Offline tests for the MCP hands_free tool and auto_voice control flow.

The tool lets the current takeover role start/stop continuous listening.
For typed requests it asks auto_voice to speak the role's short reply first
(or after stopping); for voice-bridge requests it only flips the switch
because the voice loop already speaks the role's final reply.
"""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

from aiohttp import web

from stackchan_mcp import stdio_server


async def main() -> int:
    passed = 0
    order: list[tuple[str, str | None]] = []
    state = {
        "busy": False,
        "queued": 0,
        "armed": False,
        "waiting": False,
        "connected": True,
    }

    async def health(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "busy": state["busy"],
                "queued": state["queued"],
                "voice_turn": {
                    "waiting": state["waiting"],
                    "session_id": "test-session",
                },
                "hands_free": {
                    "armed": state["armed"],
                    "engaged": False,
                    "status": "listening" if state["armed"] else "off",
                },
            }
        )

    async def speak(request: web.Request) -> web.Response:
        body = await request.json()
        order.append(("speak", body.get("text")))
        return web.json_response({"ok": True})

    async def start(_request: web.Request) -> web.Response:
        order.append(("start", None))
        state["armed"] = True
        return web.json_response({"ok": True})

    async def stop(_request: web.Request) -> web.Response:
        order.append(("stop", None))
        state["armed"] = False
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_post("/speak", speak)
    app.router.add_post("/hands_free/start", start)
    app.router.add_post("/hands_free/stop", stop)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    keys = (
        "STACKCHAN_AUTO_VOICE_BASE_URL",
        "STACKCHAN_AUTO_VOICE_TOKEN",
        "STACKCHAN_HANDS_FREE_START_DELAY_S",
    )
    previous = {key: os.environ.get(key) for key in keys}
    os.environ["STACKCHAN_AUTO_VOICE_BASE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["STACKCHAN_AUTO_VOICE_TOKEN"] = "test-token"
    os.environ["STACKCHAN_HANDS_FREE_START_DELAY_S"] = "0"
    gateway = SimpleNamespace(
        esp32=SimpleNamespace(get_status=lambda: {"connected": state["connected"]})
    )
    try:
        # Typed start: speak the role's reply first, then arm the mic.
        order.clear()
        state.update(busy=False, armed=False, waiting=False)
        result = await stdio_server._dispatch_mcp_tool(
            "hands_free",
            {"action": "start", "reply": "好，我听着呢，你直接说。"},
            gateway,
        )
        data = json.loads(result[0].text)
        assert data["ok"] is True and data["spoken"] is True
        assert order == [
            ("speak", "好，我听着呢，你直接说。"),
            ("start", None),
        ]
        passed += 1

        # Voice start: do not speak in the tool; auto_voice speaks the reply.
        order.clear()
        state.update(busy=False, armed=False, waiting=True)
        result = await stdio_server._dispatch_mcp_tool(
            "hands_free", {"action": "start", "reply": "好。"}, gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is True and data.get("voice_turn") is True
        assert order == [("start", None)]
        passed += 1

        # Typed stop: stop first, wait until idle, then speak the reply.
        order.clear()
        state.update(busy=False, armed=True, waiting=False)
        result = await stdio_server._dispatch_mcp_tool(
            "hands_free", {"action": "stop", "reply": "好，关了。"}, gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is True and data["spoken"] is True
        assert order == [("stop", None), ("speak", "好，关了。")]
        passed += 1

        # Voice stop: only flip the switch; auto_voice voices the final reply.
        order.clear()
        state.update(busy=False, armed=True, waiting=True)
        result = await stdio_server._dispatch_mcp_tool(
            "hands_free", {"action": "stop", "reply": "好。"}, gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is True and data.get("voice_turn") is True
        assert order == [("stop", None)]
        passed += 1

        # Invalid action / too-long reply are rejected.
        for bad in (
            {},
            {"action": "open"},
            {"action": "start", "reply": "字" * 201},
            {"action": "stop", "reply": 5},
        ):
            order.clear()
            result = await stdio_server._dispatch_mcp_tool("hands_free", bad, gateway)
            data = json.loads(result[0].text)
            assert data["ok"] is False
            assert order == []
        passed += 1

        # Start refuses when the robot is offline; no voice service call.
        order.clear()
        state["connected"] = False
        result = await stdio_server._dispatch_mcp_tool(
            "hands_free", {"action": "start", "reply": "在吗"}, gateway
        )
        data = json.loads(result[0].text)
        assert data["ok"] is False and "没有连上" in data["error"]
        assert order == []
        passed += 1

        # Tool is exempt from the generic device_id routing field.
        assert "hands_free" in stdio_server.DEVICE_ID_EXEMPT_TOOLS
        passed += 1
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        await runner.cleanup()

    print(f"{passed} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
