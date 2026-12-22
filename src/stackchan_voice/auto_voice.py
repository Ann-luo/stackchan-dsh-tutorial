#!/usr/bin/env python3
"""Local voice loop for StackChan.

Flow:
    StackChan (device-driven listen)
        -> gateway POSTs Ogg/Opus to /voice
        -> this service decodes Opus and calls Aliyun ASR
        -> generic DeepSeek chat reply
        -> DeepSeek TTS
        -> POST PCM to the gateway's /pcm endpoint for playback

The service is intentionally generic (no role files/sessions are touched).
It listens on the hotspot address by default and requires the same bearer
token as the StackChan gateway.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import signal
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from aiohttp import ClientSession, ClientTimeout, web

from minimax_tts import DEFAULT_VOICE as DEFAULT_MINIMAX_VOICE
from minimax_tts import synthesize_minimax
from moss_tts import DEFAULT_VOICE as DEFAULT_MOSS_VOICE
from moss_tts import synthesize_moss
from qwen_tts import DEFAULT_VOICE as DEFAULT_QWEN_VOICE
from qwen_tts import synthesize_qwen
from stackchan_mcp.stt.aliyun_asr import AliyunASREngine
from stackchan_mcp.stt.audio_utils import decode_opus_frames
from stackchan_mcp.tts.deepseek_tts import DeepSeekTTSEngine

logger = logging.getLogger("stackchan_auto_voice")

DEFAULT_HOST = "192.168.1.100"
DEFAULT_PORT = 8768
VOICE_FEATURES = (
    "hands_free",
    "hands_free_prompt_stop",
    "hands_free_stop_ack",
    "hands_free_device_interrupt",
    "hands_free_control_reply",
    "proactive_speak",
)
MAX_SPEAK_CHARS = 200
DEFAULT_LLM_URL = "https://api.deepseek.com/v1/chat/completions"
DEFAULT_LLM_MODEL = "deepseek-chat"
BACKEND_GENERIC = "generic"
BACKEND_DSH = "dsh"
DEFAULT_DSH_URL = "http://127.0.0.1:3080/dsh-voice-bridge-example/say"
DEFAULT_DSH_TOKEN_FILE = "/root/workspace/tools/dsh-voice-bridge/.token"
DEFAULT_DSH_SESSIONS_URL = (
    "http://127.0.0.1:3080/dsh-voice-bridge-example/sessions"
)
DEFAULT_VOICE_STATE_FILE = "/root/workspace/tools/stackchan-mcp/voice_state.json"
DEFAULT_REMOTE_CONTROL_FILE = (
    "/root/workspace/tools/stackchan-mcp/remote_control.json"
)
DEFAULT_TAKEOVER_POLICY_FILE = (
    "/root/workspace/tools/stackchan-mcp/takeover_policy.json"
)
DEFAULT_TOUCH_EVENTS_FILE = (
    "/root/workspace/tools/stackchan-mcp/logs/touch-events.jsonl"
)
DEFAULT_HANDS_FREE_LISTEN_URL = "http://127.0.0.1:8766/hands_free_listen"
DEFAULT_TTS_ENGINE = "deepseek"
DEFAULT_LOCK_FILE = "/tmp/stackchan-auto-voice.lock"
DEFAULT_ROLE_ROUTES = {
    "/workspace/role-a": {"role": "角色A", "engine": "moss"},
    "/workspace/role-b": {"role": "角色B", "engine": "minimax"},
    "/workspace/role-c": {"role": "角色C", "engine": "qwen"},
}


def _local_ipv4_addresses() -> set[str]:
    """Best-effort local IPv4 addresses, used only for bind-address diagnostics."""
    addresses = {"127.0.0.1"}
    try:
        proc = subprocess.run(
            ["hostname", "-I"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        for item in proc.stdout.split():
            if "." in item and not item.startswith("127."):
                addresses.add(item)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            addresses.add(sock.getsockname()[0])
    except OSError:
        pass
    return addresses


def _is_local_bind_host(host: str) -> bool:
    if host in {"0.0.0.0", "::", "localhost"}:
        return True
    return host in _local_ipv4_addresses()


DEFAULT_SYSTEM_PROMPT = (
    "你是一台放在桌上的小机器人，正在通过语音和人聊天。"
    "回答要自然、简短、口语化，通常一到两句话；"
    "不要用列表、标题、表情符号或 Markdown。"
    "不要编造你看到、听到或经历过的事；不知道就说不确定。"
)

QUEUE_KEY = web.AppKey("voice_queue", asyncio.Queue)
SESSION_KEY = web.AppKey("http_session", ClientSession)
WORKER_KEY = web.AppKey("worker_task", asyncio.Task)
STATE_KEY = web.AppKey("voice_state", dict)
TOUCH_WATCHER_KEY = web.AppKey("touch_watcher", asyncio.Task)
REMOTE_WATCH_KEY = web.AppKey("remote_mode_watcher", asyncio.Task)
HANDS_FREE_KEY = web.AppKey("hands_free_state", dict)
HANDS_FREE_TASK_KEY = web.AppKey("hands_free_task", asyncio.Task)
HANDS_FREE_ACK_TASK_KEY = web.AppKey("hands_free_ack_task", asyncio.Task)


def _env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_float(name: str, default: float) -> float:
    raw = _env_str(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("invalid %s=%r, using %s", name, raw, default)
        return default


def _load_local_credentials() -> None:
    """Populate API-key env vars from the DSH credential store if absent.

    Values are read at runtime and never logged. Environment variables
    supplied by the launcher take precedence.
    """
    refs: dict[str, Any] = {}
    candidates = [
        Path(
            _env_str(
                "STACKCHAN_AUTO_CREDENTIALS_FILE",
                "/root/.dsh/.credentials.yaml",
            )
        ),
        Path("/root/.dsh/.credentials.yaml"),
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            import yaml

            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw_refs = data.get("refs")
                if isinstance(raw_refs, dict):
                    refs = raw_refs
                    break
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("could not read credential file %s: %s", path, exc)

    mapping = {
        "STACKCHAN_ALIYUN_ASR_API_KEY": "DSH_MEDIA_ALIYUN_API_KEY",
        "STACKCHAN_DEEPSEEK_API_KEY": "DEEPSEEK_API_KEY",
        "STACKCHAN_TOKEN": "STACKCHAN_TOKEN",
    }
    for target, ref in mapping.items():
        if os.getenv(target):
            continue
        value = refs.get(ref)
        if isinstance(value, str) and value.strip():
            os.environ[target] = value.strip()


def _read_token() -> str:
    token = _env_str("STACKCHAN_AUTO_VOICE_TOKEN")
    if token:
        return token
    token = _env_str("STACKCHAN_TOKEN")
    if token:
        return token

    token_file = Path(
        _env_str(
            "STACKCHAN_AUTO_TOKEN_FILE",
            "/root/workspace/tools/stackchan-mcp/token",
        )
    )
    try:
        return token_file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _tts_voice() -> str:
    return _env_str("STACKCHAN_AUTO_TTS_VOICE") or _env_str(
        "STACKCHAN_DEEPSEEK_TTS_VOICE", "stella"
    )


def _tts_engine() -> str:
    return _env_str("STACKCHAN_AUTO_TTS_ENGINE", DEFAULT_TTS_ENGINE).lower()


def _minimax_voice() -> str:
    return _env_str("STACKCHAN_AUTO_MINIMAX_VOICE", DEFAULT_MINIMAX_VOICE)


def _moss_voice() -> str:
    return _env_str("STACKCHAN_AUTO_MOSS_VOICE", DEFAULT_MOSS_VOICE)


def _qwen_voice() -> str:
    return _env_str("STACKCHAN_AUTO_QWEN_VOICE", DEFAULT_QWEN_VOICE)


def _voice_for_engine(engine: str) -> str:
    if engine == "minimax":
        return _minimax_voice()
    if engine == "moss":
        return _moss_voice()
    if engine == "qwen":
        return _qwen_voice()
    return _tts_voice()


def _active_voice() -> str:
    return _voice_for_engine(_tts_engine())


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _load_role_routes() -> dict[str, dict[str, str]]:
    """Load workspace -> role/engine mapping, falling back to built-ins."""
    path = Path(
        _env_str(
            "STACKCHAN_AUTO_TAKEOVER_POLICY", DEFAULT_TAKEOVER_POLICY_FILE
        )
    )
    raw = _read_json(path)
    routes: dict[str, dict[str, str]] = {}
    if isinstance(raw, dict):
        workspaces = raw.get("workspaces")
        if isinstance(workspaces, dict):
            for workspace, settings in workspaces.items():
                if (
                    not isinstance(workspace, str)
                    or not workspace.startswith("/")
                    or not isinstance(settings, dict)
                ):
                    continue
                engine = settings.get("engine")
                if engine not in {"deepseek", "minimax", "moss", "qwen"}:
                    continue
                role = settings.get("role")
                if not isinstance(role, str) or not role:
                    role = workspace.rsplit("/", 1)[-1]
                routes[workspace] = {"role": role, "engine": engine}
    if not routes:
        routes = {workspace: dict(cfg) for workspace, cfg in DEFAULT_ROLE_ROUTES.items()}
    return routes


def _match_workspace(
    routes: dict[str, dict[str, str]], workspace: str | None
) -> dict[str, str] | None:
    if not isinstance(workspace, str) or not workspace.startswith("/"):
        return None
    best: dict[str, str] | None = None
    for prefix, settings in routes.items():
        if workspace == prefix or workspace.startswith(prefix + "/"):
            if best is None or len(prefix) > len(best["workspace"]):
                best = {"workspace": prefix, **settings}
    return best


def _read_takeover_state() -> dict[str, Any] | None:
    """Read app-driven takeover state; None means no state file (legacy env)."""
    path = Path(_env_str("STACKCHAN_AUTO_VOICE_STATE", DEFAULT_VOICE_STATE_FILE))
    if not path.is_file():
        return None
    raw = _read_json(path)
    if not isinstance(raw, dict):
        return {"invalid": True}
    session_id = raw.get("sessionId")
    if isinstance(session_id, str):
        session_id = session_id.strip() or None
    else:
        session_id = None
    workspace = raw.get("workspace")
    role = raw.get("role")
    return {
        "invalid": False,
        "enabled": raw.get("enabled") is True,
        "session_id": session_id,
        "workspace": workspace if isinstance(workspace, str) else None,
        "role": role if isinstance(role, str) else None,
    }


def _read_remote_control() -> dict[str, Any]:
    """Read the independent 2.16 remote switch (missing file means off)."""
    path = Path(
        _env_str(
            "STACKCHAN_REMOTE_CONTROL", DEFAULT_REMOTE_CONTROL_FILE
        )
    )
    raw = _read_json(path)
    if not isinstance(raw, dict):
        return {"enabled": False, "mode_id": None}
    mode_id = raw.get("modeId")
    return {
        "enabled": raw.get("enabled") is True,
        "mode_id": mode_id.strip() if isinstance(mode_id, str) and mode_id.strip() else None,
    }


def _remote_control_enabled() -> bool:
    return _read_remote_control().get("enabled") is True


async def _fetch_session_workspace(
    session: ClientSession, session_id: str
) -> str | None:
    """Resolve a session's cwd via the existing DSH voice bridge."""
    token = _dsh_token()
    if not token:
        return None
    url = _env_str(
        "STACKCHAN_AUTO_DSH_SESSIONS_URL", DEFAULT_DSH_SESSIONS_URL
    )
    try:
        async with session.get(
            url,
            headers={"x-voice-bridge-token": token},
            timeout=ClientTimeout(total=10),
        ) as resp:
            if resp.status != 200:
                logger.warning(
                    "session lookup failed: HTTP %s", resp.status
                )
                return None
            data = json.loads(await resp.text())
    except Exception as exc:
        logger.warning("session lookup failed: %s", exc)
        return None
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, list):
        return None
    for row in sessions:
        if not isinstance(row, dict):
            continue
        if row.get("sessionId") != session_id and row.get("id") != session_id:
            continue
        cwd = row.get("cwd")
        if isinstance(cwd, str) and cwd.startswith("/"):
            return cwd
    return None


async def _resolve_route(session: ClientSession) -> dict[str, Any]:
    """Resolve the current voice target from takeover state or legacy env."""
    if _remote_control_enabled():
        return {"active": False, "reason": "remote-control"}
    takeover = _read_takeover_state()
    if takeover is not None:
        if takeover.get("invalid"):
            return {"active": False, "reason": "invalid-state"}
        if not takeover.get("enabled"):
            return {"active": False, "reason": "takeover-off"}
        session_id = takeover.get("session_id")
        if not session_id:
            return {"active": False, "reason": "no-current-session"}
        workspace = await _fetch_session_workspace(session, session_id)
        if not workspace:
            workspace = takeover.get("workspace")
        routes = _load_role_routes()
        match = _match_workspace(routes, workspace)
        if match is None:
            return {
                "active": False,
                "reason": "not-a-role",
                "session_id": session_id,
                "workspace": workspace,
            }
        engine = match["engine"]
        return {
            "active": True,
            "source": "takeover",
            "backend": BACKEND_DSH,
            "session_id": session_id,
            "workspace": match["workspace"],
            "role": match["role"],
            "tts_engine": engine,
            "voice": _voice_for_engine(engine),
        }

    backend = _env_str("STACKCHAN_AUTO_BACKEND", BACKEND_GENERIC).lower()
    session_id = (
        _env_str("STACKCHAN_AUTO_DSH_SESSION")
        if backend == BACKEND_DSH
        else None
    )
    if backend == BACKEND_DSH and not session_id:
        return {"active": False, "reason": "dsh-session-unset"}
    engine = _tts_engine()
    return {
        "active": True,
        "source": "env",
        "backend": backend,
        "session_id": session_id,
        "workspace": None,
        "role": None,
        "tts_engine": engine,
        "voice": _voice_for_engine(engine),
    }


def _dsh_token() -> str:
    token = _env_str("STACKCHAN_AUTO_DSH_TOKEN")
    if token:
        return token
    path = Path(
        _env_str("STACKCHAN_AUTO_DSH_TOKEN_FILE", DEFAULT_DSH_TOKEN_FILE)
    )
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _arm_parent_death_signal() -> None:
    """Ask Linux to SIGTERM us if the launching gateway dies."""
    enabled = _env_str("STACKCHAN_AUTO_PARENT_WATCH").lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return
    parent = os.getppid()
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        # PR_SET_PDEATHSIG = 1; SIGTERM is 15. Keep the call signature
        # varargs-safe so this works across libc implementations.
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)
        if os.getppid() != parent:
            os.kill(os.getpid(), signal.SIGTERM)
    except Exception as exc:
        logger.warning("could not arm parent-death signal: %s", exc)


def _acquire_single_instance() -> Any | None:
    """Hold an exclusive flock for the lifetime of the process.

    If another instance is just shutting down (for example during a gateway
    hot reload), wait a few seconds for it to release the lock instead of
    exiting immediately and leaving no voice service behind.
    """
    path = Path(_env_str("STACKCHAN_AUTO_VOICE_LOCK", DEFAULT_LOCK_FILE))
    try:
        import fcntl

        deadline = time.monotonic() + 8.0
        while True:
            handle = open(path, "a+", encoding="utf-8")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.5)
                continue
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return handle
    except Exception as exc:
        logger.warning("single-instance lock unavailable: %s", exc)
        # Continue without the lock rather than silently disabling the voice
        # service if the platform has no flock support.
        return open(os.devnull, "r+", encoding="utf-8")


def extract_opus_frames(ogg: bytes) -> list[bytes]:
    """Extract Opus packets from the Ogg container emitted by the gateway."""
    if not ogg:
        raise ValueError("empty Ogg payload")

    packets: list[bytes] = []
    current = bytearray()
    pos = 0
    total = len(ogg)

    while pos < total:
        if total - pos < 27 or ogg[pos : pos + 4] != b"OggS":
            raise ValueError(f"invalid Ogg page at offset {pos}")
        if ogg[pos + 4] != 0:
            raise ValueError("unsupported Ogg stream structure version")

        page_segments = ogg[pos + 26]
        table_start = pos + 27
        table_end = table_start + page_segments
        if table_end > total:
            raise ValueError("truncated Ogg segment table")

        segments = ogg[table_start:table_end]
        body_len = sum(segments)
        body_start = table_end
        body_end = body_start + body_len
        if body_end > total:
            raise ValueError("truncated Ogg page body")

        body = ogg[body_start:body_end]
        offset = 0
        for seg_len in segments:
            current.extend(body[offset : offset + seg_len])
            offset += seg_len
            if seg_len < 255:
                packets.append(bytes(current))
                current.clear()
        pos = body_end

    # The gateway writes an OpusHead packet followed by OpusTags. Keep the
    # first two packets only when they are actually the standard headers.
    if packets and packets[0].startswith(b"OpusHead"):
        packets = packets[1:]
    if packets and packets[0].startswith(b"OpusTags"):
        packets = packets[1:]
    return packets


def _decoded_pcm(ogg: bytes) -> bytes:
    frames = extract_opus_frames(ogg)
    if not frames:
        raise ValueError("no Opus audio packets in Ogg payload")
    return decode_opus_frames(frames)


def _log_preview(label: str, value: str, limit: int = 200) -> None:
    if os.getenv("STACKCHAN_AUTO_LOG_TEXT", "1").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        logger.info("%s: (%d chars, text logging disabled)", label, len(value))
        return
    preview = value.replace("\n", " ")
    if len(preview) > limit:
        preview = preview[:limit] + "…"
    logger.info("%s (%d chars): %s", label, len(value), preview)


async def _ask_llm(
    session: ClientSession,
    history: list[dict[str, str]],
    user_text: str,
) -> str:
    url = _env_str("STACKCHAN_AUTO_LLM_URL", DEFAULT_LLM_URL)
    model = _env_str("STACKCHAN_AUTO_LLM_MODEL", DEFAULT_LLM_MODEL)
    api_key = _env_str("STACKCHAN_DEEPSEEK_API_KEY") or _env_str("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("auto voice: missing DeepSeek API key")

    system_prompt = _env_str("STACKCHAN_AUTO_SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT)
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "temperature": 0.8,
        "max_tokens": 160,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    timeout = ClientTimeout(total=_env_float("STACKCHAN_AUTO_LLM_TIMEOUT", 30))
    try:
        async with session.post(url, headers=headers, json=payload, timeout=timeout) as resp:
            raw = await resp.text()
            if resp.status != 200:
                raise RuntimeError(
                    f"auto voice: LLM HTTP {resp.status}: {raw[:200]}"
                )
            data = json.loads(raw)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"auto voice: LLM request failed: {exc}") from exc

    try:
        reply = data["choices"][0]["message"]["content"]
    except Exception as exc:
        raise RuntimeError(
            f"auto voice: LLM response has no message: {str(data)[:200]}"
        ) from exc
    if not isinstance(reply, str) or not reply.strip():
        raise RuntimeError("auto voice: LLM returned an empty reply")
    return " ".join(reply.strip().split())


async def _ask_dsh_inner(
    session: ClientSession, user_text: str, session_id: str
) -> str:
    """Send one transcribed utterance to a DSH session via the local bridge."""
    if not session_id:
        raise RuntimeError("auto voice: DSH session id is empty")
    token = _dsh_token()
    if not token:
        raise RuntimeError("auto voice: missing DSH voice bridge token")

    url = _env_str("STACKCHAN_AUTO_DSH_URL", DEFAULT_DSH_URL)
    timeout_s = _env_float("STACKCHAN_AUTO_DSH_TIMEOUT", 180)
    timeout_ms = max(5_000, min(300_000, int(timeout_s * 1000)))
    payload = {
        "sessionId": session_id,
        "text": user_text,
        "timeoutMs": timeout_ms,
    }
    headers = {
        "x-voice-bridge-token": token,
        "Content-Type": "application/json",
    }
    try:
        async with session.post(
            url,
            headers=headers,
            json=payload,
            timeout=ClientTimeout(total=timeout_s + 20),
        ) as resp:
            raw = await resp.text()
            if resp.status != 200:
                raise RuntimeError(
                    f"auto voice: DSH bridge HTTP {resp.status}: {raw[:200]}"
                )
            data = json.loads(raw)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"auto voice: DSH bridge failed: {exc}") from exc

    if not isinstance(data, dict) or not data.get("ok"):
        error = data.get("error") if isinstance(data, dict) else data
        raise RuntimeError(
            f"auto voice: DSH bridge returned an error: {str(error)[:200]}"
        )
    reply = data.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        raise RuntimeError("auto voice: DSH session returned an empty reply")
    return " ".join(reply.strip().split())


_DSH_VOICE_TURN: dict[str, Any] = {"waiting": False, "session_id": None}


async def _ask_dsh(
    session: ClientSession, user_text: str, session_id: str
) -> str:
    """Ask DSH and mark that a voice-bridge turn is in flight.

    The takeover plugin queries /health before treating a matching user
    message as a typed control command. While this flag is set for the
    session, the message came from the voice bridge and must be handled by
    the voice loop itself (so the role's spoken reply is not cut off).
    """
    _DSH_VOICE_TURN["waiting"] = True
    _DSH_VOICE_TURN["session_id"] = session_id or None
    try:
        return await _ask_dsh_inner(session, user_text, session_id)
    finally:
        _DSH_VOICE_TURN["waiting"] = False
        _DSH_VOICE_TURN["session_id"] = None


async def _push_pcm(
    session: ClientSession,
    pcm: bytes,
    *,
    token: str,
) -> dict[str, Any]:
    url = _env_str(
        "STACKCHAN_AUTO_PCM_URL",
        "http://127.0.0.1:8766/pcm",
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Sample-Rate": "16000",
        "X-Channels": "1",
        "X-Message-Id": f"auto-{int(time.time() * 1000)}",
        "Content-Type": "application/octet-stream",
    }
    timeout = ClientTimeout(total=_env_float("STACKCHAN_AUTO_PLAYBACK_TIMEOUT", 180))
    async with session.post(url, data=pcm, headers=headers, timeout=timeout) as resp:
        raw = await resp.text()
        if resp.status != 200:
            raise RuntimeError(
                f"auto voice: PCM push HTTP {resp.status}: {raw[:200]}"
            )
        try:
            return json.loads(raw)
        except Exception:
            return {"raw": raw[:200]}


def _touch_prompt(event: dict[str, Any]) -> str | None:
    subtype = str(event.get("subtype") or "").strip().lower()
    if subtype == "tap":
        return "（用户轻轻拍了拍你的头）"
    if subtype == "stroke":
        return "（用户的手顺着你的头轻轻摸了摸）"
    return None


async def _synthesize_reply(reply: str, tts_engine: str) -> bytes:
    if tts_engine == "minimax":
        return await synthesize_minimax(reply, voice_id=_minimax_voice())
    if tts_engine == "moss":
        return await synthesize_moss(reply, voice_id=_moss_voice())
    if tts_engine == "qwen":
        return await synthesize_qwen(reply, voice=_qwen_voice())
    if tts_engine == "deepseek":
        tts = DeepSeekTTSEngine()
        return await tts.synthesize(reply, speaker_name=_tts_voice())
    raise RuntimeError(f"auto voice: unknown TTS engine {tts_engine!r}")


async def _process_touch(
    session: ClientSession,
    event: dict[str, Any],
    token: str,
    app: web.Application,
) -> None:
    """Make the current takeover role respond to a head touch with a voice line."""
    if _remote_control_enabled():
        logger.info("ignored touch: 2.16 remote control is on")
        return
    state: dict[str, bool] = app[STATE_KEY]
    queue: asyncio.Queue[bytes] = app[QUEUE_KEY]
    if state["busy"] or not queue.empty():
        logger.info("ignored touch while another reply is busy")
        return

    subtype = str(event.get("subtype") or "").strip().lower()
    prompt = _touch_prompt(event)
    if prompt is None:
        logger.info("ignored touch: unsupported subtype %r", subtype)
        return

    state["busy"] = True
    try:
        route = await _resolve_route(session)
        if not route.get("active") or not route.get("role"):
            logger.info(
                "ignored touch: no active role (reason=%s workspace=%s)",
                route.get("reason", "inactive"),
                route.get("workspace"),
            )
            return

        logger.info(
            "touch event: subtype=%s duration_ms=%s role=%s session=%s",
            subtype,
            event.get("duration_ms"),
            route.get("role"),
            route.get("session_id"),
        )
        started = time.monotonic()
        try:
            reply = await _ask_dsh(session, prompt, route["session_id"])
        except Exception as exc:
            logger.warning("touch reply generation failed: %s", exc)
            reply = _env_str("STACKCHAN_TOUCH_FALLBACK_TEXT", "嗯，我感受到了。")
        _log_preview("touch reply", reply)

        tts_engine = route.get("tts_engine") or _tts_engine()
        pcm_out = await _synthesize_reply(reply, tts_engine)
        if _remote_control_enabled():
            logger.info("touch reply skipped: 2.16 remote control turned on")
            return
        result = await _push_pcm(session, pcm_out, token=token)
        logger.info(
            "played touch reply: role=%s %.2fs audio, frames=%s, total=%.2fs",
            route.get("role"),
            len(pcm_out) / 2 / 16000,
            result.get("frame_count", "?"),
            time.monotonic() - started,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("touch processing failed: %s", exc)
    finally:
        state["busy"] = False


async def _watch_touches(
    session: ClientSession,
    token: str,
    app: web.Application,
) -> None:
    """Tail the gateway touch JSONL log and react once per touch burst."""
    path = Path(
        _env_str("STACKCHAN_TOUCH_EVENTS_FILE", DEFAULT_TOUCH_EVENTS_FILE)
    )
    gate_after = time.time() - 0.5
    inode: int | None = None
    offset = 0
    partial = b""
    logger.info("touch watcher started: %s", path)
    while True:
        try:
            await asyncio.sleep(0.25)
            try:
                stat = path.stat()
            except FileNotFoundError:
                inode = None
                offset = 0
                partial = b""
                continue
            if inode != stat.st_ino or stat.st_size < offset:
                inode = stat.st_ino
                offset = 0
                partial = b""
            if stat.st_size <= offset:
                continue
            with path.open("rb") as handle:
                handle.seek(offset)
                chunk = handle.read()
            offset += len(chunk)
            data = partial + chunk
            lines = data.split(b"\n")
            partial = lines.pop()
            for raw_line in lines:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except Exception:
                    logger.warning("touch watcher: skipped malformed line")
                    continue
                if not isinstance(event, dict) or event.get("event_type") != "touch":
                    continue
                event_ts = event.get("ts_unix")
                if not isinstance(event_ts, (int, float)) or event_ts < gate_after:
                    continue
                await _process_touch(session, event, token, app)
                # Ignore touches that arrived during this reply, and older
                # backlog lines; the next touch after the reply starts fresh.
                gate_after = time.time()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("touch watcher failed: %s", exc)
            await asyncio.sleep(1.0)


async def _watch_remote_mode(app: web.Application) -> None:
    """Mute hands-free as soon as the independent 2.16 remote switch turns on."""
    previous = _remote_control_enabled()
    logger.info("remote control watcher started: enabled=%s", previous)
    while True:
        try:
            await asyncio.sleep(0.5)
            enabled = _remote_control_enabled()
            if enabled == previous:
                continue
            previous = enabled
            hs = app.get(HANDS_FREE_KEY)
            if enabled:
                logger.info(
                    "2.16 remote control enabled: StackChan voice muted; stopping hands-free"
                )
                if isinstance(hs, dict):
                    hs["armed"] = False
                    stop_event = hs.get("stop_event")
                    if isinstance(stop_event, asyncio.Event):
                        stop_event.set()
            else:
                logger.info(
                    "2.16 remote control disabled: StackChan voice available again"
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("remote control watcher failed: %s", exc)
            await asyncio.sleep(1.0)


_HANDS_FREE_START_WORDS = (
    "开启主动听",
    "打开主动听",
    "开始主动听",
    "开启主动聆听",
    "开主动听",
)
_HANDS_FREE_STOP_WORDS = (
    "关闭主动听",
    "关掉主动听",
    "停止主动听",
    "停止主动聆听",
    "别听了",
    "不要听了",
    "不用听了",
    "先别听了",
)


def _compact_command_text(value: str) -> str:
    return re.sub(r"[\s,，。.!！?？、;；:：\"'“”‘’]+", "", value.lower())


def _is_hands_free_start_command(text: str) -> bool:
    compact = _compact_command_text(text)
    return any(word in compact for word in _HANDS_FREE_START_WORDS)


def _is_hands_free_stop_command(text: str) -> bool:
    compact = _compact_command_text(text)
    return any(word in compact for word in _HANDS_FREE_STOP_WORDS)


_SHORT_INTERJECTION_CHARS = frozenset(
    "嗯哦噢喔啊呀哇呜诶欸呃额唔哎唉嘿哼哈呵喂呐嘛哟呦咦噫"
)


def _is_short_interjection(text: str) -> bool:
    """Return True for a bare one- or two-character interjection.

    Background noise (for example a hairdryer) often lands in Qwen3-ASR as
    a lone 哇/哦/呜. Dropping only such short, content-free results keeps
    real speech intact while preventing those noise tokens from becoming a
    user turn in the role's session.
    """
    compact = re.sub(r"[\W_]+", "", text or "")
    return (
        0 < len(compact) <= 2
        and all(ch in _SHORT_INTERJECTION_CHARS for ch in compact)
    )


def _hands_free_post_playback_delay_s(audio_seconds: float) -> float:
    """Give the device's decode queue time to drain before the next listen.

    /pcm returns once the last Opus frame is pushed, not when the device
    finishes playing it.  Starting a new listen resets the firmware's
    decode queue, so a short fixed delay can cut off the tail of a long
    reply when the device lags behind.  Keep the normal 0.6 s turn-around
    for short replies; add a larger tail-drain margin for longer replies,
    where device playback lag / firmware stalls have been observed.
    """
    base = _env_float("STACKCHAN_HANDS_FREE_POST_PLAYBACK_DELAY_S", 0.6)
    if base < 0:
        base = 0.0
    extra = min(3.0, max(0.0, audio_seconds - 4.0) * 0.4)
    return base + extra


async def _gateway_listen_utterance(
    session: ClientSession, token: str
) -> dict[str, Any]:
    url = _env_str(
        "STACKCHAN_HANDS_FREE_LISTEN_URL", DEFAULT_HANDS_FREE_LISTEN_URL
    )
    timeout_s = _env_float("STACKCHAN_HANDS_FREE_HTTP_TIMEOUT", 45.0)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with session.post(
            url,
            headers=headers,
            timeout=ClientTimeout(total=timeout_s),
        ) as resp:
            raw = await resp.text()
            if resp.status != 200:
                raise RuntimeError(
                    f"hands-free listen HTTP {resp.status}: {raw[:200]}"
                )
            data = json.loads(raw)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"hands-free listen failed: {exc}") from exc
    if not isinstance(data, dict) or not data.get("ok"):
        raise RuntimeError("hands-free listen returned an error")
    return data


def _gateway_wifi_hold_url() -> str:
    url = _env_str(
        "STACKCHAN_HANDS_FREE_LISTEN_URL", DEFAULT_HANDS_FREE_LISTEN_URL
    )
    suffix = "/hands_free_listen"
    if url.endswith(suffix):
        return url[: -len(suffix)] + "/hands_free_wifi_hold"
    return ""


_wifi_hold_desired: bool | None = None
_wifi_hold_applied: bool | None = None
_wifi_hold_task: asyncio.Task | None = None


async def _post_wifi_hold(
    session: ClientSession, token: str, hold: bool
) -> bool:
    url = _gateway_wifi_hold_url()
    if not url:
        return True
    try:
        async with session.post(
            url,
            json={"hold": bool(hold)},
            headers={"Authorization": f"Bearer {token}"},
            timeout=ClientTimeout(total=12),
        ) as resp:
            raw = await resp.text()
            ok = False
            try:
                data = json.loads(raw)
                ok = bool(data.get("ok")) and bool(data.get("held")) == bool(hold)
            except Exception:
                ok = resp.status == 200
            logger.info(
                "hands-free wifi hold %s: HTTP %s %s",
                hold,
                resp.status,
                raw[:160],
            )
            return ok
    except Exception as exc:
        logger.warning("hands-free wifi hold %s failed: %r", hold, exc)
        return False


async def _wifi_hold_worker(session: ClientSession, token: str) -> None:
    global _wifi_hold_applied
    while True:
        desired = _wifi_hold_desired
        if desired is None or desired == _wifi_hold_applied:
            return
        if getattr(session, "closed", False):
            logger.warning("hands-free wifi hold worker stopped: session closed")
            return
        ok = await _post_wifi_hold(session, token, bool(desired))
        if ok:
            _wifi_hold_applied = bool(desired)
        else:
            await asyncio.sleep(1.0)


def _request_wifi_hold(
    session: ClientSession, token: str, hold: bool
) -> None:
    """Schedule hold on/off in the background; never block listening."""
    global _wifi_hold_desired, _wifi_hold_task
    _wifi_hold_desired = bool(hold)
    if _wifi_hold_task is None or _wifi_hold_task.done():
        _wifi_hold_task = asyncio.create_task(
            _wifi_hold_worker(session, token)
        )


async def _hands_free_listen_or_stop(
    session: ClientSession, token: str, stop_event: asyncio.Event
) -> dict[str, Any] | None:
    """Wait for one utterance, but let a stop request cancel the capture.

    Cancelling this client request closes the gateway's capture handler,
    whose ``finally`` sends listen.stop to the robot. Replies already being
    generated or played are not interrupted; the loop checks the stop event
    before waiting for the next utterance.
    """
    if stop_event.is_set():
        return None
    listen_task = asyncio.create_task(_gateway_listen_utterance(session, token))
    stop_task = asyncio.create_task(stop_event.wait())
    try:
        done, _pending = await asyncio.wait(
            {listen_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if stop_task in done:
            listen_task.cancel()
            try:
                await listen_task
            except (asyncio.CancelledError, Exception):
                pass
            return None
        return listen_task.result()
    finally:
        if not stop_task.done():
            stop_task.cancel()
        try:
            await stop_task
        except (asyncio.CancelledError, Exception):
            pass
        if not listen_task.done():
            listen_task.cancel()
            try:
                await listen_task
            except (asyncio.CancelledError, Exception):
                pass


async def _hands_free_loop(
    session: ClientSession, token: str, app: web.Application
) -> None:
    hs: dict[str, Any] = app[HANDS_FREE_KEY]
    stop_event: asyncio.Event = hs["stop_event"]
    state: dict[str, bool] = app[STATE_KEY]
    queue: asyncio.Queue[bytes] = app[QUEUE_KEY]
    engaged = False
    active_session: str | None = None
    stall_count = 0
    try:
        while hs.get("armed"):
            if _remote_control_enabled():
                logger.info("hands-free stopped: 2.16 remote control is on")
                break
            route = await _resolve_route(session)
            if not route.get("active") or not route.get("role"):
                if engaged:
                    logger.info(
                        "hands-free stopped: current chat is no longer a role"
                    )
                    break
                hs["status"] = "waiting-role"
                await asyncio.sleep(0.5)
                continue
            if engaged and route.get("session_id") != active_session:
                logger.info("hands-free stopped: current session changed")
                break
            if not engaged:
                if state["busy"] or not queue.empty():
                    await asyncio.sleep(0.2)
                    continue
                engaged = True
                active_session = route.get("session_id")
                state["busy"] = True
                hs["engaged"] = True
                hs["role"] = route.get("role")
                hs["session_id"] = active_session
                logger.info(
                    "hands-free engaged: role=%s session=%s",
                    route.get("role"),
                    active_session,
                )
                _request_wifi_hold(session, token, True)

            hs["status"] = "listening"
            try:
                result = await _hands_free_listen_or_stop(
                    session, token, stop_event
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if "another recording slot is active" in str(exc):
                    # A device-driven (screen-tap) recording grabbed the mic
                    # while hands-free was retrying. Treat that as the user
                    # taking over / stopping hands-free instead of spinning
                    # on 409 until the recording times out.
                    logger.info(
                        "hands-free stopped: microphone busy with a device recording"
                    )
                    break
                logger.warning("hands-free listen failed: %s", exc)
                await asyncio.sleep(1.0)
                continue
            if result is None:
                logger.info(
                    "hands-free stopped: stop requested while listening"
                )
                break
            if result.get("interrupted"):
                logger.info(
                    "hands-free stopped: microphone was taken over (%s)",
                    result.get("reason", "interrupted"),
                )
                hs["armed"] = False
                break
            if not hs.get("armed"):
                break

            if _remote_control_enabled():
                logger.info("hands-free stopped: 2.16 remote control is on")
                break
            route_now = await _resolve_route(session)
            if (
                not route_now.get("active")
                or not route_now.get("role")
                or route_now.get("session_id") != active_session
            ):
                logger.info(
                    "hands-free stopped: current session changed while listening"
                )
                break
            if not result.get("speech"):
                if result.get("reason") == "stalled":
                    base_delay = max(
                        0.0,
                        _env_float(
                            "STACKCHAN_HANDS_FREE_STALL_RETRY_DELAY_S", 0.8
                        ),
                    )
                    retry_delay = min(
                        2.0, base_delay * (1.5 ** min(stall_count, 4))
                    )
                    stall_count += 1
                    logger.info(
                        "hands-free audio stalled; retrying in %.1fs (attempt %d)",
                        retry_delay,
                        stall_count,
                    )
                    await asyncio.sleep(retry_delay)
                else:
                    stall_count = 0
                continue

            stall_count = 0
            pcm = base64.b64decode(str(result.get("pcm") or ""))
            if len(pcm) < 2 * 16000 * 0.2:
                continue
            hs["status"] = "recognizing"
            try:
                asr = AliyunASREngine()
                asr_result = await asr.transcribe(
                    pcm,
                    language=_env_str("STACKCHAN_AUTO_ASR_LANGUAGE", "zh"),
                )
                user_text = str(asr_result.get("text") or "").strip()
            except Exception as exc:
                logger.warning("hands-free ASR failed: %s", exc)
                continue
            if not user_text:
                continue
            if _is_short_interjection(user_text):
                logger.info(
                    "hands-free ignored short interjection: %s", user_text
                )
                continue
            _log_preview("hands-free heard", user_text)
            stop_after = _is_hands_free_stop_command(user_text)

            hs["status"] = "thinking"
            try:
                reply = await _ask_dsh(session, user_text, active_session)
            except Exception as exc:
                logger.warning("hands-free reply failed: %s", exc)
                reply = _env_str(
                    "STACKCHAN_HANDS_FREE_FALLBACK_TEXT", "嗯，我在。"
                )
            _log_preview("hands-free reply", reply)
            tts_engine = route_now.get("tts_engine") or _tts_engine()
            pcm_out = await _synthesize_reply(reply, tts_engine)
            if _remote_control_enabled():
                logger.info("hands-free reply skipped: 2.16 remote control is on")
                break
            result2 = await _push_pcm(session, pcm_out, token=token)
            logger.info(
                "hands-free played reply: role=%s %.2fs audio, frames=%s",
                route_now.get("role"),
                len(pcm_out) / 2 / 16000,
                result2.get("frame_count", "?"),
            )
            if stop_after:
                hs["armed"] = False
                logger.info("hands-free stopped by voice command")
                break
            await asyncio.sleep(
                _hands_free_post_playback_delay_s(
                    len(pcm_out) / 2 / 16000
                )
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("hands-free loop failed: %s", exc)
    finally:
        if engaged:
            state["busy"] = False
        hs["armed"] = False
        hs["engaged"] = False
        hs["status"] = "stopped"
        hs["role"] = None
        hs["session_id"] = None
        _request_wifi_hold(session, token, False)
        logger.info("hands-free loop ended")


def _arm_hands_free(app: web.Application) -> None:
    hs: dict[str, Any] = app[HANDS_FREE_KEY]
    stop_event = hs.get("stop_event")
    if isinstance(stop_event, asyncio.Event):
        stop_event.clear()
    hs["armed"] = True
    session = app.get(SESSION_KEY)
    token = app.get("token")
    if session is not None and token:
        _request_wifi_hold(session, token, True)
    task: asyncio.Task | None = app.get(HANDS_FREE_TASK_KEY)
    if task is None or task.done():
        session = app.get(SESSION_KEY)
        token = app.get("token")
        if session is None or not token:
            raise RuntimeError("auto voice session is not ready")
        app[HANDS_FREE_TASK_KEY] = asyncio.create_task(
            _hands_free_loop(session, token, app)
        )
    else:
        hs["status"] = hs.get("status") or "armed"
    logger.info("hands-free armed")


async def _process_capture(
    session: ClientSession,
    ogg: bytes,
    history: list[dict[str, str]],
    token: str,
    app: web.Application | None = None,
) -> None:
    route = await _resolve_route(session)
    if not route.get("active"):
        logger.info(
            "ignored capture: %s (session=%s workspace=%s)",
            route.get("reason", "inactive"),
            route.get("session_id"),
            route.get("workspace"),
        )
        return
    logger.info(
        "voice route: source=%s session=%s role=%s engine=%s",
        route.get("source"),
        route.get("session_id"),
        route.get("role"),
        route.get("tts_engine"),
    )
    started = time.monotonic()
    pcm = _decoded_pcm(ogg)
    min_seconds = _env_float("STACKCHAN_AUTO_MIN_AUDIO_S", 0.3)
    if len(pcm) / 2 / 16000 < min_seconds:
        logger.info(
            "capture too short (%.2fs), skipped", len(pcm) / 2 / 16000
        )
        return

    asr = AliyunASREngine()
    language = _env_str("STACKCHAN_AUTO_ASR_LANGUAGE", "zh")
    asr_result = await asr.transcribe(pcm, language=language)
    user_text = str(asr_result.get("text") or "").strip()
    if not user_text:
        logger.info("ASR returned no text, skipped")
        return
    _log_preview("heard", user_text)
    if _is_short_interjection(user_text):
        logger.info("ignored short interjection: %s", user_text)
        return

    backend = route.get("backend", BACKEND_GENERIC)
    if backend == BACKEND_DSH:
        reply = await _ask_dsh(session, user_text, route["session_id"])
    else:
        reply = await _ask_llm(session, history, user_text)
    _log_preview("reply", reply)

    tts_engine = route.get("tts_engine") or _tts_engine()
    pcm_out = await _synthesize_reply(reply, tts_engine)
    if _remote_control_enabled():
        logger.info("capture reply skipped: 2.16 remote control turned on")
        return
    result = await _push_pcm(session, pcm_out, token=token)
    logger.info(
        "played reply: %.2fs audio, frames=%s, total=%.2fs",
        len(pcm_out) / 2 / 16000,
        result.get("frame_count", "?"),
        time.monotonic() - started,
    )
    if (
        app is not None
        and route.get("active")
        and route.get("role")
        and _is_hands_free_start_command(user_text)
    ):
        try:
            _arm_hands_free(app)
            logger.info("hands-free arm requested by voice")
        except Exception as exc:
            logger.warning("hands-free arm failed: %s", exc)

    if backend != BACKEND_DSH:
        history.append({"role": "user", "content": user_text})
        history.append({"role": "assistant", "content": reply})
        max_messages = int(_env_float("STACKCHAN_AUTO_HISTORY_MESSAGES", 8))
        if max_messages > 0 and len(history) > max_messages:
            del history[: len(history) - max_messages]


async def _worker(
    queue: asyncio.Queue[bytes],
    session: ClientSession,
    token: str,
    app: web.Application,
) -> None:
    history: list[dict[str, str]] = []
    state: dict[str, bool] = app[STATE_KEY]
    while True:
        ogg = await queue.get()
        state["busy"] = True
        try:
            await _process_capture(session, ogg, history, token, app)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("capture processing failed: %s", exc)
        finally:
            state["busy"] = False
            queue.task_done()


async def _handle_voice(request: web.Request) -> web.Response:
    token: str = request.app["token"]
    auth = request.headers.get("Authorization", "")
    if token and auth != f"Bearer {token}":
        logger.warning("voice upload auth rejected from %s", request.remote)
        return web.json_response({"error": "Unauthorized"}, status=401)

    try:
        body = await request.read()
    except Exception as exc:
        return web.json_response(
            {"error": f"could not read body: {exc}"}, status=400
        )
    if not body.startswith(b"OggS"):
        return web.json_response({"error": "expected Ogg/Opus audio"}, status=400)

    if _remote_control_enabled():
        logger.info("ignored capture: 2.16 remote control is on")
        return web.json_response({"ok": True, "ignored": "remote-control"})
    takeover = _read_takeover_state()
    if takeover is not None and (
        takeover.get("invalid")
        or not takeover.get("enabled")
        or not takeover.get("session_id")
    ):
        logger.info("ignored capture: takeover is off or has no current session")
        return web.json_response({"ok": True, "ignored": "takeover"})

    queue: asyncio.Queue[bytes] = request.app[QUEUE_KEY]
    state: dict[str, bool] = request.app[STATE_KEY]
    if state["busy"] or not queue.empty():
        # Treat captures arriving while a reply is being generated or played
        # as accidental self-trigger/echo. Do not queue a delayed reply.
        logger.info(
            "ignored capture while previous reply is busy: %d bytes", len(body)
        )
        return web.json_response({"ok": True, "ignored": "busy"})
    try:
        queue.put_nowait(body)
    except asyncio.QueueFull:
        return web.json_response({"error": "voice queue is full"}, status=429)
    logger.info("queued capture: %d bytes, queue=%d", len(body), queue.qsize())
    return web.json_response({"ok": True, "queued": queue.qsize()})


def _request_is_authorized(request: web.Request) -> bool:
    token = request.app.get("token")
    auth = request.headers.get("Authorization", "")
    return not token or auth == f"Bearer {token}"


def _hands_free_snapshot(app: web.Application) -> dict[str, Any] | None:
    hs = app.get(HANDS_FREE_KEY)
    if not isinstance(hs, dict):
        return None
    return {
        key: hs.get(key)
        for key in ("armed", "engaged", "status", "role", "session_id")
    }


async def _handle_hands_free_start(request: web.Request) -> web.Response:
    if not _request_is_authorized(request):
        return web.json_response({"error": "Unauthorized"}, status=401)
    if _remote_control_enabled():
        return web.json_response(
            {"ok": False, "error": "2.16 遥控期间不能开启主动听"},
            status=409,
        )
    try:
        _arm_hands_free(request.app)
    except Exception as exc:
        return web.json_response(
            {"ok": False, "error": str(exc)}, status=503
        )
    return web.json_response(
        {"ok": True, "hands_free": _hands_free_snapshot(request.app)}
    )


async def _play_hands_free_stop_ack(app: web.Application) -> None:
    """Say a short goodbye in the current role's voice after an external stop."""
    if _remote_control_enabled():
        logger.info("hands-free stop ack skipped: 2.16 remote control is on")
        return
    text = _env_str("STACKCHAN_HANDS_FREE_STOP_ACK_TEXT", "").strip()
    if not text:
        # The takeover plugin speaks the role's own reply to the typed
        # command instead of a fixed canned sentence.
        return
    hs = app.get(HANDS_FREE_KEY)
    state: dict[str, bool] = app[STATE_KEY]
    queue: asyncio.Queue[bytes] = app[QUEUE_KEY]
    task: asyncio.Task | None = app.get(HANDS_FREE_TASK_KEY)
    if task is not None and not task.done():
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=15)
        except Exception:
            pass
    for _ in range(25):
        if not state["busy"] and queue.empty():
            break
        await asyncio.sleep(0.2)
    if state["busy"] or not queue.empty():
        logger.info("hands-free stop ack skipped: voice service is busy")
        return
    session = app.get(SESSION_KEY)
    token = app.get("token")
    if session is None or not token:
        return
    state["busy"] = True
    try:
        route = await _resolve_route(session)
        if not route.get("active") or not route.get("role"):
            return
        engine = route.get("tts_engine") or _tts_engine()
        pcm = await _synthesize_reply(text, engine)
        if not pcm:
            return
        result = await _push_pcm(session, pcm, token=token)
        logger.info(
            "played hands-free stop ack: role=%s %.2fs audio, frames=%s",
            route.get("role"),
            len(pcm) / 2 / 16000,
            result.get("frame_count", "?"),
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("hands-free stop ack failed: %s", exc)
    finally:
        state["busy"] = False


async def _handle_hands_free_stop(request: web.Request) -> web.Response:
    if not _request_is_authorized(request):
        return web.json_response({"error": "Unauthorized"}, status=401)
    hs = request.app.get(HANDS_FREE_KEY)
    task: asyncio.Task | None = request.app.get(HANDS_FREE_TASK_KEY)
    was_active = bool(
        isinstance(hs, dict)
        and (
            hs.get("armed")
            or hs.get("engaged")
            or (task is not None and not task.done())
        )
    )
    if isinstance(hs, dict):
        hs["armed"] = False
        stop_event = hs.get("stop_event")
        if isinstance(stop_event, asyncio.Event):
            stop_event.set()
    if was_active:
        logger.info(
            "hands-free stop requested (session=%s)",
            hs.get("session_id") if isinstance(hs, dict) else None,
        )
    if (
        was_active
        and request.app.get(SESSION_KEY) is not None
        and request.app.get("token")
    ):
        ack_task: asyncio.Task | None = request.app.get(
            HANDS_FREE_ACK_TASK_KEY
        )
        if ack_task is None or ack_task.done():
            request.app[HANDS_FREE_ACK_TASK_KEY] = asyncio.create_task(
                _play_hands_free_stop_ack(request.app)
            )
    return web.json_response(
        {"ok": True, "hands_free": _hands_free_snapshot(request.app)}
    )


async def _handle_speak(request: web.Request) -> web.Response:
    """Let the current takeover role speak one short line in its own voice."""
    if not _request_is_authorized(request):
        return web.json_response({"error": "Unauthorized"}, status=401)
    try:
        body = await request.json()
    except Exception:
        return web.json_response(
            {"ok": False, "error": "请求格式不正确"}, status=400
        )
    if not isinstance(body, dict):
        return web.json_response(
            {"ok": False, "error": "请求格式不正确"}, status=400
        )
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return web.json_response(
            {"ok": False, "error": "text 不能为空"}, status=400
        )
    text = text.strip()
    if len(text) > MAX_SPEAK_CHARS:
        return web.json_response(
            {"ok": False, "error": f"一次最多说 {MAX_SPEAK_CHARS} 个字"},
            status=400,
        )

    if _remote_control_enabled():
        logger.info("proactive speak blocked: 2.16 remote control is on")
        return web.json_response(
            {"ok": False, "error": "2.16 遥控期间 StackChan 保持静音"},
            status=409,
        )
    app = request.app
    state: dict[str, bool] = app[STATE_KEY]
    queue: asyncio.Queue[bytes] = app[QUEUE_KEY]
    hs = app.get(HANDS_FREE_KEY)
    if (
        state["busy"]
        or not queue.empty()
        or (isinstance(hs, dict) and hs.get("armed"))
    ):
        return web.json_response(
            {"ok": False, "error": "机器人正忙（正在听或说话），稍后再试"},
            status=409,
        )

    state["busy"] = True
    try:
        session = app.get(SESSION_KEY)
        token = app.get("token")
        if session is None or not token:
            return web.json_response(
                {"ok": False, "error": "语音服务尚未就绪"}, status=503
            )
        route = await _resolve_route(session)
        if not route.get("active") or not route.get("role"):
            return web.json_response(
                {
                    "ok": False,
                    "error": "当前不是接管中的角色对话，不能主动说话",
                },
                status=409,
            )
        engine = route.get("tts_engine") or _tts_engine()
        _log_preview("proactive speak", text)
        try:
            pcm = await _synthesize_reply(text, engine)
        except Exception as exc:
            logger.warning("proactive speak synthesis failed: %s", exc)
            return web.json_response(
                {"ok": False, "error": "语音合成失败，稍后再试"}, status=502
            )
        if not pcm:
            return web.json_response(
                {"ok": False, "error": "语音合成结果为空"}, status=502
            )
        try:
            result = await _push_pcm(session, pcm, token=token)
        except Exception as exc:
            logger.warning("proactive speak playback failed: %s", exc)
            return web.json_response(
                {
                    "ok": False,
                    "error": "播放失败，机器人可能没连上，稍后再试",
                },
                status=503,
            )
        seconds = len(pcm) / 2 / 16000
        logger.info(
            "played proactive speak: role=%s %.2fs audio, frames=%s",
            route.get("role"),
            seconds,
            result.get("frame_count", "?"),
        )
        return web.json_response(
            {
                "ok": True,
                "role": route.get("role"),
                "seconds": round(seconds, 2),
                "frames": result.get("frame_count"),
            }
        )
    except Exception as exc:
        logger.warning("proactive speak failed: %s", exc)
        return web.json_response(
            {"ok": False, "error": "说话失败，稍后再试"}, status=500
        )
    finally:
        state["busy"] = False


async def _handle_health(request: web.Request) -> web.Response:
    queue: asyncio.Queue[bytes] = request.app[QUEUE_KEY]
    payload: dict[str, Any] = {
        "ok": True,
        "service": "stackchan-auto-voice",
        "features": list(VOICE_FEATURES),
        "queued": queue.qsize(),
    }
    state = request.app.get(STATE_KEY)
    payload["busy"] = bool(isinstance(state, dict) and state.get("busy"))
    payload["voice_turn"] = dict(_DSH_VOICE_TURN)
    touch_watcher = request.app.get(TOUCH_WATCHER_KEY)
    payload["touch_watcher"] = bool(
        touch_watcher is not None and not touch_watcher.done()
    )
    payload["touch_events_file"] = _env_str(
        "STACKCHAN_TOUCH_EVENTS_FILE", DEFAULT_TOUCH_EVENTS_FILE
    )
    payload["hands_free"] = _hands_free_snapshot(request.app)
    payload["remote_control"] = _read_remote_control()
    takeover = _read_takeover_state()
    if takeover is None:
        payload.update(
            {
                "mode": "env",
                "backend": request.app.get("backend", BACKEND_GENERIC),
                "tts_engine": request.app.get("tts_engine", _tts_engine()),
                "voice": request.app.get("voice", _active_voice()),
            }
        )
    elif takeover.get("invalid"):
        payload["mode"] = "invalid"
    else:
        routes = _load_role_routes()
        match = _match_workspace(routes, takeover.get("workspace"))
        engine = match.get("engine") if match else None
        payload.update(
            {
                "mode": "takeover",
                "takeover_enabled": takeover.get("enabled") is True,
                "takeover_session": takeover.get("session_id"),
                "workspace": takeover.get("workspace"),
                "role": match.get("role") if match else takeover.get("role"),
                "backend": "dsh" if takeover.get("enabled") else "off",
                "tts_engine": engine,
                "voice": _voice_for_engine(engine) if engine else None,
            }
        )
    return web.json_response(payload)


async def _on_startup(app: web.Application) -> None:
    token: str = app["token"]
    session = ClientSession()
    app[SESSION_KEY] = session
    app[WORKER_KEY] = asyncio.create_task(
        _worker(app[QUEUE_KEY], session, token, app)
    )
    app[TOUCH_WATCHER_KEY] = asyncio.create_task(
        _watch_touches(session, token, app)
    )
    app[REMOTE_WATCH_KEY] = asyncio.create_task(_watch_remote_mode(app))


async def _on_cleanup(app: web.Application) -> None:
    worker: asyncio.Task | None = app.get(WORKER_KEY)
    if worker is not None:
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
    touch_watcher: asyncio.Task | None = app.get(TOUCH_WATCHER_KEY)
    if touch_watcher is not None:
        touch_watcher.cancel()
        try:
            await touch_watcher
        except asyncio.CancelledError:
            pass
    remote_watcher: asyncio.Task | None = app.get(REMOTE_WATCH_KEY)
    if remote_watcher is not None:
        remote_watcher.cancel()
        try:
            await remote_watcher
        except asyncio.CancelledError:
            pass
    hands_free_task: asyncio.Task | None = app.get(HANDS_FREE_TASK_KEY)
    if hands_free_task is not None:
        hands_free_task.cancel()
        try:
            await hands_free_task
        except asyncio.CancelledError:
            pass
    ack_task: asyncio.Task | None = app.get(HANDS_FREE_ACK_TASK_KEY)
    if ack_task is not None:
        ack_task.cancel()
        try:
            await ack_task
        except asyncio.CancelledError:
            pass
    session: ClientSession | None = app.get(SESSION_KEY)
    if session is not None and not session.closed:
        await session.close()


def create_app(token: str) -> web.Application:
    app = web.Application(client_max_size=2 * 1024 * 1024)
    app["token"] = token
    app["backend"] = _env_str(
        "STACKCHAN_AUTO_BACKEND", BACKEND_GENERIC
    ).lower()
    app["tts_engine"] = _tts_engine()
    app["voice"] = _active_voice()
    app[QUEUE_KEY] = asyncio.Queue(maxsize=4)
    app[STATE_KEY] = {"busy": False}
    app[HANDS_FREE_KEY] = {
        "armed": False,
        "engaged": False,
        "status": "off",
        "role": None,
        "session_id": None,
        "stop_event": asyncio.Event(),
    }
    app.router.add_post("/voice", _handle_voice)
    app.router.add_post("/hands_free/start", _handle_hands_free_start)
    app.router.add_post("/hands_free/stop", _handle_hands_free_stop)
    app.router.add_post("/speak", _handle_speak)
    app.router.add_get("/health", _handle_health)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app


async def _serve() -> None:
    _load_local_credentials()
    _arm_parent_death_signal()
    lock_handle = _acquire_single_instance()
    if lock_handle is None:
        logger.info("another auto voice instance is already running; exiting")
        return
    host = _env_str("STACKCHAN_AUTO_VOICE_HOST", DEFAULT_HOST)
    port_raw = _env_str("STACKCHAN_AUTO_VOICE_PORT", str(DEFAULT_PORT))
    try:
        port = int(port_raw)
    except ValueError:
        raise SystemExit(f"invalid STACKCHAN_AUTO_VOICE_PORT={port_raw!r}")
    if not _is_local_bind_host(host):
        local = ", ".join(sorted(_local_ipv4_addresses())) or "unknown"
        logger.error(
            "STACKCHAN_AUTO_VOICE_HOST=%s is not a local IPv4 address (local: %s). "
            "Set it to this host's hotspot/LAN IP or 0.0.0.0, and keep "
            "STACKCHAN_AUDIO_HOOK_URL / STACKCHAN_LOCAL_OTA_HOST on the same IP.",
            host,
            local,
        )
    token = _read_token()
    if not token:
        raise SystemExit("auto voice: no STACKCHAN token configured")

    backend = _env_str("STACKCHAN_AUTO_BACKEND", BACKEND_GENERIC).lower()
    if backend not in {BACKEND_GENERIC, BACKEND_DSH}:
        raise SystemExit(f"auto voice: unknown backend {backend!r}")
    tts_engine = _tts_engine()
    if tts_engine not in {"deepseek", "minimax", "moss", "qwen"}:
        raise SystemExit(f"auto voice: unknown TTS engine {tts_engine!r}")
    takeover_state = _read_takeover_state()
    takeover_active = bool(
        takeover_state
        and not takeover_state.get("invalid")
        and takeover_state.get("enabled")
        and takeover_state.get("session_id")
    )
    if (
        backend == BACKEND_DSH
        and not _env_str("STACKCHAN_AUTO_DSH_SESSION")
        and not takeover_active
    ):
        raise SystemExit(
            "auto voice: backend=dsh requires STACKCHAN_AUTO_DSH_SESSION or takeover state"
        )
    if (backend == BACKEND_DSH or takeover_active) and not _dsh_token():
        raise SystemExit(
            "auto voice: missing DSH voice bridge token "
            "(check STACKCHAN_AUTO_DSH_TOKEN_FILE or STACKCHAN_AUTO_DSH_TOKEN; "
            "this is the dsh-voice-bridge token, not the StackChan gateway token)"
        )

    app = create_app(token)
    runner = web.AppRunner(app)
    await runner.setup()

    while True:
        site = web.TCPSite(runner, host, port)
        try:
            await site.start()
            break
        except OSError as exc:
            logger.error(
                "could not bind STACKCHAN_AUTO_VOICE_HOST=%s:%d (%s). "
                "Use a local address or 0.0.0.0 and make it match "
                "STACKCHAN_AUDIO_HOOK_URL; retrying in 15s",
                host,
                port,
                exc,
            )
            await asyncio.sleep(15)

    logger.info(
        "auto voice listening on http://%s:%d/voice (backend=%s tts=%s voice=%s; takeover=%s; remote=%s)",
        host,
        port,
        backend,
        tts_engine,
        _active_voice(),
        "off"
        if takeover_state is not None and not takeover_state.get("enabled")
        else "on" if takeover_state is not None else "none",
        "on" if _remote_control_enabled() else "off",
    )
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("STACKCHAN_AUTO_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
