"""MCP bridge for Claude Code CLI (``claude``) with read-only default and MCP isolation.

Entry point: ``claude-cli-mcp``
Tool: ``ask_claude``
"""

from __future__ import annotations

import json
from typing import Any

from agy_run import __version__
from agy_run.discovery import resolve_claude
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

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "ask_claude",
        "description": (
            "Delegate isolated architecture review, deep reasoning or code audit to the local "
            "Claude Code CLI (using your local subscription). Defaults to read-only (`plan`) "
            "and disables nested MCP servers (`disable_mcp=true`) to avoid cache bloat and "
            "recursive loops. Pass a previous `session_id` to continue the conversation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Task prompt for Claude Code. Pass file paths and goals rather than pasting full files.",
                },
                "cd": {
                    "type": "string",
                    "description": "Absolute working directory path (defaults to the current directory).",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional session_id returned by a previous call to resume the same conversation.",
                },
                "read_only": {
                    "type": "boolean",
                    "default": True,
                    "description": "Run in read-only mode (--permission-mode plan, default true). Set false only when file edits are explicitly authorized.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional Claude model alias or full model ID.",
                },
                "effort": {
                    "type": "string",
                    "enum": list(VALID_EFFORTS),
                    "description": "Optional reasoning effort level (--effort).",
                },
                "disable_mcp": {
                    "type": "boolean",
                    "default": True,
                    "description": "Disable child Claude MCP servers (default true) to prevent recursive calls and prompt-cache bloat.",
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


def parse_claude_json(raw_stdout: str) -> tuple[str, str | None, bool, str | None]:
    """Parse ``claude -p --output-format json`` output.

    Returns ``(text, session_id, is_error, meta_note)``.
    """
    lines = [ln.strip() for ln in (raw_stdout or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        if not ln.startswith("{"):
            continue
        try:
            data = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and ("result" in data or "session_id" in data):
            text = str(data.get("result") or "")
            sid = data.get("session_id")
            is_err = bool(data.get("is_error"))
            note_parts: list[str] = []
            model_usage = data.get("modelUsage")
            if isinstance(model_usage, dict) and model_usage:
                note_parts.append(f"models: {', '.join(model_usage.keys())}")
            if data.get("num_turns") is not None:
                note_parts.append(f"turns: {data['num_turns']}")
            if not text and is_err:
                text = json.dumps(data, ensure_ascii=False)
            return text, str(sid) if sid else None, is_err, " | ".join(note_parts) or None
    return (raw_stdout or "").strip(), None, False, None


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Handle ``ask_claude`` calls."""
    if name != "ask_claude":
        return format_tool_result(engine="claude-cli", ok=False, content=f"Unknown tool: {name}")

    try:
        prompt = arg_prompt(args)
        read_only = arg_bool(args, "read_only", True)
        disable_mcp = arg_bool(args, "disable_mcp", True)
        timeout_s = arg_timeout(args)
        session_id = arg_token(args, "session_id")
        model = arg_token(args, "model")
        effort = arg_enum(args, "effort", VALID_EFFORTS)
    except ArgError as exc:
        return format_tool_result(engine="claude-cli", ok=False, content=str(exc))

    work_dir, dir_err = resolve_work_dir(args.get("cd"))
    if dir_err:
        return format_tool_result(engine="claude-cli", ok=False, content=dir_err, read_only=read_only)

    claude_cmd = resolve_claude()
    if not claude_cmd:
        return format_tool_result(
            engine="claude-cli",
            ok=False,
            content="Claude Code CLI (`claude`) not found. Install it or set CLAUDE_EXE.",
            read_only=read_only,
        )

    cmd = claude_cmd + [
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "plan" if read_only else "acceptEdits",
    ]
    if session_id:
        cmd.extend(["--resume", session_id])
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])
    if disable_mcp:
        cmd.extend(["--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}'])

    res = run_cli_process(cmd, cwd=work_dir, stdin_text=prompt, timeout_s=timeout_s)
    if res["timed_out"]:
        return format_tool_result(
            engine="claude-cli",
            ok=False,
            content=f"Claude Code CLI exceeded the {timeout_s}s timeout and was terminated.",
            session_id=session_id or None,
            read_only=read_only,
            duration_s=res["duration_s"],
        )

    text, parsed_sid, json_err, note = parse_claude_json(res["stdout"])
    if effort:
        note = f"{note} | effort: {effort}" if note else f"effort: {effort}"
    combined_low = (res["stdout"] + "\n" + res["stderr"]).lower()
    if not res["ok"] or json_err:
        if "not logged in" in combined_low or ("login" in combined_low and "auth" in combined_low):
            hint = "Claude Code CLI is not logged in. Run `claude` in a terminal to complete authentication.\n\n"
        else:
            hint = ""
        err_body = text or res["stderr"].strip() or f"exit code: {res['returncode']}"
        return format_tool_result(
            engine="claude-cli",
            ok=False,
            content=hint + err_body,
            session_id=parsed_sid or session_id or None,
            read_only=read_only,
            duration_s=res["duration_s"],
            meta_note=note,
        )

    return format_tool_result(
        engine="claude-cli",
        ok=True,
        content=text,
        session_id=parsed_sid or session_id or None,
        read_only=read_only,
        duration_s=res["duration_s"],
        meta_note=note,
    )


def main() -> int:
    return run_stdio_mcp_server(
        server_name="claude-cli-mcp",
        server_version=__version__,
        tool_defs=TOOL_DEFS,
        tool_handler=handle_tool_call,
    )


if __name__ == "__main__":
    raise SystemExit(main())
