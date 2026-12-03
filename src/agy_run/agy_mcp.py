"""MCP bridge for the Antigravity CLI (``agy``) with shared cross-process swap guard.

Entry point: ``agy-mcp``
Primary tool: ``ask_agy`` (calls to the legacy name ``ask_gemini`` are always
accepted; set ``AGY_MCP_LEGACY_ALIAS=1`` to also advertise ``ask_gemini`` in
``tools/list``).
"""

from __future__ import annotations

import os
import time
from typing import Any

from agy_run import __version__
from agy_run.discovery import resolve_agy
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
from agy_run.swap_guard import (
    SWAP_FAMILIES,
    coordinate_swap,
    extract_error_surface,
    get_swap_snapshot,
    infer_swap_family,
    is_quota_error,
    is_resume_rejection_error,
    parse_agy_json,
)

ENV_LEGACY_ALIAS = "AGY_MCP_LEGACY_ALIAS"

MAX_AUTO_SWAP_RETRIES = 2
SWAP_RETRY_DELAY_SECONDS = 3.0

_CONTINUE_PROMPT = (
    "The previous turn was interrupted by an account quota limit and the system has switched "
    "to a fresh account. Continue the original task from where it stopped and output the complete result."
)

_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "prompt": {
            "type": "string",
            "description": "Task prompt for Antigravity CLI. Pass file paths and goals rather than pasting full files.",
        },
        "cd": {
            "type": "string",
            "description": "Absolute working directory path (defaults to the current directory).",
        },
        "session_id": {
            "type": "string",
            "description": "Optional conversation_id returned by a previous call to resume the same session.",
        },
        "read_only": {
            "type": "boolean",
            "default": True,
            "description": "Run in read-only mode (--mode plan, default true). Set false only when file edits are explicitly authorized.",
        },
        "model": {
            "type": "string",
            "description": "Optional agy model ID (run `agy models` to list available models; leave empty for default).",
        },
        "effort": {
            "type": "string",
            "enum": list(VALID_EFFORTS),
            "description": "Optional reasoning effort level (--effort).",
        },
        "family": {
            "type": "string",
            "enum": list(SWAP_FAMILIES),
            "description": "Optional agy-swap model family override (claude, gemini, gpt, argon).",
        },
        "timeout_s": {
            "type": "integer",
            "default": 300,
            "description": "Overall timeout budget in seconds (5-1800, default 300).",
        },
    },
    "required": ["prompt"],
}

_BASE_DESCRIPTION = (
    "Delegate isolated code analysis, architecture review or second-opinion tasks to the local "
    "Antigravity CLI (`agy`). Defaults to read-only (`--mode plan`), supports multi-turn "
    "`session_id` (`conversation_id`) resumption, and shares the cross-process `swap_guard` "
    "mutex lock to automatically rotate accounts on quota/429 errors within a strict timeout budget."
)

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "ask_agy",
        "description": _BASE_DESCRIPTION,
        "inputSchema": _INPUT_SCHEMA,
    }
]

_LEGACY_TOOL_DEF: dict[str, Any] = {
    "name": "ask_gemini",
    "description": f"Legacy alias for ask_agy. {_BASE_DESCRIPTION}",
    "inputSchema": _INPUT_SCHEMA,
}

ACCEPTED_TOOL_NAMES = ("ask_agy", "ask_gemini")


def _legacy_alias_enabled() -> bool:
    return os.environ.get(ENV_LEGACY_ALIAS, "").strip().lower() in ("1", "true", "yes", "on")


def get_tool_defs() -> list[dict[str, Any]]:
    """Return advertised MCP tool definitions (optionally including ``ask_gemini``)."""
    if _legacy_alias_enabled():
        return list(TOOL_DEFS) + [_LEGACY_TOOL_DEF]
    return list(TOOL_DEFS)


def _build_meta_note(model: str, effort: str, swap_actions: list[str], note: str | None) -> str | None:
    parts: list[str] = []
    if model:
        parts.append(f"model: {model}")
    if effort:
        parts.append(f"effort: {effort}")
    if swap_actions:
        parts.append(f"auto-swaps: {len(swap_actions)} ({','.join(swap_actions)})")
    if note:
        parts.append(note)
    return " | ".join(parts) or None


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Handle ``ask_agy`` (and legacy ``ask_gemini``) calls."""
    if name not in ACCEPTED_TOOL_NAMES:
        return format_tool_result(engine="agy-cli", ok=False, content=f"Unknown tool: {name}")

    try:
        prompt = arg_prompt(args)
        read_only = arg_bool(args, "read_only", True)
        timeout_s = arg_timeout(args)
        session_id = arg_token(args, "session_id")
        model = arg_token(args, "model")
        effort = arg_enum(args, "effort", VALID_EFFORTS)
        explicit_family = arg_enum(args, "family", SWAP_FAMILIES)
    except ArgError as exc:
        return format_tool_result(engine="agy-cli", ok=False, content=str(exc))

    work_dir, dir_err = resolve_work_dir(args.get("cd"))
    if dir_err:
        return format_tool_result(engine="agy-cli", ok=False, content=dir_err, read_only=read_only)

    agy_cmd = resolve_agy()
    if not agy_cmd:
        return format_tool_result(
            engine="agy-cli",
            ok=False,
            content="Antigravity CLI (`agy`) not found. Install it or set AGY_EXE.",
            read_only=read_only,
        )

    family = explicit_family or infer_swap_family(model)
    current_sid = session_id
    current_prompt = prompt
    swap_count = 0
    swap_actions: list[str] = []
    swap_fail_note = ""
    resumed_after_swap = False
    fresh_fallback_used = False
    overall_start = time.monotonic()
    deadline = overall_start + float(timeout_s)

    while True:
        remaining_s = deadline - time.monotonic()
        if remaining_s < 5.0:
            return format_tool_result(
                engine="agy-cli",
                ok=False,
                content=f"Antigravity CLI overall timeout budget ({timeout_s}s) exhausted before retry.",
                session_id=current_sid or None,
                read_only=read_only,
                duration_s=round(time.monotonic() - overall_start, 2),
                meta_note=_build_meta_note(model, effort, swap_actions, None),
            )

        snap = get_swap_snapshot(family)
        # Pass prompt via stdin (supported by `agy --output-format json`) to avoid OS
        # command-line length limits (Windows 32 KB / Linux 128 KB) and process-list leaks.
        cmd = agy_cmd + [
            "--output-format",
            "json",
            "--mode",
            "plan" if read_only else "accept-edits",
        ]
        if current_sid:
            cmd.extend(["--resume", current_sid])
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])

        res = run_cli_process(cmd, cwd=work_dir, stdin_text=current_prompt, timeout_s=max(5.0, remaining_s))
        total_duration = round(time.monotonic() - overall_start, 2)

        if res["timed_out"]:
            stderr_tail = (res["stderr"] or "").strip()[-400:]
            timeout_msg = f"Antigravity CLI exceeded the overall timeout ({timeout_s}s) and was terminated."
            if stderr_tail:
                timeout_msg += f"\n\nstderr tail:\n{stderr_tail}"
            return format_tool_result(
                engine="agy-cli",
                ok=False,
                content=timeout_msg,
                session_id=current_sid or None,
                read_only=read_only,
                duration_s=total_duration,
                meta_note=_build_meta_note(model, effort, swap_actions, None),
            )

        resp_text, parsed_sid, json_err, note, parsed = parse_agy_json(res["stdout"])
        effective_sid = parsed_sid or current_sid or None
        failed = (not res["ok"]) or json_err
        err_surface = extract_error_surface(res["stderr"], parsed, resp_text, failed)

        if (
            failed
            and resumed_after_swap
            and not fresh_fallback_used
            and is_resume_rejection_error(err_surface)
            and (deadline - time.monotonic()) >= 5.0
        ):
            fresh_fallback_used = True
            resumed_after_swap = False
            current_sid = ""
            current_prompt = prompt
            swap_actions.append("fresh-session-fallback")
            continue

        if failed and is_quota_error(err_surface):
            if swap_count < MAX_AUTO_SWAP_RETRIES:
                rem_for_swap = deadline - time.monotonic() - SWAP_RETRY_DELAY_SECONDS - 5.0
                if rem_for_swap < 10.0:
                    swap_fail_note = (
                        f"\n\n(Quota limit hit, but insufficient remaining timeout budget (<{timeout_s}s) to swap.)"
                    )
                else:
                    swap_info = coordinate_swap(
                        family=family,
                        attempt_snapshot=snap,
                        swap_timeout_s=min(120, int(rem_for_swap)),
                    )
                    if swap_info["ok"]:
                        swap_count += 1
                        fresh_fallback_used = False
                        swap_actions.append(str(swap_info["action"]))
                        had_progress = bool(parsed_sid) and int(parsed.get("num_turns") or 0) > 0
                        if effective_sid:
                            current_sid = effective_sid
                            resumed_after_swap = True
                        if had_progress:
                            current_prompt = _CONTINUE_PROMPT
                        sleep_s = min(SWAP_RETRY_DELAY_SECONDS, max(0.0, deadline - time.monotonic() - 5.0))
                        if sleep_s > 0:
                            time.sleep(sleep_s)
                        continue
                    if swap_info["action"] == "lock_or_internal_error":
                        swap_fail_note = f"\n\n(Swap coordinator lock error, aborting retry: {swap_info['message']})"
                    else:
                        swap_fail_note = (
                            f"\n\n(Attempted `agy-swap next --family {family}` under the global lock, "
                            f"but it failed: {swap_info['message']}. Run `agy-swap limits` to check remaining quotas.)"
                        )
            else:
                swap_fail_note = (
                    f"\n\n(Quota limit still active after {swap_count} automatic swap retries; "
                    f"run `agy-swap limits` to inspect account quotas.)"
                )
        break

    merged_note = _build_meta_note(model, effort, swap_actions, note)
    total_duration = round(time.monotonic() - overall_start, 2)

    if failed:
        err_low = err_surface.lower()
        if any(k in err_low for k in ("not logged in", "unauthenticated", "sign-in", "sign in required", "invalid_grant")):
            hint = "Antigravity CLI is not authenticated or credentials expired. Refresh your login or run `agy-swap`.\n\n"
        else:
            hint = ""

        stderr_clean = (res["stderr"] or "").strip()
        resp_clean = (resp_text or "").strip()
        if resp_clean and stderr_clean and stderr_clean not in resp_clean:
            err_body = f"{resp_clean}\n\n[stderr]\n{stderr_clean}"
        else:
            err_body = resp_clean or stderr_clean or f"exit code: {res['returncode']}"

        return format_tool_result(
            engine="agy-cli",
            ok=False,
            content=hint + err_body + swap_fail_note,
            session_id=effective_sid,
            read_only=read_only,
            duration_s=total_duration,
            meta_note=merged_note,
        )

    return format_tool_result(
        engine="agy-cli",
        ok=True,
        content=resp_text,
        session_id=effective_sid,
        read_only=read_only,
        duration_s=total_duration,
        meta_note=merged_note,
    )


def main() -> int:
    return run_stdio_mcp_server(
        server_name="agy-mcp",
        server_version=__version__,
        tool_defs=get_tool_defs,
        tool_handler=handle_tool_call,
    )


if __name__ == "__main__":
    raise SystemExit(main())
