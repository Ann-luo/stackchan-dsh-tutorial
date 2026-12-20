"""Two-faced gateway: bridges MCP client (stdio MCP) and ESP32 (WebSocket MCP).

MCP client sees a standard MCP server via stdio.
ESP32 sees a WebSocket server that sends MCP client requests.
This module orchestrates both sides.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from typing import Any

from aiohttp import web

from .capture_server import (
    create_capture_app,
    stage_avatar_set,
    stage_firmware_image,
    unstage_firmware_image,
)
from .esp32_client import ESP32Connection, ESP32Manager
from .firmware_image import (
    DEFAULT_BOARD_NAME,
    FirmwareImageError,
    validate_firmware_image,
)
from .mdns_advertiser import MdnsAdvertiser

logger = logging.getLogger(__name__)

# The device shows an alert for ~3 s and stops audio before it starts the
# HTTP GET (Application::UpgradeFirmware), so allow some slack.
FIRMWARE_FETCH_TIMEOUT_S = 30.0


def _tool_text_json(result: object) -> object:
    """Decode the first text block of a device tools/call result as JSON."""
    if not isinstance(result, dict):
        return None
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                return json.loads(item.get("text", ""))
            except (TypeError, ValueError):
                return None
    return None

BEAT_MODE_LISTEN_STOP_TIMEOUT_S = 3.0
AVATAR_SET_PATH_ENV = "STACKCHAN_AVATAR_SET_PATH"
AVATAR_SET_MODE_ENV = "STACKCHAN_AVATAR_SET_MODE"
AVATAR_SET_TIMEOUT_ENV = "STACKCHAN_AVATAR_SET_TIMEOUT"
AVATAR_ROLE_MAP_ENV = "STACKCHAN_AVATAR_ROLE_MAP"
_AVATAR_FRAME_BYTES = 160 * 120 * 2
# Dynamic layered sets carry 6..16 face frames + 3 eye frames + 5 mouth
# frames. Firmware infers the face count from the payload size, so any whole
# frame count in this range is valid; 14 frames (6 faces) is the legacy shape
# and 24 frames (16 faces) is the expanded shape.
_AVATAR_MIN_FACES = 6
_AVATAR_MAX_FACES = 16
_AVATAR_EYE_MOUTH_FRAMES = 3 + 5
_AVATAR_LAYERED_BYTES = (_AVATAR_MIN_FACES + _AVATAR_EYE_MOUTH_FRAMES) * _AVATAR_FRAME_BYTES
_AVATAR_MAX_LAYERED_BYTES = (_AVATAR_MAX_FACES + _AVATAR_EYE_MOUTH_FRAMES) * _AVATAR_FRAME_BYTES
_AVATAR_MATRIX_BYTES = 90 * _AVATAR_FRAME_BYTES


def layered_face_count(payload_bytes: int) -> int | None:
    """Return the face count encoded by a layered payload size, or None.

    Layered payloads are ``(faces + 3 eyes + 5 mouths) * 38400`` bytes with
    ``faces`` in [6, 16]. The firmware uses the same rule, so both sides stay
    in sync for legacy 6-face packs and expanded sets alike.
    """
    if payload_bytes <= 0 or payload_bytes % _AVATAR_FRAME_BYTES != 0:
        return None
    frames = payload_bytes // _AVATAR_FRAME_BYTES
    faces = frames - _AVATAR_EYE_MOUTH_FRAMES
    if faces < _AVATAR_MIN_FACES or faces > _AVATAR_MAX_FACES:
        return None
    return faces



def resolve_configured_avatar_set() -> dict[str, Any] | None:
    """Read the optional connect-time avatar-set autoload from the environment.

    ``STACKCHAN_AVATAR_SET_PATH`` is required. Mode comes from
    ``STACKCHAN_AVATAR_SET_MODE`` when set, otherwise from a file size
    match: layered = 6..16 faces (14..24 frames, 537,600..921,600 bytes),
    matrix = legacy 90 frames (3,456,000 bytes). Unknown sizes fail closed.
    Timeout defaults to 180 s for matrix and 60 s for layered;
    ``STACKCHAN_AVATAR_SET_TIMEOUT`` overrides that.
    """
    raw_path = os.getenv(AVATAR_SET_PATH_ENV, "").strip()
    if not raw_path:
        return None

    path = os.path.expanduser(raw_path)
    mode_env = os.getenv(AVATAR_SET_MODE_ENV, "").strip().lower()
    if mode_env in {"layered", "matrix"}:
        mode = mode_env
    elif not os.path.isfile(path):
        logger.warning(
            "%s=%r is set but the file is missing and %s is unset — "
            "skipping avatar-set autoload",
            AVATAR_SET_PATH_ENV,
            path,
            AVATAR_SET_MODE_ENV,
        )
        return None
    else:
        size = os.path.getsize(path)
        if layered_face_count(size) is not None:
            mode = "layered"
        elif size == _AVATAR_MATRIX_BYTES:
            mode = "matrix"
        else:
            logger.warning(
                "%s=%r size=%d is neither layered (%d..%d bytes) nor matrix (%d) "
                "and %s is unset — skipping avatar-set autoload",
                AVATAR_SET_PATH_ENV,
                path,
                size,
                _AVATAR_LAYERED_BYTES,
                _AVATAR_MAX_LAYERED_BYTES,
                _AVATAR_MATRIX_BYTES,
                AVATAR_SET_MODE_ENV,
            )
            return None

    timeout_raw = os.getenv(AVATAR_SET_TIMEOUT_ENV, "").strip()
    if timeout_raw:
        try:
            timeout = float(timeout_raw)
        except ValueError:
            logger.warning(
                "invalid %s=%r — using mode default",
                AVATAR_SET_TIMEOUT_ENV,
                timeout_raw,
            )
            timeout = 180.0 if mode == "matrix" else 60.0
    else:
        timeout = 180.0 if mode == "matrix" else 60.0

    return {"path": path, "mode": mode, "timeout": timeout}


class Gateway:
    """Main gateway orchestrator.

    Holds the ESP32 manager and provides the bridge between
    the stdio MCP server (MCP client side) and the ESP32 device.

    Also runs an HTTP capture server for receiving photos from ESP32.
    """

    def __init__(self):
        self.esp32 = ESP32Manager()
        self._running = False
        self._http_runner: web.AppRunner | None = None
        # Phase 4.5 avatar: kept so load_avatar_set can stage payloads
        # against the same web.Application that serves /avatar_set/{id}.
        self._capture_app: web.Application | None = None
        self._mdns_advertiser: MdnsAdvertiser | None = None
        self._battery_avatar_task: asyncio.Task | None = None
        self._local_ota_task: asyncio.Task | None = None
        self._local_ota_runner: web.AppRunner | None = None
        self._auto_voice_proc: subprocess.Popen | None = None

    def _start_auto_voice(self) -> None:
        """Optionally start the local auto-voice service with the gateway."""
        enabled = os.getenv("STACKCHAN_AUTO_VOICE_AUTOSTART", "").strip().lower()
        if enabled not in {"1", "true", "yes", "on"}:
            return
        if (
            self._auto_voice_proc is not None
            and self._auto_voice_proc.poll() is None
        ):
            return
        script = os.path.expanduser(
            os.getenv(
                "STACKCHAN_AUTO_VOICE_SCRIPT",
                "/root/workspace/tools/stackchan-mcp/auto_voice.py",
            )
        )
        if not os.path.isfile(script):
            logger.warning("auto voice: script not found: %s", script)
            return
        log_path = os.path.expanduser(
            os.getenv(
                "STACKCHAN_AUTO_VOICE_LOG",
                "/root/workspace/tools/stackchan-mcp/logs/auto-voice.log",
            )
        )
        log_dir = os.path.dirname(log_path)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        try:
            fd = os.open(
                log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600
            )
            os.chmod(log_path, 0o600)
            log_file = os.fdopen(fd, "a", encoding="utf-8")
        except OSError as exc:
            logger.warning("auto voice: cannot open log %s: %s", log_path, exc)
            return

        env = os.environ.copy()
        env["STACKCHAN_AUTO_PARENT_WATCH"] = "1"
        try:
            proc = subprocess.Popen(
                [sys.executable, script],
                cwd=os.path.dirname(script) or None,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                env=env,
            )
        except Exception as exc:
            logger.warning("auto voice: failed to start: %s", exc)
            return
        finally:
            log_file.close()
        self._auto_voice_proc = proc
        logger.info("auto voice: started pid=%s script=%s", proc.pid, script)

    def _stop_auto_voice(self) -> None:
        """Stop the auto-voice child (best effort) when the gateway stops."""
        proc = self._auto_voice_proc
        if proc is None:
            return
        self._auto_voice_proc = None
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        except Exception as exc:
            logger.warning("auto voice: failed to stop pid=%s: %s", proc.pid, exc)
            return
        logger.info("auto voice: stopped pid=%s", proc.pid)

    @property
    def vision_url(self) -> str:
        """URL for ESP32 to POST captured photos to.

        VISION_URL can be set to a complete public capture URL for remote
        access setups such as Tailscale Funnel. Otherwise VISION_HOST can
        name the host running this gateway, as seen from the ESP32. When
        both are unset this returns a loopback placeholder; connected
        devices get a reachable address from :meth:`vision_url_for`.
        """
        explicit_url = os.getenv("VISION_URL")
        if explicit_url:
            return explicit_url

        host = os.getenv("VISION_HOST") or "127.0.0.1"
        port = int(os.getenv("CAPTURE_PORT", "8766"))
        return f"http://{host}:{port}/capture"

    @staticmethod
    def _vision_configured() -> bool:
        return bool(os.getenv("VISION_URL") or os.getenv("VISION_HOST"))

    def _connection_base_url(self, connection: object) -> str | None:
        """HTTP base URL on the address this device's WebSocket reached.

        None when that address is unknown or loopback (the device came in
        through a local proxy or tunnel).
        """
        host = getattr(connection, "local_host", None)
        if not host or host.startswith("127.") or host == "::1":
            return None
        if ":" in host:
            host = f"[{host}]"
        port = int(os.getenv("CAPTURE_PORT", "8766"))
        return f"http://{host}:{port}"

    def vision_url_for(self, connection: object) -> str:
        """Capture URL to hand to one connected device.

        An explicit VISION_URL / VISION_HOST wins. Otherwise use the
        gateway address the device already reached over its WebSocket.
        """
        if self._vision_configured():
            return self.vision_url
        base = self._connection_base_url(connection)
        if base is not None:
            return f"{base}/capture"
        logger.warning(
            "VISION_URL/VISION_HOST not set and the device is not connected "
            "directly to this gateway; photos and avatar sets will not work. "
            "Set VISION_URL to a capture URL the device can reach."
        )
        return self.vision_url

    @property
    def vision_token(self) -> str:
        """Bearer token expected by the capture endpoint.

        VISION_TOKEN can be set separately. By default, reuse the ESP32
        WebSocket token so remote capture uploads are protected whenever the
        gateway itself is protected.
        """
        return (
            os.getenv("VISION_TOKEN")
            or os.getenv("STACKCHAN_TOKEN")
            or os.getenv("BEARER_TOKEN")
            or ""
        )

    @property
    def audio_hook_url(self) -> str:
        """URL receiving device-driven listen captures as Ogg/Opus.

        STACKCHAN_AUDIO_HOOK_URL enables the device-driven listen
        capture path (wake word / button / LCD touch): the gateway
        packs inbound Opus frames into an Ogg container and POSTs to
        this URL on ``listen.stop``. The capture path is **disabled**
        when this is unset — stackchan-mcp's primary listen model
        remains MCP-client-driven (the ``listen()`` tool), and
        device-driven capture only makes sense when an external
        service is set up to receive the audio.
        """
        return os.getenv("STACKCHAN_AUDIO_HOOK_URL", "")

    @property
    def audio_hook_token(self) -> str:
        """Bearer token expected by the audio hook endpoint.

        STACKCHAN_AUDIO_HOOK_TOKEN can be set separately. Falls back to
        STACKCHAN_TOKEN so a single-token setup works out of the box.
        """
        return (
            os.getenv("STACKCHAN_AUDIO_HOOK_TOKEN")
            or os.getenv("STACKCHAN_TOKEN")
            or os.getenv("BEARER_TOKEN")
            or ""
        )

    @property
    def pcm_token(self) -> str:
        """Bearer token expected by the /pcm HTTP endpoint.

        Separate token from the ESP32 WebSocket / capture upload because
        the /pcm endpoint authorises external PCM producers (e.g. the
        SAIVerse voice-tts addon) — a different trust boundary from the
        device-to-gateway authentication. Falls back to STACKCHAN_TOKEN
        / BEARER_TOKEN when STACKCHAN_PCM_TOKEN is not configured so
        single-token local development keeps working.
        """
        return (
            os.getenv("STACKCHAN_PCM_TOKEN")
            or os.getenv("STACKCHAN_TOKEN")
            or os.getenv("BEARER_TOKEN")
            or ""
        )

    async def start(self, *, advertise_mdns: bool = True) -> None:
        """Start the ESP32 WebSocket server and HTTP capture server."""
        self.esp32.set_on_device_ready(self._autoload_configured_avatar_set)
        self.esp32.vision_url_for = self.vision_url_for
        host = os.getenv("HOST", "0.0.0.0")
        ws_port = int(os.getenv("WS_PORT", os.getenv("PORT", "8765")))
        capture_port = int(os.getenv("CAPTURE_PORT", "8766"))

        # Start WebSocket server for ESP32
        await self.esp32.start(
            host,
            ws_port,
            vision_url=self.vision_url,
            vision_token=self.vision_token,
            audio_hook_url=self.audio_hook_url,
            audio_hook_token=self.audio_hook_token,
        )

        # Start HTTP capture server. Hosts /capture, /pcm, and the
        # Phase 4.5 avatar /avatar_set/{short_id} endpoint on the same
        # web.Application. The PCM endpoint forwards into
        # send_pcm_stream, so we hand it the active Gateway instance so
        # it can reach esp32 + tts_lock.
        app = create_capture_app(
            capture_token=self.vision_token,
            pcm_token=self.pcm_token,
            gateway=self,
        )
        self._capture_app = app
        self._http_runner = web.AppRunner(app)
        await self._http_runner.setup()
        site = web.TCPSite(self._http_runner, host, capture_port)
        await site.start()

        if advertise_mdns:
            self._mdns_advertiser = MdnsAdvertiser()
            try:
                await self._mdns_advertiser.start(host=host, port=ws_port, path="/")
            except Exception as exc:  # pragma: no cover - exact zeroconf errors vary by host
                logger.warning("mDNS advertisement failed: %s", exc)
                self._mdns_advertiser = None
        else:
            self._mdns_advertiser = None

        self._running = True
        self._battery_avatar_task = asyncio.create_task(
            self._battery_avatar_loop()
        )
        self._local_ota_task = asyncio.create_task(self._local_ota_server())
        self._start_auto_voice()
        logger.info(
            "Gateway started: WS on %s:%d, capture on %s:%d, vision_url=%s",
            host, ws_port, host, capture_port,
            self.vision_url if self._vision_configured() else "auto",
        )

    async def stop(self) -> None:
        """Stop the gateway."""
        self._stop_auto_voice()
        # Cancel any active pose-stream follower before the rest of the
        # shutdown sequence closes gateway-side services.
        try:
            from .follow_pose_stream import stop_follow

            await stop_follow()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("follow_pose_stream shutdown failed: %s", exc)

        # Likewise cancel any active LED-stream follower so its WiFi
        # power-save lease is released before services close.
        try:
            from .follow_led_stream import stop_follow as stop_led_follow

            await stop_led_follow()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("follow_led_stream shutdown failed: %s", exc)

        try:
            from .beat import stop_beat_mode

            await stop_beat_mode(
                listen_stop_timeout_s=BEAT_MODE_LISTEN_STOP_TIMEOUT_S,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("beat mode shutdown failed: %s", exc)

        self._running = False
        if self._battery_avatar_task is not None:
            self._battery_avatar_task.cancel()
            try:
                await self._battery_avatar_task
            except asyncio.CancelledError:
                pass
            self._battery_avatar_task = None
        if self._local_ota_task is not None:
            self._local_ota_task.cancel()
            try:
                await self._local_ota_task
            except asyncio.CancelledError:
                pass
            self._local_ota_task = None
        if self._local_ota_runner is not None:
            await self._local_ota_runner.cleanup()
            self._local_ota_runner = None
        if self._mdns_advertiser:
            try:
                await self._mdns_advertiser.stop()
            except Exception as exc:  # pragma: no cover - exact zeroconf errors vary by host
                logger.warning("mDNS advertisement shutdown failed: %s", exc)
            finally:
                self._mdns_advertiser = None
        if self._http_runner:
            await self._http_runner.cleanup()
            self._http_runner = None
        self._capture_app = None
        await self.esp32.stop()
        logger.info("Gateway stopped")

    # ---- Phase 4.5 avatar (saiverse-stackchan-addon) ------------------

    def avatar_set_base_url(self, connection: object) -> str:
        """Base URL the device should hit for /avatar_set/{short_id}.

        Reuses vision_url_for so the device reaches this gateway over the
        same network path it already uses for camera POSTs. The trailing
        /capture component is stripped.
        """
        url = self.vision_url_for(connection)
        if url.endswith("/capture"):
            return url[: -len("/capture")]
        return url

    async def load_avatar_set(
        self,
        archive_path: str,
        mode: str,
        timeout: float = 60.0,
        device_id: str | None = None,
    ) -> dict:
        """Stage an avatar set + notify the device + await its reply.

        See docs/intent/stackchan_avatar_pipeline.md §C in the SAIVerse
        repository for the protocol. ``archive_path`` is the path to a
        local file containing the raw RGB565 payload (gateway expects
        the addon to have already converted PNG/PIL output to RGB565).
        ``device_id`` is forwarded to
        :meth:`ESP32Manager.send_avatar_set_fetch`; omitted (None)
        targets the default device exactly as before phase2.
        """
        if self._capture_app is None:
            return {"ok": False, "error": "gateway_not_started"}
        if not os.path.exists(archive_path):
            return {"ok": False, "error": f"archive_not_found: {archive_path}"}

        with open(archive_path, "rb") as f:
            payload = f.read()

        kimg_bytes = 160 * 120 * 2  # 38_400 — matches AvatarSet::kImageBytes
        if mode == "layered":
            faces = layered_face_count(len(payload))
            if faces is None:
                return {
                    "ok": False,
                    "error": (
                        f"size_mismatch: got={len(payload)} for mode=layered "
                        f"(expected 6..16 faces, e.g. "
                        f"{(6 + _AVATAR_EYE_MOUTH_FRAMES) * kimg_bytes} or "
                        f"{(16 + _AVATAR_EYE_MOUTH_FRAMES) * kimg_bytes} bytes)"
                    ),
                }
        elif mode == "matrix":
            if len(payload) != _AVATAR_MATRIX_BYTES:
                return {
                    "ok": False,
                    "error": (
                        f"size_mismatch: got={len(payload)} expected={_AVATAR_MATRIX_BYTES} "
                        f"(mode=matrix; legacy 90 frames)"
                    ),
                }
        else:
            return {"ok": False, "error": f"unknown_mode: {mode}"}

        try:
            short_id, token, sha256 = await stage_avatar_set(
                self._capture_app, mode, payload
            )
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        base_url = self.avatar_set_base_url(self.esp32.connection_for(device_id))
        url = f"{base_url}/avatar_set/{short_id}"
        if device_id is None:
            result = await self.esp32.send_avatar_set_fetch(
                url=url,
                token=token,
                mode=mode,
                checksum=sha256,
                expected_size=len(payload),
                timeout=timeout,
            )
        else:
            result = await self.esp32.send_avatar_set_fetch(
                url=url,
                token=token,
                mode=mode,
                checksum=sha256,
                expected_size=len(payload),
                timeout=timeout,
                device_id=device_id,
            )
        # Surface the staging metadata for caller-side observability.
        result.setdefault("checksum", sha256)
        result["bytes_transferred"] = len(payload) if result.get("ok") else 0
        return result

    async def _autoload_configured_avatar_set(
        self,
        _connection: ESP32Connection,
        device_id: str,
    ) -> None:
        """Reload STACKCHAN_AVATAR_SET_PATH after every device init.

        Custom sets live in PSRAM and vanish on reboot. This hook runs
        on connect — including reconnect after the gateway was already
        up — so the configured face comes back without a manual
        ``load_avatar_set``. The manager runs it in the background, so
        the built-in idle face and ``ESP32 ready`` are not held for the
        transfer. The firmware repaints the current face from the new set
        and replays any ``set_avatar`` it deferred during the transfer, so
        no face is sent from here. Failures are logged. When an avatar set
        is configured, blink is also re-enabled on that device after the
        load attempt (firmware starts with blink off). A replaced or
        disconnected socket does not receive the late blink.
        """
        config = resolve_configured_avatar_set()
        if config is None:
            return
        logger.info(
            "auto-loading avatar set: device=%s path=%s mode=%s timeout=%.0fs",
            device_id,
            config["path"],
            config["mode"],
            config["timeout"],
        )
        result = await self.load_avatar_set(
            config["path"],
            config["mode"],
            config["timeout"],
            device_id=device_id,
        )
        if not self._autoload_still_current(_connection, device_id):
            logger.info(
                "auto-loading avatar set abandoned: device=%s",
                device_id,
            )
            return
        if not result.get("ok"):
            logger.warning(
                "auto-loading avatar set failed: device=%s error=%s",
                device_id,
                result.get("error", result),
            )
        await self._enable_connect_blink(device_id)

    def _autoload_still_current(
        self, connection: ESP32Connection, device_id: str
    ) -> bool:
        """False once this socket has been replaced or disconnected.

        Fakes that do not track connections are treated as still current
        so direct unit tests of this hook keep working.
        """
        check = getattr(self.esp32, "connection_is_current", None)
        if check is None:
            return True
        return bool(check(connection, device_id))

    async def _enable_connect_blink(self, device_id: str) -> None:
        """Turn autonomous blink on after a configured avatar-set autoload."""
        try:
            _result, error = await self.esp32.call_tool(
                "self.display.set_blink",
                {"enabled": True},
                device_id=device_id,
            )
        except Exception as exc:
            logger.warning(
                "auto-enabling blink failed: device=%s error=%s",
                device_id,
                exc,
            )
            return
        if error:
            logger.warning(
                "auto-enabling blink failed: device=%s error=%s",
                device_id,
                error,
            )
            return
        logger.info("auto-enabled blink: device=%s", device_id)

    # ---- Local OTA endpoint (no activation / no firmware update) --------

    async def _handle_local_ota(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"server_time": {"timestamp": int(time.time()), "timezone_offset": 480}}
        )

    async def _local_ota_server(self) -> None:
        """Host the tiny OTA response that bypasses xiaozhi cloud activation.

        Binds only to ``STACKCHAN_LOCAL_OTA_HOST`` (normally the phone hotspot
        address) and retries while that address is not up yet.
        """
        host = os.getenv("STACKCHAN_LOCAL_OTA_HOST", "").strip()
        if not host:
            return
        try:
            port = int(os.getenv("STACKCHAN_LOCAL_OTA_PORT", "8767"))
        except ValueError:
            logger.warning("STACKCHAN_LOCAL_OTA_PORT is invalid; local OTA disabled")
            return
        while self._running:
            app = web.Application()
            app.router.add_route("*", "/{tail:.*}", self._handle_local_ota)
            runner = web.AppRunner(app)
            try:
                await runner.setup()
                site = web.TCPSite(runner, host, port)
                await site.start()
            except asyncio.CancelledError:
                await runner.cleanup()
                raise
            except OSError as exc:
                await runner.cleanup()
                logger.info(
                    "local OTA bind %s:%d failed (%s); retry in 15s",
                    host, port, exc,
                )
                await asyncio.sleep(15)
                continue
            except Exception as exc:
                await runner.cleanup()
                logger.warning("local OTA server failed: %s", exc)
                await asyncio.sleep(15)
                continue
            self._local_ota_runner = runner
            logger.info("local OTA stub listening on http://%s:%d/", host, port)
            return

    # ---- Periodic battery readout / role avatar in the display ----------

    @staticmethod
    def _read_role_avatar_state(path: str) -> str | None:
        if not path:
            return None
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        avatar = data.get("avatar")
        if isinstance(avatar, str) and avatar.strip():
            return avatar.strip()
        return None

    @staticmethod
    def _write_role_avatar_state(path: str, avatar: str) -> None:
        if not path:
            return
        try:
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = f"{path}.tmp-{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(
                    {"avatar": avatar, "updatedAt": int(time.time() * 1000)},
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
                fh.write("\n")
            os.replace(tmp, path)
        except OSError as exc:
            logger.warning("avatar state write failed: %s: %s", path, exc)

    @staticmethod
    def _resolve_role_avatar_map() -> dict[str, dict[str, str]]:
        raw = os.getenv(AVATAR_ROLE_MAP_ENV, "").strip()
        if not raw:
            return {}
        path = os.path.expanduser(raw)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            logger.warning("avatar role map read failed: %s: %s", path, exc)
            return {}
        if not isinstance(data, dict):
            logger.warning("avatar role map is not an object: %s", path)
            return {}
        roles: dict[str, dict[str, str]] = {}
        for role, entry in data.items():
            if not isinstance(role, str) or not role.strip():
                continue
            if not isinstance(entry, dict):
                continue
            script = entry.get("script")
            output = entry.get("out") or entry.get("path")
            if not isinstance(script, str) or not isinstance(output, str):
                logger.warning(
                    "avatar role %r needs string 'script' and 'out'", role
                )
                continue
            script = os.path.expanduser(script)
            output = os.path.expanduser(output)
            if not os.path.isfile(script):
                logger.warning("avatar role %s script missing: %s", role, script)
                continue
            roles[role.strip()] = {"script": script, "path": output}
        return roles

    def _battery_refresh_settings(self):
        """Return (script, interval, avatar_config, role_map) or None."""
        script = os.getenv("STACKCHAN_AVATAR_BATTERY_SCRIPT", "").strip()
        if not script:
            return None
        try:
            interval = float(os.getenv("STACKCHAN_AVATAR_BATTERY_REFRESH_S", "0"))
        except ValueError:
            interval = 0.0
        if interval <= 0:
            return None
        avatar = resolve_configured_avatar_set()
        if avatar is None:
            return None
        return script, max(5.0, interval), avatar, self._resolve_role_avatar_map()

    async def _battery_avatar_loop(self) -> None:
        """Keep the role avatar and its battery readout up to date.

        The xiaozhi status bar is hidden by the full-screen avatar image, so
        each role's generator draws a battery icon into its frames. This loop
        polls ``STACKCHAN_AVATAR_ROLE_STATE`` (voice_state.json) for a role
        change and queries the device every
        ``STACKCHAN_AVATAR_BATTERY_REFRESH_S`` seconds. It regenerates a pack
        only when the active role/avatar, battery level, or external-power
        state changes, then pushes it with the normal avatar-set pipeline.
        A null or unmapped role keeps the current avatar. Takeover on/off is intentionally not consulted: the avatar
        follows the conversation role either way.
        """
        settings = self._battery_refresh_settings()
        if settings is None:
            return
        script, interval, avatar, role_map = settings
        python_bin = os.getenv(
            "STACKCHAN_AVATAR_BATTERY_PYTHON", "/usr/local/bin/python3"
        )
        role_state_path = os.path.expanduser(
            os.getenv("STACKCHAN_AVATAR_ROLE_STATE", "").strip()
            or os.getenv("STACKCHAN_AUTO_VOICE_STATE", "").strip()
        )
        state_path = os.path.expanduser(
            os.getenv("STACKCHAN_AVATAR_STATE", "").strip()
        )
        poll_interval = 0.5
        default_cfg = {"script": script, "path": avatar["path"]}
        active_key = "__default__"
        active = default_cfg
        last_active = self._read_role_avatar_state(state_path)
        if last_active and last_active in role_map:
            active_key = last_active
            active = role_map[last_active]
        last_checked = 0.0
        last_state = None
        force_refresh = True
        if role_map and not role_state_path:
            logger.warning(
                "avatar role map set but no role state file path configured"
            )
        logger.info(
            "avatar refresh started: interval=%.0fs default=%s roles=%s",
            interval, default_cfg["path"], sorted(role_map),
        )

        while self._running:
            try:
                await asyncio.sleep(poll_interval)
                if not self._running:
                    break

                if role_map and role_state_path:
                    try:
                        with open(role_state_path, "r", encoding="utf-8") as fh:
                            role_state = json.load(fh)
                    except (OSError, ValueError):
                        role_state = None
                    role = (
                        role_state.get("role")
                        if isinstance(role_state, dict)
                        else None
                    )
                    if (
                        isinstance(role, str)
                        and role in role_map
                        and role != active_key
                    ):
                        logger.info(
                            "avatar role switch: %s -> %s", active_key, role
                        )
                        active_key = role
                        active = role_map[role]
                        last_state = None
                        force_refresh = True

                now = time.monotonic()
                if not force_refresh and now - last_checked < interval:
                    continue
                device_id = self.esp32.default_device_id
                if device_id is None:
                    continue
                last_checked = now
                force_refresh = False

                result, error = await self.esp32.call_tool(
                    "self.get_device_status", {}, device_id=device_id
                )
                if error:
                    continue
                info = _tool_text_json(result)
                if not isinstance(info, dict):
                    continue
                battery = info.get("battery") or {}
                level = battery.get("level")
                charging = bool(battery.get("charging"))
                if not isinstance(level, (int, float)):
                    continue
                level = int(level)

                # The charger IC reports charging=false when the battery is
                # full, even while external power is still connected. The
                # lightning indicator should follow "plugged in", not just
                # "currently taking charge", so ask the power manager whether
                # the battery is discharging and fall back to charging when
                # that firmware capability is unavailable.
                powered = charging
                power_result, power_error = await self.esp32.call_tool(
                    "self.power.get_external_power_auto_off",
                    {},
                    device_id=device_id,
                )
                if not power_error:
                    power_info = _tool_text_json(power_result)
                    if isinstance(power_info, dict) and isinstance(
                        power_info.get("discharging"), bool
                    ):
                        powered = (not power_info["discharging"]) or charging

                state = (active_key, level, powered)
                if state == last_state:
                    continue

                path = active["path"]
                script = active["script"]
                directory = os.path.dirname(path)
                if directory:
                    os.makedirs(directory, exist_ok=True)
                tmp = f"{path}.tmp"
                args = [
                    python_bin,
                    script,
                    "--battery",
                    str(level),
                    "--out",
                    tmp,
                ]
                if powered:
                    args.append("--charging")
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _out, err = await proc.communicate()
                if proc.returncode != 0:
                    logger.warning(
                        "avatar generator failed rc=%s script=%s: %s",
                        proc.returncode,
                        script,
                        err.decode(errors="replace")[-300:],
                    )
                    continue
                os.replace(tmp, path)

                loaded = await self.load_avatar_set(
                    path,
                    avatar["mode"],
                    max(float(avatar["timeout"]), 60.0),
                    device_id=device_id,
                )
                if not loaded.get("ok"):
                    logger.warning(
                        "avatar refresh load failed: device=%s role=%s error=%s",
                        device_id,
                        active_key,
                        loaded.get("error", loaded),
                    )
                    continue
                await self._enable_connect_blink(device_id)
                last_state = state
                if active_key != "__default__":
                    self._write_role_avatar_state(state_path, active_key)
                logger.info(
                    "avatar refreshed: device=%s avatar=%s level=%d%% "
                    "powered=%s charging=%s",
                    device_id, active_key, level, powered, charging,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("avatar refresh failed: %s", exc)


    # ---- Over-the-air firmware upgrade ---------------------------------

    def _firmware_base_url(self, connection: object) -> str:
        """Base URL the device should GET /firmware/{id} from.

        Prefer the gateway address the device's own WebSocket reached:
        it is on the device's network by construction, whereas
        VISION_URL may point at a public relay (e.g. Tailscale Funnel)
        that the device's OTA client cannot download through.
        """
        return self._connection_base_url(connection) or self.avatar_set_base_url(
            connection
        )

    async def _device_system_info(self, device_id: str) -> dict | None:
        result, error = await self.esp32.call_tool(
            "self.get_system_info", {}, device_id=device_id
        )
        if error:
            return None
        info = _tool_text_json(result)
        return info if isinstance(info, dict) else None

    async def upgrade_firmware(
        self,
        firmware_path: str,
        timeout: float = 180.0,
        device_id: str | None = None,
    ) -> dict:
        """Validate a local xiaozhi.bin, serve it once, and OTA the device.

        Waits for the device to download it, reboot and reconnect, then
        confirms the running app's ELF SHA-256 matches the image.
        """
        path = os.path.expanduser(firmware_path)
        if not os.path.isfile(path):
            return {"ok": False, "error": f"firmware_not_found: {firmware_path}"}
        with open(path, "rb") as f:
            payload = f.read()

        connection = self.esp32.connection_for(device_id)
        if connection is None or not connection.connected:
            # Still validate so a bad file is reported even when offline.
            try:
                validate_firmware_image(payload)
            except FirmwareImageError as exc:
                return {"ok": False, "error": str(exc), "sent_to_device": False}
            return {"ok": False, "error": "no_device_connected", "sent_to_device": False}
        target_id = connection.device_id

        before = await self._device_system_info(target_id)
        board_name = DEFAULT_BOARD_NAME
        if before and isinstance(before.get("board"), dict):
            board_name = before["board"].get("name") or DEFAULT_BOARD_NAME
        try:
            image = validate_firmware_image(payload, board_name=board_name)
        except FirmwareImageError as exc:
            return {"ok": False, "error": str(exc), "sent_to_device": False}
        if self._capture_app is None:
            return {"ok": False, "error": "gateway_not_started", "sent_to_device": False}

        before_app = (before or {}).get("application") or {}
        old_session = connection.session_id
        image_id, fetched = await stage_firmware_image(self._capture_app, payload)
        url = f"{self._firmware_base_url(connection)}/firmware/{image_id}"
        logger.info(
            "OTA upgrade: device=%s image=%s version=%s",
            target_id, image.sha256[:12], image.version,
        )
        base = {
            "device_id": target_id,
            "image": image.as_dict(),
            "before": {
                "version": before_app.get("version"),
                "compile_time": before_app.get("compile_time"),
                "elf_sha256": before_app.get("elf_sha256"),
                "partition": (before or {}).get("ota", {}).get("label"),
            },
        }

        # The device schedules the upgrade on its main loop before the
        # tools/call reply is queued behind it, so the reply usually never
        # arrives (the gateway sees a response timeout while the download
        # is already running). Only an explicit error counts as a refusal;
        # the download itself is the real acknowledgement.
        started = time.monotonic()
        call_task = asyncio.create_task(
            self.esp32.call_tool(
                "self.upgrade_firmware", {"url": url}, device_id=target_id
            )
        )
        fetch_task = asyncio.create_task(fetched.wait())
        try:
            await asyncio.wait(
                {call_task, fetch_task},
                timeout=FIRMWARE_FETCH_TIMEOUT_S,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if call_task.done() and not fetched.is_set():
                result, error = call_task.result()
                timed_out = bool(error) and "Timeout" in str(error.get("message", ""))
                if (error and not timed_out) or (
                    isinstance(result, dict) and result.get("isError")
                ):
                    await unstage_firmware_image(self._capture_app, image_id)
                    msg = error.get("message", str(error)) if error else str(result)
                    return {
                        **base, "ok": False, "sent_to_device": False,
                        "error": f"device_rejected: {msg}",
                    }
            remaining = FIRMWARE_FETCH_TIMEOUT_S - (time.monotonic() - started)
            await asyncio.wait_for(fetched.wait(), max(remaining, 0.1))
        except asyncio.TimeoutError:
            await unstage_firmware_image(self._capture_app, image_id)
            return {
                **base, "ok": False, "sent_to_device": False,
                "error": f"device_did_not_download: no GET on {url.rsplit('/', 1)[0]}/... "
                f"within {FIRMWARE_FETCH_TIMEOUT_S:.0f}s (is the capture port reachable from the device?)",
            }
        finally:
            fetch_task.cancel()
            if not call_task.done():
                call_task.cancel()

        deadline = started + max(timeout, FIRMWARE_FETCH_TIMEOUT_S + 30.0)
        new_conn = None
        while time.monotonic() < deadline:
            c = self.esp32.connection_for(target_id)
            if (
                c is not None and c.connected and c.session_id != old_session
                and c.initialized and c.tools_discovered
            ):
                new_conn = c
                break
            await asyncio.sleep(0.5)
        if new_conn is None:
            still_same = (
                (c := self.esp32.connection_for(target_id)) is not None
                and c.connected and c.session_id == old_session
            )
            return {
                **base, "ok": False, "sent_to_device": True,
                "error": (
                    "upgrade_failed_on_device: device downloaded the image but did not "
                    "reboot (see its screen / serial log); it is still running the old firmware"
                    if still_same else
                    "no_reconnect: device downloaded the image but did not reconnect to this "
                    "gateway in time (it may have joined another gateway via mDNS)"
                ),
            }

        after = await self._device_system_info(target_id)
        after_app = (after or {}).get("application") or {}
        out = {
            **base,
            "sent_to_device": True,
            "after": {
                "version": after_app.get("version"),
                "compile_time": after_app.get("compile_time"),
                "elf_sha256": after_app.get("elf_sha256"),
                "partition": (after or {}).get("ota", {}).get("label"),
            },
            "elapsed_s": round(time.monotonic() - started, 1),
        }
        if after_app.get("elf_sha256") == image.elf_sha256:
            out["ok"] = True
        else:
            out["ok"] = False
            out["error"] = (
                "running_image_mismatch: device rebooted but is not running the new "
                "image (rolled back, or system info unavailable)"
            )
        return out


# Singleton gateway instance, shared between stdio server and ESP32 manager
_gateway: Gateway | None = None


def get_gateway() -> Gateway:
    """Get or create the singleton gateway."""
    global _gateway
    if _gateway is None:
        _gateway = Gateway()
    return _gateway
