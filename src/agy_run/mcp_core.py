"""Shared MCP stdio kernel and subprocess helpers (pure standard library)."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

DEFAULT_PROTOCOL_VERSION = "2024-11-05"
# Max characters returned to the host model per call (protects the caller's context window).
DEFAULT_MAX_OUTPUT_CHARS = 32000
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")
MIN_TIMEOUT_SECONDS = 5
MAX_TIMEOUT_SECONDS = 1800
DEFAULT_TIMEOUT_SECONDS = 300

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def strip_ansi(text: str) -> str:
    """Remove ANSI terminal escape sequences."""
    return ANSI_ESCAPE_RE.sub("", text or "")


def truncate_text(text: str, limit: int = DEFAULT_MAX_OUTPUT_CHARS) -> str:
    """Head/tail truncate very long output so it cannot blow up the host context."""
    if len(text) <= limit:
        return text
    head = int(limit * 0.7)
    tail = limit - head
    omitted = len(text) - limit
    return f"{text[:head]}\n\n... ({omitted} characters omitted to protect the caller context) ...\n\n{text[-tail:]}"


def resolve_work_dir(cd: Any) -> tuple[str | None, str | None]:
    """Validate an optional working directory. Returns ``(path, error)``."""
    if cd is None or not str(cd).strip():
        return os.getcwd(), None
    target = Path(str(cd).strip()).expanduser()
    if not target.exists():
        return None, f"Working directory does not exist: {target}"
    if not target.is_dir():
        return None, f"Path is not a directory: {target}"
    return str(target.resolve()), None


# ---------------------------------------------------------------------------
# Process management
# ---------------------------------------------------------------------------


def popen_kwargs() -> dict[str, Any]:
    """Platform-specific ``Popen`` kwargs so the whole child tree can be killed later."""
    if os.name == "nt":
        return {"creationflags": _NO_WINDOW}
    return {"start_new_session": True}


def kill_process_tree(pid: int) -> None:
    """Kill a child process and all of its descendants (best effort, never raises)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
                check=False,
            )
        else:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


# Backward-compatible private alias.
_kill_process_tree = kill_process_tree


def child_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("NO_COLOR", "1")
    env.setdefault("TERM", "dumb")
    if extra_env:
        env.update(extra_env)
    return env


def run_cli_process(
    cmd: list[str],
    *,
    cwd: str | None = None,
    stdin_text: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run an external CLI with UTF-8 I/O, no console window and tree-kill on timeout."""
    started = time.monotonic()

    def _fail(msg: str) -> dict[str, Any]:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": msg,
            "timed_out": False,
            "duration_s": round(time.monotonic() - started, 2),
        }

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=child_env(extra_env),
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_kwargs(),
        )
    except FileNotFoundError as exc:
        if getattr(exc, "winerror", None) == 206:
            return _fail(f"Command line too long to execute {cmd[0] if cmd else '?'}: {exc}")
        return _fail(f"Executable not found: {cmd[0] if cmd else '?'} ({exc})")
    except Exception as exc:  # noqa: BLE001
        return _fail(f"Failed to start subprocess: {exc}")

    timed_out = False
    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=max(1.0, float(timeout_s)))
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        stdout, stderr = proc.communicate()
    except BaseException:
        kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        raise

    return {
        "ok": (not timed_out) and proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": stdout or "",
        "stderr": stderr or "",
        "timed_out": timed_out,
        "duration_s": round(time.monotonic() - started, 2),
    }


# ---------------------------------------------------------------------------
# Argument validation shared by all MCP servers
# ---------------------------------------------------------------------------


class ArgError(ValueError):
    """Invalid tool argument (reported to the caller as ``isError``)."""


def arg_bool(args: dict[str, Any], key: str, default: bool) -> bool:
    raw = args.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise ArgError(f"Argument '{key}' must be a boolean (true/false), got: {raw!r}")


def arg_timeout(args: dict[str, Any], key: str = "timeout_s") -> int:
    raw = args.get(key)
    if raw is None:
        return DEFAULT_TIMEOUT_SECONDS
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ArgError(
            f"Argument '{key}' must be an integer ({MIN_TIMEOUT_SECONDS}-{MAX_TIMEOUT_SECONDS}), got: {raw!r}"
        )
    if raw < MIN_TIMEOUT_SECONDS or raw > MAX_TIMEOUT_SECONDS:
        raise ArgError(
            f"Argument '{key}' out of range ({MIN_TIMEOUT_SECONDS}-{MAX_TIMEOUT_SECONDS} seconds), got: {raw}"
        )
    return raw


def arg_token(args: dict[str, Any], key: str) -> str:
    """A value passed as a CLI option: no newlines, must not start with '-' (option injection)."""
    raw = args.get(key)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ArgError(f"Argument '{key}' must be a string, got: {raw!r}")
    val = raw.strip()
    if not val:
        return ""
    if "\n" in val or "\r" in val or "\x00" in val:
        raise ArgError(f"Argument '{key}' must not contain newlines or NUL characters.")
    if val.startswith("-"):
        raise ArgError(f"Argument '{key}' must not start with '-': {val}")
    return val


def arg_enum(args: dict[str, Any], key: str, allowed: tuple[str, ...]) -> str:
    val = arg_token(args, key)
    if val and val not in allowed:
        raise ArgError(f"Argument '{key}' must be one of {', '.join(allowed)}, got: {val!r}")
    return val


def arg_prompt(args: dict[str, Any]) -> str:
    raw = args.get("prompt")
    if not isinstance(raw, str) or not raw.strip():
        raise ArgError("Argument 'prompt' must be a non-empty string.")
    return raw.strip()


# ---------------------------------------------------------------------------
# Result formatting and JSON-RPC loop
# ---------------------------------------------------------------------------


def format_tool_result(
    *,
    engine: str,
    ok: bool,
    content: str,
    session_id: str | None = None,
    read_only: bool = True,
    duration_s: float | None = None,
    meta_note: str | None = None,
) -> dict[str, Any]:
    """Uniform MCP ``tools/call`` result with a one-line header carrying ``session_id``."""
    headers = [f"engine: {engine}", f"mode: {'read-only' if read_only else 'writable'}"]
    if session_id:
        headers.append(f"session_id: {session_id}")
    if duration_s is not None:
        headers.append(f"duration: {duration_s}s")
    if meta_note:
        headers.append(meta_note)
    body = truncate_text(strip_ansi(content).strip()) or "(no output)"
    text = f"[{' | '.join(headers)}]\n\n{body}"
    return {"content": [{"type": "text", "text": text}], "isError": not ok}


def _write_json_line(stream: Any, payload: dict[str, Any]) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stream.flush()


def run_stdio_mcp_server(
    *,
    server_name: str,
    server_version: str,
    tool_defs: list[dict[str, Any]] | Callable[[], list[dict[str, Any]]],
    tool_handler: Callable[[str, dict[str, Any]], dict[str, Any]],
    instructions: str | None = None,
    stdin: Any = None,
    stdout: Any = None,
) -> int:
    """Minimal MCP stdio (newline-delimited JSON-RPC 2.0) server loop."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    for stream in (in_stream, out_stream):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            _write_json_line(
                out_stream, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            )
            continue
        if not isinstance(msg, dict):
            continue

        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if req_id is None:  # notification (e.g. notifications/initialized)
            continue

        try:
            if method == "initialize":
                result: dict[str, Any] = {
                    "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": server_name, "version": server_version},
                }
                if instructions:
                    result["instructions"] = instructions
                _write_json_line(out_stream, {"jsonrpc": "2.0", "id": req_id, "result": result})
            elif method == "ping":
                _write_json_line(out_stream, {"jsonrpc": "2.0", "id": req_id, "result": {}})
            elif method == "tools/list":
                defs = tool_defs() if callable(tool_defs) else tool_defs
                _write_json_line(out_stream, {"jsonrpc": "2.0", "id": req_id, "result": {"tools": defs}})
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                _write_json_line(
                    out_stream, {"jsonrpc": "2.0", "id": req_id, "result": tool_handler(tool_name, arguments)}
                )
            else:
                _write_json_line(
                    out_stream,
                    {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
                )
        except Exception as exc:  # noqa: BLE001
            _write_json_line(
                out_stream,
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": f"Internal error: {exc}"}},
            )
    return 0
