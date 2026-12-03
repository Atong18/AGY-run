"""MCP bridge for Kiro CLI (``kiro-cli``) with read-only tool allowlist and Spec mode.

Entry point: ``kiro-cli-mcp``
Tool: ``ask_kiro``
"""

from __future__ import annotations

import json
from typing import Any

from agy_run import __version__
from agy_run.discovery import resolve_kiro
from agy_run.mcp_core import (
    VALID_EFFORTS,
    ArgError,
    arg_bool,
    arg_enum,
    arg_prompt,
    arg_timeout,
    arg_token,
    format_tool_result,
    resolve_work_dir,
    run_cli_process,
    run_stdio_mcp_server,
)

# Read-only built-in tools allowlisted under the Single-Writer principle.
KIRO_READONLY_TOOLS = "fs_read,grep,glob,code,introspect"
VALID_MODES = ("default", "spec")

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "ask_kiro",
        "description": (
            "Delegate isolated code analysis, second-opinion review or Spec planning to the local "
            "Kiro CLI (`kiro-cli`). Defaults to read-only tools only (`fs_read,grep,glob,code,introspect`), "
            "supports `mode=\"spec\"`, and accepts a previous `session_id` to continue the conversation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Task prompt for Kiro CLI. Pass file paths and goals rather than pasting full files.",
                },
                "cd": {
                    "type": "string",
                    "description": "Absolute working directory path (defaults to the current directory).",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional session_id returned by a previous call (--resume-id).",
                },
                "read_only": {
                    "type": "boolean",
                    "default": True,
                    "description": "Allow only read-only built-in tools (default true). Set false only when file edits are explicitly authorized.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional Kiro model name (--model).",
                },
                "effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                    "description": "Optional reasoning effort level (--effort).",
                },
                "mode": {
                    "type": "string",
                    "enum": list(VALID_MODES),
                    "description": "Optional Kiro mode: default or spec (--mode).",
                },
                "timeout_s": {
                    "type": "integer",
                    "default": 300,
                    "description": "Timeout in seconds (5-1800, default 300).",
                },
            },
            "required": ["prompt"],
        },
    }
]


def _extract_text_fields(mapping: dict[str, Any]) -> list[str]:
    chunks: list[str] = []
    for key in ("text", "delta", "result", "output", "response"):
        val = mapping.get(key)
        if isinstance(val, str) and val:
            chunks.append(val)
    content = mapping.get("content")
    if isinstance(content, str) and content:
        chunks.append(content)
    elif isinstance(content, dict) and isinstance(content.get("text"), str):
        chunks.append(content["text"])
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                chunks.append(item["text"])
    return chunks


def _extract_text_from_event(obj: Any) -> list[str]:
    """Extract assistant text chunks from Kiro ``stream-json`` / ACP events."""
    chunks: list[str] = []
    if not isinstance(obj, dict):
        return chunks

    data = obj.get("data")
    role = str(obj.get("role") or (data.get("role") if isinstance(data, dict) else "") or "").lower()
    if role == "user":
        return chunks

    ev_type = str(obj.get("type") or obj.get("event") or obj.get("method") or "").lower()
    if any(k in ev_type for k in ("chunk", "delta", "message", "assistant", "result", "complete", "output")):
        chunks.extend(_extract_text_fields(obj))
        if isinstance(data, dict):
            chunks.extend(_extract_text_fields(data))

    params = obj.get("params")
    if isinstance(params, dict):
        update = params.get("update")
        if isinstance(update, dict):
            u_type = str(update.get("sessionUpdate") or update.get("type") or "").lower()
            if "agent_message" in u_type or "message" in u_type:
                c = update.get("content")
                if isinstance(c, dict) and isinstance(c.get("text"), str):
                    chunks.append(c["text"])
                elif isinstance(c, str) and c:
                    chunks.append(c)
    return chunks


def _extract_error_from_event(obj: Any) -> str | None:
    """Extract human-readable error message from Kiro ``runError`` / error events."""
    if not isinstance(obj, dict):
        return None
    ev_type = str(obj.get("type") or obj.get("event") or "").lower()
    if "error" not in ev_type:
        return None
    for container in (obj, obj.get("data"), obj.get("error")):
        if isinstance(container, dict):
            msg = container.get("message") or container.get("error")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()
    return None


def _extract_session_id(obj: Any) -> str | None:
    """Recursively locate ``session_id`` / ``sessionId`` / ``conversation_id``."""
    if not isinstance(obj, dict):
        return None
    for key in ("session_id", "sessionId", "conversation_id", "conversationId"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for nested_key in ("data", "params", "result", "session", "metadata"):
        nested = obj.get(nested_key)
        if isinstance(nested, dict):
            found = _extract_session_id(nested)
            if found:
                return found
    return None


def _parse_kiro_stream_detailed(raw_stdout: str) -> tuple[str, str | None, bool]:
    """Parse ``kiro-cli --output-format stream-json`` output.

    Returns ``(text, session_id, has_stream_error)``.
    """
    lines = (raw_stdout or "").splitlines()
    sid: str | None = None
    json_chunks: list[str] = []
    error_msgs: list[str] = []
    plain_lines: list[str] = []
    parsed_any_json = False

    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                plain_lines.append(raw)
                continue
            parsed_any_json = True
            if not sid:
                sid = _extract_session_id(obj)
            ev_type = str(obj.get("type") or obj.get("event") or obj.get("method") or "").lower()
            extracted = _extract_text_from_event(obj)
            if extracted:
                if (
                    json_chunks
                    and any(k in ev_type for k in ("result", "complete"))
                    and "".join(extracted) == "".join(json_chunks)
                ):
                    pass  # Skip final summary event duplicating already-streamed deltas
                else:
                    json_chunks.extend(extracted)
            err_msg = _extract_error_from_event(obj)
            if err_msg:
                error_msgs.append(err_msg)
        else:
            plain_lines.append(raw)

    if parsed_any_json and json_chunks:
        return "".join(json_chunks).strip(), sid, False
    if plain_lines:
        return "\n".join(plain_lines).strip(), sid, bool(error_msgs)
    if error_msgs:
        return "\n".join(error_msgs).strip(), sid, True
    return (raw_stdout or "").strip(), sid, False


def parse_kiro_stream(raw_stdout: str) -> tuple[str, str | None]:
    """Parse ``kiro-cli --output-format stream-json`` output with plain-text fallback."""
    text, sid, _ = _parse_kiro_stream_detailed(raw_stdout)
    return text, sid


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Handle ``ask_kiro`` calls."""
    if name != "ask_kiro":
        return format_tool_result(engine="kiro-cli", ok=False, content=f"Unknown tool: {name}")

    try:
        prompt = arg_prompt(args)
        read_only = arg_bool(args, "read_only", True)
        timeout_s = arg_timeout(args)
        session_id = arg_token(args, "session_id")
        model = arg_token(args, "model")
        effort = arg_enum(args, "effort", VALID_EFFORTS)
        mode = arg_enum(args, "mode", VALID_MODES)
    except ArgError as exc:
        return format_tool_result(engine="kiro-cli", ok=False, content=str(exc))

    work_dir, dir_err = resolve_work_dir(args.get("cd"))
    if dir_err:
        return format_tool_result(engine="kiro-cli", ok=False, content=dir_err, read_only=read_only)

    kiro_cmd = resolve_kiro()
    if not kiro_cmd:
        return format_tool_result(
            engine="kiro-cli",
            ok=False,
            content="Kiro CLI (`kiro-cli`) not found. Install it or set KIRO_EXE.",
            read_only=read_only,
        )

    cmd = kiro_cmd + [
        "chat",
        "--no-interactive",
        "--trust-workspace",
        "--output-format",
        "stream-json",
    ]
    if read_only:
        cmd.extend(["--trust-tools", KIRO_READONLY_TOOLS])
    else:
        cmd.append("--trust-all-tools")
    if session_id:
        cmd.extend(["--resume-id", session_id])
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])
    if mode:
        # `--mode` is V3-only; without `--v3`, `--no-interactive` + `--trust-tools` selects V2 and exits 4.
        cmd.extend(["--v3", "--mode", mode])

    res = run_cli_process(cmd, cwd=work_dir, stdin_text=prompt, timeout_s=timeout_s)

    if res["timed_out"]:
        return format_tool_result(
            engine="kiro-cli",
            ok=False,
            content=f"Kiro CLI exceeded the {timeout_s}s timeout and was terminated.",
            session_id=session_id or None,
            read_only=read_only,
            duration_s=res["duration_s"],
        )

    text, parsed_sid, stream_err = _parse_kiro_stream_detailed(res["stdout"])
    note_parts: list[str] = []
    if model:
        note_parts.append(f"model: {model}")
    if effort:
        note_parts.append(f"effort: {effort}")
    if mode:
        note_parts.append(f"mode: {mode}")
    meta_note = " | ".join(note_parts) or None

    failed = (not res["ok"]) or stream_err
    if failed:
        combined_low = (res["stdout"] + "\n" + res["stderr"]).lower()
        if (
            "not logged in" in combined_low
            or "kiro-cli login" in combined_low
            or "authenticate" in combined_low
        ):
            return format_tool_result(
                engine="kiro-cli",
                ok=False,
                content="Kiro CLI is not logged in. Run `kiro-cli login` in a terminal and retry.",
                session_id=parsed_sid or session_id or None,
                read_only=read_only,
                duration_s=res["duration_s"],
                meta_note=meta_note,
            )
        err_body = text or res["stderr"].strip() or f"exit code: {res['returncode']}"
        return format_tool_result(
            engine="kiro-cli",
            ok=False,
            content=err_body,
            session_id=parsed_sid or session_id or None,
            read_only=read_only,
            duration_s=res["duration_s"],
            meta_note=meta_note,
        )

    return format_tool_result(
        engine="kiro-cli",
        ok=True,
        content=text,
        session_id=parsed_sid or session_id or None,
        read_only=read_only,
        duration_s=res["duration_s"],
        meta_note=meta_note,
    )


def main() -> int:
    return run_stdio_mcp_server(
        server_name="kiro-cli-mcp",
        server_version=__version__,
        tool_defs=TOOL_DEFS,
        tool_handler=handle_tool_call,
    )


if __name__ == "__main__":
    raise SystemExit(main())
