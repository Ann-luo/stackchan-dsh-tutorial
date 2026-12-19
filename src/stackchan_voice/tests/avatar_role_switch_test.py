#!/usr/bin/env python3
"""Offline test: role-driven avatar switching in gateway._battery_avatar_loop.

Uses a fake ESP32 and temporary files only; never touches the real device or
real avatar packs.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

from stackchan_mcp.gateway import Gateway

AVATAR_BYTES = 14 * 160 * 120 * 2
DUMMY_GENERATOR = """#!/usr/bin/env python3
import argparse, pathlib
ap = argparse.ArgumentParser()
ap.add_argument('--battery', type=int, default=100)
ap.add_argument('--charging', action='store_true')
ap.add_argument('--out', required=True)
a = ap.parse_args()
pathlib.Path(a.out).write_bytes(bytes([a.battery & 255]) * (14 * 160 * 120 * 2))
"""


async def wait_until(predicate, timeout=4.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return False


async def run() -> list[str]:
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="avatar-role-test-") as raw:
        td = Path(raw)
        gen = td / "gen.py"
        gen.write_text(DUMMY_GENERATOR, encoding="utf-8")
        gen.chmod(0o755)
        default_avatar = td / "default.rgb565"
        default_avatar.write_bytes(b"\0" * AVATAR_BYTES)
        role_map = td / "avatar_roles.json"
        role_map.write_text(
            json.dumps(
                {
                    "角色A": {"script": str(gen), "out": str(td / "a.rgb565")},
                    "角色B": {"script": str(gen), "out": str(td / "b.rgb565")},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        role_state = td / "voice_state.json"
        role_state.write_text(json.dumps({"role": None}), encoding="utf-8")
        avatar_state = td / "avatar_state.json"
        avatar_state.write_text(
            json.dumps({"avatar": "角色B", "updatedAt": 0}), encoding="utf-8"
        )
        os.environ.update(
            {
                "STACKCHAN_AVATAR_BATTERY_SCRIPT": str(gen),
                "STACKCHAN_AVATAR_BATTERY_REFRESH_S": "5",
                "STACKCHAN_AVATAR_BATTERY_PYTHON": "/usr/local/bin/python3",
                "STACKCHAN_AVATAR_SET_PATH": str(default_avatar),
                "STACKCHAN_AVATAR_SET_MODE": "layered",
                "STACKCHAN_AVATAR_ROLE_MAP": str(role_map),
                "STACKCHAN_AVATAR_ROLE_STATE": str(role_state),
                "STACKCHAN_AVATAR_STATE": str(avatar_state),
            }
        )
        gateway = Gateway()
        gateway._running = True
        loads: list[str] = []

        class FakeESP:
            default_device_id = "fake-device"

            async def call_tool(self, name, args, device_id=None):
                if name == "self.get_device_status":
                    payload = {"battery": {"level": 88, "charging": False}}
                elif name == "self.power.get_external_power_auto_off":
                    payload = {"discharging": False}
                else:
                    return None, "unexpected tool"
                return {"content": [{"type": "text", "text": json.dumps(payload)}]}, None

        gateway.esp32 = FakeESP()

        async def fake_load(path, mode, timeout, device_id=None):
            loads.append(Path(path).name)
            return {"ok": True}

        async def fake_blink(device_id):
            return None

        gateway.load_avatar_set = fake_load
        gateway._enable_connect_blink = fake_blink

        task = asyncio.create_task(gateway._battery_avatar_loop())
        try:
            # persisted avatar B is restored even while role is null
            if not await wait_until(lambda: loads == ["b.rgb565"]):
                failures.append(f"startup persisted avatar: {loads}")
            role_state.write_text(json.dumps({"role": "角色A"}), encoding="utf-8")
            if not await wait_until(lambda: loads == ["b.rgb565", "a.rgb565"]):
                failures.append(f"switch to 角色A: {loads}")
            if json.loads(avatar_state.read_text(encoding="utf-8")).get("avatar") != "角色A":
                failures.append("avatar_state not updated to 角色A")
            for role in ("角色C", None):
                role_state.write_text(json.dumps({"role": role}), encoding="utf-8")
                await asyncio.sleep(0.8)
                if loads != ["b.rgb565", "a.rgb565"]:
                    failures.append(f"role {role!r} should keep previous: {loads}")
            role_state.write_text(json.dumps({"role": "角色B"}), encoding="utf-8")
            if not await wait_until(lambda: loads[-1:] == ["b.rgb565"] and len(loads) == 3):
                failures.append(f"switch back to 角色B: {loads}")
        finally:
            gateway._running = False
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    return failures


def main() -> int:
    failures = asyncio.run(run())
    if failures:
        print("FAIL avatar role switch tests: " + "; ".join(failures))
        return 1
    print("PASS avatar role switch tests — default/persisted, role switch, keep on null/unmapped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
