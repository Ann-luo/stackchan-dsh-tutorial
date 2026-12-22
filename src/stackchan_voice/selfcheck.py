#!/usr/bin/env python3
"""Read-only self-check for the StackChan voice/takeover setup.

Run with the same venv:
    cd /root/workspace/tools/stackchan-mcp && venv/bin/python selfcheck.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.request
from pathlib import Path

# Derive defaults from this script / the running interpreter, and allow explicit
# overrides for custom DSH plugin/profile/site-packages locations.
DSH_HOME = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
BASE = Path(
    os.environ.get("STACKCHAN_SELFCHECK_BASE")
    or Path(__file__).resolve().parent
)
PLUGIN = Path(
    os.environ.get("STACKCHAN_SELFCHECK_PLUGIN")
    or (DSH_HOME / "dsh-go/plugins/local-stackchan-takeover")
)
PROFILE = Path(
    os.environ.get("STACKCHAN_SELFCHECK_PROFILE")
    or (DSH_HOME / "profiles/web")
)
SITE = Path(
    os.environ.get("STACKCHAN_SELFCHECK_SITE")
    or (Path(sysconfig.get_paths()["purelib"]) / "stackchan_mcp")
)
SKILLS = Path(os.environ.get("STACKCHAN_SELFCHECK_SKILLS") or (DSH_HOME / "skills"))
HEALTH_URL = (
    os.environ.get("STACKCHAN_SELFCHECK_HEALTH_URL")
    or "http://127.0.0.1:8768/health"
)
CHECKER = Path(
    os.environ.get("STACKCHAN_SELFCHECK_CHECKER")
    or (SKILLS / "dsh-go-plugin/kit/bin/check.mjs")
)

results: list[tuple[str, str, str]] = []


def report(ok: bool | str, label: str, detail: str = "") -> None:
    status = ok.upper() if isinstance(ok, str) else ("PASS" if ok else "FAIL")
    results.append((status, label, detail))
    suffix = f" — {detail}" if detail else ""
    print(f"{status} {label}{suffix}")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def configured_health_url() -> str:
    """Follow the voice URL in the StackChan MCP config when the hotspot IP changes."""
    hook = profile_value("STACKCHAN_AUDIO_HOOK_URL")
    if hook:
        if re.match(r"^https?://", hook):
            return re.sub(r"/voice/?$", "/health", hook)
    return HEALTH_URL


def profile_config_text() -> str:
    try:
        return (PROFILE / "cordis.patch.yml").read_text(encoding="utf-8")
    except OSError:
        return ""


def profile_value(key: str) -> str | None:
    """Read one value from the profile YAML without a YAML dependency."""
    text = profile_config_text()
    match = re.search(
        rf"^\s*{re.escape(key)}:\s*[\"']?([^\"'\n#]+)", text, re.M
    )
    return match.group(1).strip() if match else None


def main() -> int:
    live_health_url = configured_health_url()
    gateway_pid = None
    health = None
    log_text = ""
    plugin_version = None

    required = [
        "auto_voice.py",
        "minimax_tts.py",
        "moss_tts.py",
        "qwen_tts.py",
        "takeover_policy.json",
        "voice_state.json",
    ]
    missing = [name for name in required if not (BASE / name).is_file()]
    report(not missing, "workspace files", "missing: " + ", ".join(missing) if missing else "")

    try:
        policy = read_json(BASE / "takeover_policy.json")
        workspaces = policy.get("workspaces") if isinstance(policy, dict) else None
        allowed = policy.get("allowedTools") if isinstance(policy, dict) else None
        ok = (
            isinstance(workspaces, dict)
            and {"/workspace/role-a", "/workspace/role-b", "/workspace/role-c"} <= set(workspaces)
            and isinstance(allowed, list)
            and "load_tools" in allowed
            and "speak" in allowed
            and "hands_free" in allowed
            and "say" not in allowed
            and "listen" not in allowed
            and len(allowed) > 0
        )
        report(ok, "takeover policy", f"{len(workspaces or {})} workspaces, {len(allowed or [])} allowed tools")
    except Exception as exc:
        report(False, "takeover policy", str(exc))

    state = None
    try:
        state = read_json(BASE / "voice_state.json")
        session_id = state.get("sessionId") if isinstance(state, dict) else None
        ok = isinstance(state, dict) and isinstance(state.get("enabled"), bool)
        ok = ok and isinstance(session_id, (str, type(None)))
        report(
            ok,
            "voice state",
            f"enabled={state.get('enabled')} role={state.get('role')} "
            f"session_bound={bool(session_id)}",
        )
        if ok and state.get("enabled") and not session_id:
            report(
                "PENDING",
                "voice state session binding",
                "takeover is enabled but sessionId is empty; "
                "bind a role conversation (or disable takeover)",
            )
    except Exception as exc:
        report(False, "voice state", str(exc))

    plugin_files = [PLUGIN / "package.json", PLUGIN / "cordis.patch.yml", PLUGIN / "lib/index.js"]
    report(all(p.is_file() for p in plugin_files), "native plugin files")
    try:
        plugin_version = read_json(PLUGIN / "package.json").get("version")
    except Exception:
        plugin_version = None
    try:
        plugin_text = (PLUGIN / "lib/index.js").read_text(encoding="utf-8")
        ok = (
            "TYPED_HANDS_FREE_COMMANDS" not in plugin_text
            and "requestHandsFree" not in plugin_text
            and "handleTypedHandsFreeCommand" not in plugin_text
            and "clearUnboundSession" in plugin_text
            and "evaluateStackchanToolCall" in plugin_text
        )
        report(ok, "plugin no longer intercepts typed commands")
    except Exception as exc:
        report(False, "plugin no longer intercepts typed commands", str(exc))
    try:
        plugin_text = (PLUGIN / "lib/index.js").read_text(encoding="utf-8")
        auto_text = (BASE / "auto_voice.py").read_text(encoding="utf-8")
        stdio_text = (SITE / "stdio_server.py").read_text(encoding="utf-8")
        skill_text = (SKILLS / "stackchan-robot/SKILL.md").read_text(
            encoding="utf-8"
        )
        policy_text = (BASE / "takeover_policy.json").read_text(encoding="utf-8")
        ok = (
            "_handle_hands_free" in stdio_text
            and 'name="hands_free"' in stdio_text
            and '"/hands_free/' in stdio_text
            and '"voice_turn"' in stdio_text
            and "hands_free" in skill_text
            and "60 字以内" in skill_text
            and "hands_free" in policy_text
            and "'hands_free'" in plugin_text
            and "_DSH_VOICE_TURN" in auto_text
            and "voice_turn" in auto_text
        )
        report(ok, "role hands_free tool code")
    except Exception as exc:
        report(False, "role hands_free tool code", str(exc))
    report((SKILLS / "stackchan-robot/SKILL.md").is_file(), "shared robot skill")
    try:
        notify_setting = profile_value("STACKCHAN_NOTIFY_CONFIG")
        notify_path = Path(notify_setting) if notify_setting else (BASE / "notify.yml")
        if notify_path.is_file():
            notify_text = notify_path.read_text(encoding="utf-8")
            path_match = re.search(
                r"^\s*path:\s*[\"']?([^\"'\n#]+)", notify_text, re.M
            )
            notify_jsonl = path_match.group(1).strip() if path_match else ""
            touch_env = profile_value("STACKCHAN_TOUCH_EVENTS_FILE") or str(
                BASE / "logs/touch-events.jsonl"
            )
            same = bool(notify_jsonl) and (
                Path(notify_jsonl).expanduser().resolve()
                == Path(touch_env).expanduser().resolve()
            )
            report(
                same,
                "touch notify config",
                "jsonl path matches STACKCHAN_TOUCH_EVENTS_FILE"
                if same
                else f"notify jsonl={notify_jsonl!r} vs STACKCHAN_TOUCH_EVENTS_FILE={touch_env!r}",
            )
        elif notify_setting:
            report(
                False,
                "touch notify config",
                f"STACKCHAN_NOTIFY_CONFIG points to a missing file: {notify_path}",
            )
        else:
            report(
                "SKIP",
                "touch notify config",
                "notify.yml not installed; touch events disabled",
            )
    except Exception as exc:
        report(False, "touch notify config", str(exc))

    try:
        pkg = read_json(PROFILE / "package.json")
        deps = pkg.get("dependencies", {}) if isinstance(pkg, dict) else {}
        bundles = (
            pkg.get("dsh", {}).get("profile", {}).get("bundles", [])
            if isinstance(pkg, dict)
            else []
        )
        report(
            "local-stackchan-takeover" in deps and "local-stackchan-takeover" in bundles,
            "native plugin installed in web profile",
        )
    except Exception as exc:
        report(False, "native plugin installed in web profile", str(exc))

    try:
        config = (PROFILE / "cordis.patch.yml").read_text(encoding="utf-8")
        needed = [
            "STACKCHAN_AUDIO_HOOK_URL",
            "STACKCHAN_AUTO_VOICE_AUTOSTART",
            "STACKCHAN_AUTO_VOICE_STATE",
            "STACKCHAN_AUTO_TAKEOVER_POLICY",
            "STACKCHAN_AUTO_BACKEND",
        ]
        absent = [key for key in needed if key not in config]
        report(not absent, "stackchan MCP config", "missing: " + ", ".join(absent) if absent else "")
    except Exception as exc:
        report(False, "stackchan MCP config", str(exc))

    try:
        if profile_value("STACKCHAN_AUTO_DSH_TOKEN"):
            report(
                True,
                "DSH voice bridge token",
                "provided via env (content hidden)",
            )
        else:
            token_file = profile_value("STACKCHAN_AUTO_DSH_TOKEN_FILE")
            if not token_file:
                report(
                    "SKIP",
                    "DSH voice bridge token file",
                    "no STACKCHAN_AUTO_DSH_TOKEN(_FILE) in config",
                )
            else:
                token_path = Path(token_file).expanduser()
                readable = token_path.is_file() and os.access(token_path, os.R_OK)
                report(
                    readable,
                    "DSH voice bridge token file",
                    "readable (content hidden)"
                    if readable
                    else f"missing or unreadable: {token_path}",
                )
    except Exception as exc:
        report(False, "DSH voice bridge token file", str(exc))

    try:
        role_map_path = BASE / "avatar_roles.json"
        if role_map_path.is_file():
            role_map = read_json(role_map_path)
            ok = isinstance(role_map, dict)
            entries = 0
            details = []
            if isinstance(role_map, dict):
                for role, entry in role_map.items():
                    if not isinstance(entry, dict):
                        continue
                    entries += 1
                    script = entry.get("script")
                    output = entry.get("out") or entry.get("path")
                    script_ok = isinstance(script, str) and Path(script).is_file()
                    out_ok = (
                        isinstance(output, str)
                        and Path(output).is_file()
                        and Path(output).stat().st_size == 24 * 160 * 120 * 2
                    )
                    if not (script_ok and out_ok):
                        ok = False
                    details.append(f"{role}:{'ok' if script_ok and out_ok else 'BAD'}")
            ok = ok and entries > 0
            report(ok, "role avatar map + packs", ", ".join(details) if details else "no role entries")
            avatar_state_path = BASE / "avatar_state.json"
            if avatar_state_path.is_file():
                avatar_state = read_json(avatar_state_path)
                avatar_name = (
                    avatar_state.get("avatar") if isinstance(avatar_state, dict) else None
                )
                report(
                    isinstance(avatar_name, str) and bool(avatar_name),
                    "avatar runtime state",
                    f"avatar={avatar_name}",
                )
            else:
                report(True, "avatar runtime state", "not created yet")
        else:
            report("SKIP", "role avatar map", "avatar_roles.json not present")
    except Exception as exc:
        report(False, "role avatar map + packs", str(exc))

    checked_patches = [
        "gateway.py",
        "esp32_client.py",
        "audio_stream.py",
        "capture_server.py",
        "stdio_server.py",
        "follow_pose_stream.py",
        "wifi_power_save.py",
        "stt/orchestrator.py",
        "stt/__init__.py",
        "stt/deepseek_asr.py",
        "stt/aliyun_asr.py",
        "tts/__init__.py",
        "tts/deepseek_tts.py",
        "tts/orchestrator.py",
    ]
    missing_patches = [name for name in checked_patches if not (SITE / name).is_file()]
    report(not missing_patches, "stackchan_mcp custom files", "missing: " + ", ".join(missing_patches) if missing_patches else "")
    try:
        gateway_text = (SITE / "gateway.py").read_text(encoding="utf-8")
        auto_text = (BASE / "auto_voice.py").read_text(encoding="utf-8")
        report(
            "_start_auto_voice" in gateway_text
            and "_resolve_route" in auto_text
            and "_watch_touches" in auto_text
            and "_process_touch" in auto_text
            and "_hands_free_loop" in auto_text
            and "_arm_hands_free" in auto_text
            and "_hands_free_listen_or_stop" in auto_text
            and "stop_event" in auto_text,
            "autostart + dynamic routing patches",
        )
    except Exception as exc:
        report(False, "autostart + dynamic routing patches", str(exc))
    try:
        gateway_text = (SITE / "gateway.py").read_text(encoding="utf-8")
        report(
            "AVATAR_ROLE_MAP_ENV" in gateway_text
            and "_resolve_role_avatar_map" in gateway_text
            and "_read_role_avatar_state" in gateway_text
            and "_write_role_avatar_state" in gateway_text
            and "avatar role switch" in gateway_text
            and "get_external_power_auto_off" in gateway_text
            and "discharging" in gateway_text
            and 'args.append("--charging")' in gateway_text,
            "role avatar switching + charging overlay code",
        )
    except Exception as exc:
        report(False, "role avatar switching + charging overlay code", str(exc))
    try:
        capture_text = (SITE / "capture_server.py").read_text(encoding="utf-8")
        report(
            "/hands_free_listen" in capture_text
            and (BASE / "hands_free_gateway.py").is_file(),
            "hands-free capture endpoint",
        )
    except Exception as exc:
        report(False, "hands-free capture endpoint", str(exc))

    try:
        tuning = read_json(BASE / "hands_free_tuning.json")
        ok = (
            isinstance(tuning, dict)
            and isinstance(tuning.get("rms_threshold"), (int, float))
            and isinstance(tuning.get("voiced_rms_threshold"), (int, float))
            and isinstance(tuning.get("min_voiced_ms"), (int, float))
            and isinstance(tuning.get("onset_frames"), (int, float))
            and isinstance(tuning.get("silence_ms"), (int, float))
            and 200 <= tuning["rms_threshold"] <= 5000
            and 50 <= tuning["voiced_rms_threshold"] <= 5000
            and 1 <= tuning["onset_frames"] <= 10
            and 120 <= tuning["min_voiced_ms"] <= 5000
            and 300 <= tuning["silence_ms"] <= 3000
        )
        report(
            ok,
            "hands-free tuning file",
            f"onset={tuning.get('rms_threshold')} voiced={tuning.get('voiced_rms_threshold')} "
            f"min={tuning.get('min_voiced_ms')} frames={tuning.get('onset_frames')} "
            f"silence={tuning.get('silence_ms')}",
        )
    except Exception as exc:
        report(False, "hands-free tuning file", str(exc))

    try:
        plugin_text = (PLUGIN / "lib/index.js").read_text(encoding="utf-8")
        auto_text = (BASE / "auto_voice.py").read_text(encoding="utf-8")
        stdio_text = (SITE / "stdio_server.py").read_text(encoding="utf-8")
        skill_text = (SKILLS / "stackchan-robot/SKILL.md").read_text(
            encoding="utf-8"
        )
        report(
            "'speak'" in plugin_text
            and "/speak" in auto_text
            and "_handle_speak" in auto_text
            and 'name="speak"' in stdio_text
            and "_handle_speak_as_role" in stdio_text
            and "`speak`" in skill_text
            and "say" not in [
                item
                for item in read_json(BASE / "takeover_policy.json").get("allowedTools", [])
            ],
            "proactive speak code",
        )
    except Exception as exc:
        report(False, "proactive speak code", str(exc))

    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,args="],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        gateways = []
        voices = []
        for line in proc.stdout.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) < 3:
                continue
            pid, ppid, args = parts
            if "python -m stackchan_mcp" in args:
                gateways.append((pid, ppid, args))
            if "auto_voice.py" in args and "selfcheck" not in args:
                voices.append((pid, ppid, args))
        one_each = len(gateways) == 1 and len(voices) == 1
        attached = bool(one_each and voices[0][1] == gateways[0][0])
        report(one_each and attached, "gateway + single voice process", f"gateways={len(gateways)} voices={len(voices)}")
        if one_each:
            gateway_pid = gateways[0][0]
    except Exception as exc:
        report(False, "gateway + single voice process", str(exc))

    if gateway_pid:
        try:
            age_proc = subprocess.run(
                ["ps", "-o", "etimes=", "-p", gateway_pid],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            age_seconds = float(age_proc.stdout.strip())
            started_at = time.time() - age_seconds
            watched = [
                BASE / "hands_free_gateway.py",
                BASE / "auto_voice.py",
                BASE / "avatar_roles.json",
                SITE / "gateway.py",
                SITE / "esp32_client.py",
                SITE / "audio_stream.py",
                SITE / "stdio_server.py",
                SITE / "capture_server.py",
            ]
            newest = max(path.stat().st_mtime for path in watched if path.is_file())
            if started_at + 2.0 < newest:
                report(
                    "PENDING",
                    "gateway/voice runtime freshness",
                    f"gateway started {time.strftime('%H:%M:%S', time.localtime(started_at))}, "
                    f"newer code at {time.strftime('%H:%M:%S', time.localtime(newest))}; restart needed",
                )
            else:
                report(True, "gateway/voice runtime freshness", "bridge started after latest voice code")
        except Exception as exc:
            report("PENDING", "gateway/voice runtime freshness", str(exc))

    try:
        with urllib.request.urlopen(live_health_url, timeout=3) as resp:
            health = json.loads(resp.read().decode())
        expected_session = state.get("sessionId") if isinstance(state, dict) else None
        ok = (
            health.get("ok") is True
            and health.get("takeover_session") == expected_session
            and health.get("touch_watcher") is True
            and isinstance(health.get("hands_free"), dict)
        )
        report(ok, "auto voice health", f"mode={health.get('mode')} role={health.get('role')} engine={health.get('tts_engine')}")
    except Exception as exc:
        report(False, "auto voice health", f"{live_health_url}: {exc}")

    if isinstance(health, dict):
        features = health.get("features")
        required_features = {
            "hands_free_prompt_stop",
            "hands_free_stop_ack",
            "hands_free_device_interrupt",
            "hands_free_control_reply",
            "proactive_speak",
        }
        present_features = set(features) if isinstance(features, list) else set()
        missing_features = sorted(required_features - present_features)
        if not missing_features:
            report(True, "voice runtime features", ", ".join(str(item) for item in features))
        else:
            report(
                "PENDING",
                "voice runtime features",
                "running voice service lacks "
                + ", ".join(missing_features)
                + "; restart gateway/engine",
            )
        reply_state = health.get("voice_turn")
        ok_reply_state = (
            isinstance(health.get("busy"), bool)
            and isinstance(reply_state, dict)
            and isinstance(reply_state.get("waiting"), bool)
            and "session_id" in reply_state
        )
        if ok_reply_state:
            report(
                True,
                "voice control reply state",
                f"busy={health.get('busy')} waiting={reply_state.get('waiting')}",
            )
        else:
            report(
                "PENDING",
                "voice control reply state",
                "running voice service lacks busy/voice_turn; restart gateway/engine",
            )

    try:
        log_text = (BASE / "logs/takeover.log").read_text(encoding="utf-8")
        report(
            "plugin-loaded" in log_text and "guard-installed" in log_text,
            "takeover plugin/guard log",
        )
        loaded = None
        for line in log_text.splitlines():
            try:
                entry = json.loads(line)
            except Exception:
                continue
            if isinstance(entry, dict) and entry.get("event") == "plugin-loaded":
                loaded = entry
        if loaded is None:
            report("PENDING", "running plugin version", "no plugin-loaded entry; restart engine")
        elif not isinstance(loaded.get("version"), str):
            report(
                "PENDING",
                "running plugin version",
                f"running log has no version; on disk {plugin_version}; restart engine",
            )
        elif loaded.get("version") == plugin_version:
            report(True, "running plugin version", str(loaded.get("version")))
        else:
            report(
                "PENDING",
                "running plugin version",
                f"running {loaded.get('version')}, on disk {plugin_version}; restart engine",
            )
    except Exception as exc:
        report(False, "takeover plugin/guard log", str(exc))

    if CHECKER.is_file() and shutil.which("node"):
        with tempfile.TemporaryDirectory(prefix="stackchan-selfcheck-") as temp:
            env = os.environ.copy()
            env["STACKCHAN_TAKEOVER_STATE"] = str(Path(temp) / "state.json")
            env["STACKCHAN_TAKEOVER_POLICY"] = str(BASE / "takeover_policy.json")
            env["STACKCHAN_TAKEOVER_LOG"] = str(Path(temp) / "takeover.log")
            try:
                proc = subprocess.run(
                    ["node", str(CHECKER), str(PLUGIN), "--load"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=env,
                    check=False,
                )
                report(proc.returncode == 0, "dsh-go plugin checker")
            except Exception as exc:
                report(False, "dsh-go plugin checker", str(exc))
    else:
        report("SKIP", "dsh-go plugin checker", "node or checker missing")

    typed_test = PLUGIN / "tests/typed_hands_free_plugin_test.mjs"
    if not typed_test.is_file():
        typed_test = BASE / "tests/typed_hands_free_plugin_test.mjs"
    if typed_test.is_file() and shutil.which("node"):
        try:
            proc = subprocess.run(
                ["node", str(typed_test)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "takeover plugin tests", tail)
        except Exception as exc:
            report(False, "takeover plugin tests", str(exc))
    else:
        report("SKIP", "takeover plugin tests", "node or test file missing")

    stop_test = BASE / "tests/hands_free_stop_test.py"
    if stop_test.is_file():
        venv_python = BASE / "venv/bin/python"
        python_exe = str(venv_python) if venv_python.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [python_exe, str(stop_test)],
                capture_output=True,
                text=True,
                timeout=30,
                cwd=str(BASE),
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "hands-free stop tests", tail)
        except Exception as exc:
            report(False, "hands-free stop tests", str(exc))
    else:
        report("SKIP", "hands-free stop tests", "test file missing")

    speak_test = BASE / "tests/proactive_speak_test.py"
    if speak_test.is_file():
        venv_python = BASE / "venv/bin/python"
        python_exe = str(venv_python) if venv_python.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [python_exe, str(speak_test)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=str(BASE),
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "proactive speak tests", tail)
        except Exception as exc:
            report(False, "proactive speak tests", str(exc))
    else:
        report("SKIP", "proactive speak tests", "test file missing")

    remote_test = BASE / "tests/remote_control_test.py"
    if remote_test.is_file():
        venv_python = BASE / "venv/bin/python"
        python_exe = str(venv_python) if venv_python.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [python_exe, str(remote_test)],
                capture_output=True,
                text=True,
                timeout=30,
                cwd=str(BASE),
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "2.16 remote mute tests", tail)
        except Exception as exc:
            report(False, "2.16 remote mute tests", str(exc))
    else:
        report("SKIP", "2.16 remote mute tests", "test file missing")

    hands_free_tool_test = BASE / "tests/hands_free_tool_test.py"
    if hands_free_tool_test.is_file():
        venv_python = BASE / "venv/bin/python"
        python_exe = str(venv_python) if venv_python.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [python_exe, str(hands_free_tool_test)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=str(BASE),
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "hands_free tool tests", tail)
        except Exception as exc:
            report(False, "hands_free tool tests", str(exc))
    else:
        report("SKIP", "hands_free tool tests", "test file missing")

    vad_test = BASE / "tests/vad_tuning_test.py"
    if vad_test.is_file():
        venv_python = BASE / "venv/bin/python"
        python_exe = str(venv_python) if venv_python.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [python_exe, str(vad_test)],
                capture_output=True,
                text=True,
                timeout=30,
                cwd=str(BASE),
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "hands-free VAD tests", tail)
        except Exception as exc:
            report(False, "hands-free VAD tests", str(exc))
    else:
        report("SKIP", "hands-free VAD tests", "test file missing")

    avatar_test = BASE / "tests/avatar_role_switch_test.py"
    if avatar_test.is_file():
        venv_python = BASE / "venv/bin/python"
        python_exe = str(venv_python) if venv_python.is_file() else sys.executable
        try:
            proc = subprocess.run(
                [python_exe, str(avatar_test)],
                capture_output=True,
                text=True,
                timeout=30,
                cwd=str(BASE),
                check=False,
            )
            tail = (proc.stdout.strip().splitlines() or [""])[-1]
            report(proc.returncode == 0, "avatar role switch tests", tail)
        except Exception as exc:
            report(False, "avatar role switch tests", str(exc))
    else:
        report("SKIP", "avatar role switch tests", "test file missing")

    failed = sum(1 for status, _, _ in results if status == "FAIL")
    pending = sum(1 for status, _, _ in results if status == "PENDING")
    skipped = sum(1 for status, _, _ in results if status == "SKIP")
    passed = len(results) - failed - pending - skipped
    print(
        f"\n{passed} passed, {skipped} skipped, "
        f"{pending} pending, {failed} failed"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
