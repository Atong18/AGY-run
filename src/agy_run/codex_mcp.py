"""MCP bridge for OpenAI Codex CLI (``codex``) with unrestricted model/effort pass-through.

Entry point: ``codex-cli-mcp``
Tool: ``ask_codex`` (also accepts legacy ``codex`` alias; set ``CODEX_MCP_LEGACY_ALIAS=1``
to expose both in ``tools/list``).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from agy_run import __version__
from agy_run.discovery import resolve_codex
from agy_run.mcp_core import (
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

ENV_LEGACY_ALIAS = "CODEX_MCP_LEGACY_ALIAS"
VALID_SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
# Accepts current Codex reasoning tiers (none/minimal/low/medium/high/xhigh/max/ultra)
# and any future alphanumeric effort level without hardcoding an upper cap.
EFFORT_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
RECONNECTING_RE = re.compile(r"^reconnecting\.\.\.", re.IGNORECASE)

_ASK_CODEX_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "prompt": {
            "type": "string",
            "description": (
                "Task prompt for Codex CLI (delivered via stdin, so large/multiline prompts work "
                "without OS command-line length limits). Pass file paths and goals rather than pasting full files."
            ),
        },
        "cd": {
            "type": "string",
            "description": "Absolute working directory path (defaults to the current directory).",
        },
        "session_id": {
            "type": "string",
            "description": "Optional session_id (thread_id) returned by a previous call to resume the same conversation.",
        },
        "read_only": {
            "type": "boolean",
            "default": True,
            "description": (
                "Run in read-only sandbox (--sandbox read-only, default true). "
                "Set false for workspace-write when file edits are explicitly authorized."
            ),
        },
        "sandbox": {
            "type": "string",
            "enum": list(VALID_SANDBOXES),
            "description": "Optional explicit sandbox override (read-only, workspace-write, danger-full-access).",
        },
        "model": {
            "type": "string",
            "description": (
                "Optional Codex model ID passed verbatim to --model (no hardcoded whitelist; "
                "e.g. gpt-6.2-sol, gpt-6.2-astra, or any model configured in ~/.codex/config.toml)."
            ),
        },
        "effort": {
            "type": "string",
            "description": (
                "Optional reasoning effort override passed via -c model_reasoning_effort=... "
                "(e.g. low, medium, high, xhigh, max, ultra; future tiers are passed through unrestricted)."
            ),
        },
        "profile": {
            "type": "string",
            "description": "Optional Codex config profile name (--profile).",
        },
        "image": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional list of image file paths to attach (--image); relative paths resolve against `cd`.",
        },
        "timeout_s": {
            "type": "integer",
            "default": 300,
            "description": "Timeout in seconds (5-1800, default 300).",
        },
    },
    "required": ["prompt"],
}

_ASK_CODEX_DESCRIPTION = (
    "Delegate isolated backend analysis, debugging or code review to the local Codex CLI "
    "(`codex exec - --json`, using your ~/.codex/config.toml / provider setup). "
    "Supports arbitrary latest models (such as gpt-6.2-sol / gpt-6.2-astra) and full reasoning "
    "effort levels up to `ultra` via `-c model_reasoning_effort=...`, stdin prompt delivery, "
    "read-only single-writer default, and multi-turn `session_id` resume."
)


def build_tool_defs() -> list[dict[str, Any]]:
    """Return advertised MCP tools (optionally including legacy ``codex`` alias)."""
    tools: list[dict[str, Any]] = [
        {
            "name": "ask_codex",
            "description": _ASK_CODEX_DESCRIPTION,
            "inputSchema": _ASK_CODEX_SCHEMA,
        }
    ]
    if os.environ.get(ENV_LEGACY_ALIAS, "").strip().lower() in ("1", "true", "yes", "on"):
        tools.append(
            {
                "name": "codex",
                "description": "Compatibility alias for ask_codex. " + _ASK_CODEX_DESCRIPTION,
                "inputSchema": _ASK_CODEX_SCHEMA,
            }
        )
    return tools


def _arg_effort(args: dict[str, Any]) -> str:
    raw = args.get("effort")
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ArgError(f"effort must be a string, got: {raw!r}")
    val = raw.strip()
    if not val:
        return ""
    if not EFFORT_TOKEN_RE.match(val):
        raise ArgError(f"effort contains invalid characters: {val!r}")
    return val


def _arg_images(args: dict[str, Any], work_dir: str) -> list[str]:
    raw = args.get("image")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ArgError(f"image must be a list of file paths, got: {type(raw).__name__}")
    paths: list[str] = []
    base = Path(work_dir)
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ArgError("each entry in image must be a non-empty file path string")
        cleaned = item.strip()
        if "\n" in cleaned or "\r" in cleaned or "\x00" in cleaned or cleaned.startswith("-"):
            raise ArgError(f"invalid image path: {cleaned!r}")
        cand = Path(cleaned).expanduser()
        if not cand.is_absolute():
            cand = base / cand
        try:
            exists = cand.is_file()
        except OSError as exc:
            raise ArgError(f"invalid image path {cleaned!r}: {exc}") from exc
        if not exists:
            raise ArgError(f"image file does not exist: {cleaned}")
        paths.append(str(cand.resolve()))
    return paths


def _extract_error_message(obj: dict[str, Any], fallback_line: str) -> str:
    msg = obj.get("message")
    if isinstance(msg, str) and msg.strip():
        return msg.strip()
    err_obj = obj.get("error")
    if isinstance(err_obj, dict):
        nested = err_obj.get("message")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    elif isinstance(err_obj, str) and err_obj.strip():
        return err_obj.strip()
    return fallback_line


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def parse_codex_jsonl(raw_stdout: str) -> tuple[str, str | None, bool, str | None]:
    """Parse ``codex exec --json`` JSONL event stream.

    Returns ``(text, session_id, is_error, meta_note)``.
    - Non-fatal ``item.completed`` config warnings (``item.type == "error"``) are ignored
      when the turn produces an ``agent_message`` or completes normally.
    - Fatal ``turn.failed`` / top-level ``error`` events are never masked by earlier
      intermediate ``agent_message`` items.
    """
    thread_id: str | None = None
    messages: list[str] = []
    fatal_errors: list[str] = []
    reconnecting_errors: list[str] = []
    item_errors: list[str] = []
    usage_parts: list[str] = []
    plain_lines: list[str] = []
    turn_completed = False
    turn_failed = False

    for raw in (raw_stdout or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if not (line.startswith("{") and line.endswith("}")):
            plain_lines.append(raw)
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            plain_lines.append(raw)
            continue
        if not isinstance(obj, dict):
            continue

        tid = obj.get("thread_id")
        if isinstance(tid, str) and tid.strip():
            thread_id = tid.strip()

        ev_type = str(obj.get("type") or "").lower()
        if ev_type == "item.completed":
            item = obj.get("item")
            if isinstance(item, dict):
                itype = str(item.get("type") or "").lower()
                if itype == "agent_message":
                    txt = item.get("text")
                    if isinstance(txt, str) and txt:
                        messages.append(txt)
                elif itype == "error":
                    imsg = _extract_error_message(item, "")
                    if imsg:
                        item_errors.append(imsg)
        elif ev_type == "turn.failed" or ev_type.endswith(".failed"):
            turn_failed = True
            fatal_errors.append(_extract_error_message(obj, line))
        elif ev_type == "error":
            err_msg = _extract_error_message(obj, line)
            if RECONNECTING_RE.match(err_msg):
                reconnecting_errors.append(err_msg)
            else:
                fatal_errors.append(err_msg)
        elif ev_type == "turn.completed":
            turn_completed = True
            usage = obj.get("usage")
            if isinstance(usage, dict):
                in_tok = usage.get("input_tokens")
                cached = usage.get("cached_input_tokens")
                out_tok = usage.get("output_tokens")
                reason = usage.get("reasoning_output_tokens")
                if in_tok is not None and out_tok is not None:
                    tok_str = f"tokens: {in_tok}in/{out_tok}out"
                    if cached:
                        tok_str += f" (cached:{cached})"
                    if reason:
                        tok_str += f" (reason:{reason})"
                    usage_parts.append(tok_str)

    note = usage_parts[-1] if usage_parts else None
    deduped_fatal = _dedupe_preserve_order(fatal_errors)

    if turn_failed or (deduped_fatal and not turn_completed):
        err_text = "\n".join(deduped_fatal).strip()
        if messages:
            partial = "\n".join(messages).strip()
            err_text = f"{err_text}\n\n[partial output]\n{partial}" if err_text else partial
        return err_text, thread_id, True, note

    if messages:
        return "\n".join(messages).strip(), thread_id, False, note

    if not turn_completed and item_errors:
        return "\n".join(_dedupe_preserve_order(item_errors)).strip(), thread_id, True, note

    if plain_lines:
        return "\n".join(plain_lines).strip(), thread_id, False, note

    if reconnecting_errors:
        return reconnecting_errors[-1], thread_id, not turn_completed, note

    return "", thread_id, False, note


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Handle ``ask_codex`` (and compatibility alias ``codex``) calls."""
    if name not in ("ask_codex", "codex"):
        return format_tool_result(engine="codex-cli", ok=False, content=f"Unknown tool: {name}")

    try:
        prompt = arg_prompt(args)
        read_only = arg_bool(args, "read_only", True)
        sandbox_override = arg_enum(args, "sandbox", VALID_SANDBOXES)
        timeout_s = arg_timeout(args)
        session_id = arg_token(args, "session_id")
        model = arg_token(args, "model")
        effort = _arg_effort(args)
        profile = arg_token(args, "profile")
    except ArgError as exc:
        return format_tool_result(engine="codex-cli", ok=False, content=str(exc))

    effective_sandbox = sandbox_override or ("read-only" if read_only else "workspace-write")
    effective_read_only = effective_sandbox == "read-only"

    work_dir, dir_err = resolve_work_dir(args.get("cd"))
    if dir_err:
        return format_tool_result(engine="codex-cli", ok=False, content=dir_err, read_only=effective_read_only)

    try:
        images = _arg_images(args, work_dir)
    except ArgError as exc:
        return format_tool_result(engine="codex-cli", ok=False, content=str(exc), read_only=effective_read_only)

    codex_cmd = resolve_codex()
    if not codex_cmd:
        return format_tool_result(
            engine="codex-cli",
            ok=False,
            content="Codex CLI (`codex`) not found. Install @openai/codex or set CODEX_EXE.",
            read_only=effective_read_only,
        )

    cmd = codex_cmd + ["exec", "--sandbox", effective_sandbox, "--cd", work_dir]
    if profile:
        cmd.extend(["--profile", profile])

    # Place `--` before positional arguments so greedy `--image <FILE>...` never swallows `-`.
    if session_id:
        cmd.extend(["resume", "--skip-git-repo-check", "--json"])
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        for img in images:
            cmd.extend(["--image", img])
        cmd.extend(["--", session_id, "-"])
    else:
        cmd.extend(["--skip-git-repo-check", "--json"])
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        for img in images:
            cmd.extend(["--image", img])
        cmd.extend(["--", "-"])

    res = run_cli_process(cmd, cwd=work_dir, stdin_text=prompt, timeout_s=timeout_s)
    if res["timed_out"]:
        return format_tool_result(
            engine="codex-cli",
            ok=False,
            content=f"Codex CLI exceeded the {timeout_s}s timeout and was terminated.",
            session_id=session_id or None,
            read_only=effective_read_only,
            duration_s=res["duration_s"],
        )

    text, parsed_sid, stream_err, usage_note = parse_codex_jsonl(res["stdout"])
    effective_sid = parsed_sid or session_id or None

    note_parts: list[str] = []
    if model:
        note_parts.append(f"model: {model}")
    if effort:
        note_parts.append(f"effort: {effort}")
    if usage_note:
        note_parts.append(usage_note)
    meta_note = " | ".join(note_parts) or None

    failed = (not res["ok"]) or stream_err
    if failed:
        stderr_clean = (res["stderr"] or "").strip()
        err_surface = "\n".join(p for p in (text, stderr_clean) if p).lower()
        if any(k in err_surface for k in ("not logged in", "unauthorized", "invalid api key", "codex login")):
            hint = "Codex CLI authentication failed. Run `codex login` or verify your provider in ~/.codex/config.toml.\n\n"
        else:
            hint = ""
        if text and stderr_clean and stderr_clean not in text:
            err_body = f"{text}\n\n[stderr]\n{stderr_clean}"
        else:
            err_body = text or stderr_clean or f"exit code: {res['returncode']}"
        return format_tool_result(
            engine="codex-cli",
            ok=False,
            content=hint + err_body,
            session_id=effective_sid,
            read_only=effective_read_only,
            duration_s=res["duration_s"],
            meta_note=meta_note,
        )

    return format_tool_result(
        engine="codex-cli",
        ok=True,
        content=text,
        session_id=effective_sid,
        read_only=effective_read_only,
        duration_s=res["duration_s"],
        meta_note=meta_note,
    )


def main() -> int:
    return run_stdio_mcp_server(
        server_name="codex-cli-mcp",
        server_version=__version__,
        tool_defs=build_tool_defs,
        tool_handler=handle_tool_call,
    )


if __name__ == "__main__":
    raise SystemExit(main())
