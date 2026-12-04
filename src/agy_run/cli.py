"""agy-run: drop-in ``agy`` wrapper with automatic account swap and resume.

Usage 1 - archive mode (per-worker logs, ideal for many background workers):

  agy-run --out <final.json> --err <final.err> [--max-swaps 3] [--retry-delay 5]
          [--timeout 1800] [--prompt-file <file>] [--family gemini]
          [--continue-prompt <text>] -- <agy args...>

Usage 2 - transparent pass-through (replace `agy` with `agy-run`):

  agy-run --model gemini-4-neon-high --output-format json -p "your task"

Wrapper options (must come first; `--` ends them explicitly):
  --out FILE            write final stdout atomically to FILE (+ FILE.attemptN.json snapshots)
  --err FILE            write wrapper log + stderr to FILE (+ FILE.attemptN.err snapshots)
  --max-swaps N         max automatic account swaps per run (default 3)
  --retry-delay SEC     pause after a successful swap before retrying (default 5)
  --timeout SEC         overall time budget for all attempts, 0 = unlimited (default 0)
  --prompt-file FILE    read the prompt from a UTF-8 file (avoids command-line length limits)
  --family NAME         swap family override: claude | gemini | gpt | argon
  --continue-prompt TXT prompt sent when resuming a conversation that already made progress
  --doctor              check discovered CLI binaries and shared swap_guard directory
  --version             print version and exit

On an HTTP 429 / quota error the wrapper takes the cross-process swap lock, runs
`agy-swap next --family <family>` at most once per family across all concurrent
callers, then resumes with `--conversation <id>`.

Environment: AGY_EXE, AGY_SWAP_EXE, AGY_SWAP_GUARD_DIR, AGY_DEFAULT_SWAP_FAMILY.
Exit codes: 0 ok, 1 agy reported an error, 2 usage error, 124 timeout,
127 agy not found, 130 interrupted; otherwise agy's own exit code.
"""

from __future__ import annotations

import ctypes
import math
import os
import select
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from agy_run import __version__
from agy_run.discovery import (
    resolve_agy,
    resolve_agy_swap,
    resolve_claude,
    resolve_codex,
    resolve_kiro,
)
from agy_run.mcp_core import child_env, kill_process_tree, popen_kwargs
from agy_run.swap_guard import (
    SWAP_FAMILIES,
    atomic_write_text,
    coordinate_swap,
    extract_error_surface,
    get_swap_snapshot,
    guard_dir,
    infer_swap_family,
    is_quota_error,
    is_resume_rejection_error,
    parse_agy_json,
)

DEFAULT_CONTINUE_PROMPT = (
    "The previous turn was interrupted by an account quota limit and the system has switched "
    "to a fresh account. Continue the original task exactly from where it stopped, do not repeat "
    "completed steps, and output the complete result."
)

PROMPT_FLAGS = ("-p", "--print", "--prompt")
CONV_FLAGS = ("--conversation", "--resume", "-r")
CONTINUE_FLAGS = ("-c", "--continue")
WRAPPER_FLAGS = (
    "--out",
    "--err",
    "--max-swaps",
    "--retry-delay",
    "--timeout",
    "--continue-prompt",
    "--prompt-file",
    "--family",
)

EXIT_USAGE = 2
EXIT_TIMEOUT = 124
EXIT_NOT_FOUND = 127
EXIT_INTERRUPTED = 130

# Safe single-argument length ceiling well below Windows CreateProcess (32,767) and Linux MAX_ARG_STRLEN (128 KiB).
_MAX_ARGV_PROMPT_CHARS = 16_000


def _extract_flag_value(args: list[str], flag_names: tuple[str, ...]) -> str:
    """Value of the first matching option (``--flag val`` or ``--flag=val``)."""
    for idx, token in enumerate(args):
        if token in flag_names and idx + 1 < len(args):
            return args[idx + 1]
        for fn in flag_names:
            if token.startswith(f"{fn}="):
                return token[len(fn) + 1 :]
    return ""


def _find_flag_index(args: list[str], flag_names: tuple[str, ...]) -> tuple[int, bool]:
    """Index of the first matching option and whether it is the inline ``--flag=val`` form."""
    for idx, token in enumerate(args):
        if token in flag_names:
            return idx, False
        for fn in flag_names:
            if token.startswith(f"{fn}="):
                return idx, True
    return -1, False


def _set_flag_value(args: list[str], flag_names: tuple[str, ...], value: str, default_flag: str) -> list[str]:
    """Replace the value of an existing option or append ``default_flag value``."""
    out = list(args)
    idx, inline = _find_flag_index(out, flag_names)
    if idx == -1:
        out.extend([default_flag, value])
    elif inline:
        out[idx] = f"{out[idx].split('=', 1)[0]}={value}"
    elif idx + 1 < len(out):
        out[idx + 1] = value
    else:
        out.append(value)
    return out


def _strip_value_flags(args: list[str], flag_names: tuple[str, ...]) -> list[str]:
    """Remove all occurrences of ``--flag value`` and ``--flag=value``."""
    out: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok in flag_names:
            i += 2 if i + 1 < n else 1
            continue
        if any(tok.startswith(f"{fn}=") for fn in flag_names):
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def _inject_prompt_from_file(args: list[str], prompt_text: str) -> list[str]:
    """Inject (or replace) the ``-p`` prompt with text read from ``--prompt-file``."""
    return _set_flag_value(args, PROMPT_FLAGS, prompt_text, "-p")


def _build_resume_args(orig_args: list[str], conv_id: str, continue_prompt: str, replace_prompt: bool) -> list[str]:
    """Resume arguments: drop ``-c``, set ``--conversation <id>``, optionally swap in the continue prompt."""
    args = [tok for tok in orig_args if tok not in CONTINUE_FLAGS]
    c_idx, c_inline = _find_flag_index(args, CONV_FLAGS)
    if c_idx != -1:
        if c_inline:
            args[c_idx] = f"{args[c_idx].split('=', 1)[0]}={conv_id}"
        elif c_idx + 1 < len(args):
            args[c_idx + 1] = conv_id
    else:
        p_idx, _ = _find_flag_index(args, PROMPT_FLAGS)
        pos = p_idx if p_idx != -1 else len(args)
        args = args[:pos] + ["--conversation", conv_id] + args[pos:]
    if replace_prompt:
        args = _set_flag_value(args, PROMPT_FLAGS, continue_prompt, "-p")
    return args


def _parse_number(flag: str, val: str, *, integer: bool = False) -> float:
    try:
        num = int(val) if integer else float(val)
    except ValueError as exc:
        kind = "an integer" if integer else "a number"
        raise ValueError(f"{flag} must be {kind}: {val}") from exc
    if not math.isfinite(num) or num < 0:
        raise ValueError(f"{flag} must be a finite non-negative value: {val}")
    return num


def _parse_wrapper_argv(argv: list[str]) -> tuple[dict[str, Any], list[str]]:
    """Consume leading wrapper options; stop at ``--`` or the first non-wrapper token."""
    opts: dict[str, Any] = {
        "out": None,
        "err": None,
        "max_swaps": 3,
        "retry_delay": 5.0,
        "timeout": 0.0,
        "continue_prompt": DEFAULT_CONTINUE_PROMPT,
        "prompt_file": None,
        "family": "",
    }
    i, n = 0, len(argv)
    while i < n:
        tok = argv[i]
        if tok == "--":
            return opts, list(argv[i + 1 :])
        flag, inline = None, None
        if tok in WRAPPER_FLAGS:
            flag = tok
        else:
            for wf in WRAPPER_FLAGS:
                if tok.startswith(f"{wf}="):
                    flag, inline = wf, tok[len(wf) + 1 :]
                    break
        if flag is None:
            return opts, list(argv[i:])
        if inline is None:
            if i + 1 >= n:
                raise ValueError(f"option {flag} requires a value")
            val = argv[i + 1]
            i += 2
        else:
            val = inline
            i += 1

        if flag == "--out":
            opts["out"] = val
        elif flag == "--err":
            opts["err"] = val
        elif flag == "--prompt-file":
            opts["prompt_file"] = val
        elif flag == "--continue-prompt":
            if not val.strip():
                raise ValueError("--continue-prompt must not be empty")
            opts["continue_prompt"] = val
        elif flag == "--family":
            low = val.strip().lower()
            if low not in SWAP_FAMILIES:
                raise ValueError(f"--family must be one of {'/'.join(SWAP_FAMILIES)}, got: {val}")
            opts["family"] = low
        elif flag == "--max-swaps":
            opts["max_swaps"] = int(_parse_number(flag, val, integer=True))
        elif flag == "--retry-delay":
            opts["retry_delay"] = _parse_number(flag, val)
        elif flag == "--timeout":
            opts["timeout"] = _parse_number(flag, val)
    return opts, []


def _append_log(path: str | None, text: str) -> None:
    """Append to ``--err`` file when given, otherwise write to stderr."""
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stderr.write(text)
        sys.stderr.flush()


def _run_agy_once(cmd: list[str], *, stdin_payload: str | None, timeout_s: float) -> tuple[int, str, str, bool]:
    """Run agy once; kill the whole child tree on timeout or Ctrl+C."""
    try:
        proc = subprocess.Popen(
            cmd,
            env=child_env(),
            stdin=subprocess.PIPE if stdin_payload is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_kwargs(),
        )
    except FileNotFoundError as exc:
        if getattr(exc, "winerror", None) == 206:
            return 1, "", f"[agy-run] command line too long to launch agy: {exc}\n", False
        return EXIT_NOT_FOUND, "", f"[agy-run] executable not found: {cmd[0] if cmd else '?'} ({exc})\n", False
    except OSError as exc:
        return 1, "", f"[agy-run] failed to launch agy: {exc}\n", False
    timed_out = False
    try:
        stdout_text, stderr_text = proc.communicate(input=stdin_payload, timeout=timeout_s if timeout_s > 0 else None)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        stdout_text, stderr_text = proc.communicate()
    except KeyboardInterrupt:
        kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=2)
        except Exception:  # noqa: BLE001
            pass
        raise
    return proc.returncode, stdout_text or "", stderr_text or "", timed_out


def _pipe_has_data(fd: int, wait_s: float = 0.1) -> bool:
    """Return True if a FIFO/pipe fd has buffered data (or becomes readable) within ``wait_s``."""
    if os.name == "nt":
        import msvcrt
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        peek = kernel32.PeekNamedPipe
        peek.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        peek.restype = wintypes.BOOL

        handle = msvcrt.get_osfhandle(fd)
        avail = wintypes.DWORD(0)
        deadline = time.monotonic() + wait_s
        while True:
            ok = peek(handle, None, 0, None, ctypes.byref(avail), None)
            if ok:
                if avail.value > 0:
                    return True
            else:
                # 109 == ERROR_BROKEN_PIPE (EOF with no remaining data)
                return ctypes.get_last_error() != 109
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    rlist, _, _ = select.select([fd], [], [], wait_s)
    return bool(rlist)


def _read_piped_stdin(*, has_explicit_prompt: bool) -> str | None:
    """Buffer piped stdin once so it can be replayed on every retry.

    When an explicit ``-p``/``--prompt``/``--prompt-file`` is already given and
    stdin is an idle open pipe (common under non-interactive IDE/agent runners),
    avoid blocking indefinitely waiting for EOF.
    """
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return None
        fd = sys.stdin.fileno()
        mode = os.fstat(fd).st_mode
        if stat.S_ISCHR(mode):
            return None
        if has_explicit_prompt and stat.S_ISFIFO(mode) and not _pipe_has_data(fd):
            return None
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        data = sys.stdin.read()
        return data or None
    except (OSError, ValueError):
        return None


def _run_doctor() -> int:
    """Print local CLI discovery and swap_guard configuration status."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    agy_cmd = resolve_agy()
    swap_cmd = resolve_agy_swap()
    claude_cmd = resolve_claude()
    kiro_cmd = resolve_kiro()
    codex_cmd = resolve_codex()
    gdir = guard_dir()

    def _fmt(cmd: list[str] | None, *, required: bool, hint: str) -> str:
        if cmd:
            return f"[OK] {' '.join(cmd)}"
        tag = "[MISSING]" if required else "[OPTIONAL]"
        return f"{tag} not found ({hint})"

    lines = [
        f"AGY-run {__version__} (Python {py_ver})",
        f"  agy        : {_fmt(agy_cmd, required=True, hint='install Antigravity CLI or set AGY_EXE')}",
        f"  agy-swap   : {_fmt(swap_cmd, required=False, hint='optional, needed for 429 auto-swap; set AGY_SWAP_EXE')}",
        f"  claude     : {_fmt(claude_cmd, required=False, hint='optional, needed for claude-cli-mcp; set CLAUDE_EXE')}",
        f"  kiro-cli   : {_fmt(kiro_cmd, required=False, hint='optional, needed for kiro-cli-mcp; set KIRO_EXE')}",
        f"  codex      : {_fmt(codex_cmd, required=False, hint='optional, needed for codex-cli-mcp; set CODEX_EXE')}",
        f"  guard_dir  : {gdir}",
    ]
    if swap_cmd:
        lines.append(
            "  tip        : agy-swap detected (zero extra config needed). "
            "Run 'agy-swap add' to sign in accounts, then 'agy-swap list' / 'agy-swap limits --refresh' to verify."
        )
    else:
        lines.append("  tip        : without agy-swap, MCP bridges and agy-run still work; 429 auto-swap is disabled.")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or raw_argv[0] in ("-h", "--help"):
        sys.stdout.write(__doc__ or "")
        return 0
    if raw_argv[0] == "--version":
        sys.stdout.write(f"agy-run {__version__}\n")
        return 0
    if raw_argv[0] == "--doctor":
        return _run_doctor()

    try:
        opts, agy_args = _parse_wrapper_argv(raw_argv)
    except ValueError as exc:
        sys.stderr.write(f"[agy-run] usage error: {exc}\n")
        return EXIT_USAGE

    prompt_file_stdin: str | None = None
    is_json_mode = _extract_flag_value(agy_args, ("--output-format",)).strip().lower() in ("json", "stream-json")

    if opts["prompt_file"]:
        pf = Path(str(opts["prompt_file"])).expanduser()
        if not pf.is_file():
            sys.stderr.write(f"[agy-run] --prompt-file not found: {pf}\n")
            return EXIT_USAGE
        prompt_text = pf.read_text(encoding="utf-8")
        if len(prompt_text) > _MAX_ARGV_PROMPT_CHARS:
            if not is_json_mode:
                sys.stderr.write(
                    f"[agy-run] --prompt-file ({len(prompt_text)} chars) exceeds safe command-line length; "
                    "pass --output-format json or --output-format stream-json so agy can read it from stdin.\n"
                )
                return EXIT_USAGE
            agy_args = _strip_value_flags(agy_args, PROMPT_FLAGS)
            prompt_file_stdin = prompt_text
        else:
            agy_args = _inject_prompt_from_file(agy_args, prompt_text)

    if not agy_args:
        sys.stderr.write("[agy-run] no arguments to pass through to agy.\n")
        return EXIT_USAGE

    agy_cmd = resolve_agy()
    if not agy_cmd:
        sys.stderr.write("[agy-run] agy executable not found (install the Antigravity CLI or set AGY_EXE).\n")
        return EXIT_NOT_FOUND

    if prompt_file_stdin is not None:
        stdin_payload: str | None = prompt_file_stdin
    else:
        has_explicit_prompt = _find_flag_index(agy_args, PROMPT_FLAGS)[0] != -1
        stdin_payload = _read_piped_stdin(has_explicit_prompt=has_explicit_prompt)
    orig_stdin_payload = stdin_payload

    out_path = str(opts["out"]) if opts["out"] else None
    err_path = str(opts["err"]) if opts["err"] else None
    max_swaps = int(opts["max_swaps"])
    retry_delay = float(opts["retry_delay"])
    total_timeout = float(opts["timeout"])
    continue_prompt = str(opts["continue_prompt"])

    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    if err_path:
        Path(err_path).parent.mkdir(parents=True, exist_ok=True)
        Path(err_path).write_text("", encoding="utf-8")

    family = str(opts["family"]) or infer_swap_family(_extract_flag_value(agy_args, ("--model",)))
    active_conv_id = _extract_flag_value(agy_args, CONV_FLAGS) or None
    ever_had_progress = False
    resumed_after_swap = False
    fresh_fallback_used = False
    cur_args = list(agy_args)
    swaps = 0
    attempt = 0
    overall_start = time.monotonic()
    rc, stdout_text, stderr_text, json_err, parsed = 0, "", "", False, {}

    def _elapsed() -> float:
        return time.monotonic() - overall_start

    try:
        while True:
            attempt += 1
            remaining = total_timeout - _elapsed() if total_timeout > 0 else 0.0
            if total_timeout > 0 and remaining <= 1.0:
                _append_log(err_path, f"[agy-run] overall timeout budget {total_timeout}s exhausted; giving up.\n")
                return EXIT_TIMEOUT

            snap = get_swap_snapshot(family)
            rc, stdout_text, stderr_text, timed_out = _run_agy_once(
                agy_cmd + cur_args, stdin_payload=stdin_payload, timeout_s=remaining
            )

            if out_path:
                Path(f"{out_path}.attempt{attempt}.json").write_text(stdout_text, encoding="utf-8")
            if err_path:
                Path(f"{err_path}.attempt{attempt}.err").write_text(stderr_text, encoding="utf-8")

            if timed_out:
                _append_log(err_path, f"[agy-run] attempt {attempt} exceeded the overall timeout ({total_timeout}s).\n")
                if out_path:
                    atomic_write_text(Path(out_path), stdout_text)
                elif stdout_text:
                    sys.stdout.write(stdout_text)
                    sys.stdout.flush()
                if stderr_text:
                    _append_log(err_path, stderr_text)
                return EXIT_TIMEOUT

            if is_json_mode:
                resp_text, parsed_cid, json_err, _, parsed = parse_agy_json(stdout_text)
            else:
                resp_text, parsed_cid, json_err, parsed = stdout_text, None, False, {}
            if parsed_cid:
                active_conv_id = parsed_cid

            failed = rc != 0 or json_err
            err_surface = extract_error_surface(stderr_text, parsed, resp_text, failed)

            if (
                failed
                and resumed_after_swap
                and not fresh_fallback_used
                and is_resume_rejection_error(err_surface)
            ):
                _append_log(
                    err_path,
                    f"[agy-run] attempt {attempt} conversation {active_conv_id} rejected after swap; "
                    "retrying fresh session with original prompt.\n",
                )
                fresh_fallback_used = True
                resumed_after_swap = False
                active_conv_id = None
                ever_had_progress = False
                cur_args = _strip_value_flags(
                    [tok for tok in agy_args if tok not in CONTINUE_FLAGS],
                    CONV_FLAGS,
                )
                stdin_payload = orig_stdin_payload
                continue

            quota_hit = failed and is_quota_error(err_surface)
            if not (quota_hit and swaps < max_swaps):
                if quota_hit:
                    _append_log(err_path, f"[agy-run] quota limit hit but max swaps ({max_swaps}) reached.\n")
                break

            swap_budget = 120
            if total_timeout > 0:
                rem_for_swap = int(total_timeout - _elapsed() - retry_delay)
                if rem_for_swap < 10:
                    _append_log(err_path, "[agy-run] not enough time budget left to swap accounts; stopping.\n")
                    break
                swap_budget = min(120, rem_for_swap)

            swap_info = coordinate_swap(family=family, attempt_snapshot=snap, swap_timeout_s=swap_budget)
            if not swap_info["ok"]:
                _append_log(
                    err_path,
                    f"[agy-run] attempt {attempt} hit a quota limit but the swap failed "
                    f"({swap_info['action']}): {swap_info['message']}\n",
                )
                break

            swaps += 1
            fresh_fallback_used = False
            # Latch progress across retries: once any turn has made progress, keep using
            # the continue prompt even if a subsequent attempt hits an instant 429 on an empty account.
            turn_had_progress = bool(parsed_cid) and int(parsed.get("num_turns") or 0) > 0
            ever_had_progress = ever_had_progress or turn_had_progress
            if active_conv_id and ever_had_progress:
                mode_desc = f"resuming conversation {active_conv_id}"
            elif active_conv_id:
                mode_desc = f"replaying original prompt in conversation {active_conv_id}"
            else:
                mode_desc = "no conversation id; rerunning the original prompt"
            _append_log(
                err_path,
                f"[agy-run] attempt {attempt} hit a quota limit -> {swap_info['action']} "
                f"({swap_info['message']}); {mode_desc}\n",
            )

            if retry_delay > 0:
                sleep_s = retry_delay
                if total_timeout > 0:
                    sleep_s = min(sleep_s, max(0.0, total_timeout - _elapsed() - 5.0))
                if sleep_s > 0:
                    time.sleep(sleep_s)

            if active_conv_id:
                cur_args = _build_resume_args(
                    agy_args, active_conv_id, continue_prompt, replace_prompt=ever_had_progress
                )
                resumed_after_swap = True
                if ever_had_progress:
                    stdin_payload = None
            else:
                cur_args = list(agy_args)
                resumed_after_swap = False
    except KeyboardInterrupt:
        _append_log(err_path, "[agy-run] interrupted (Ctrl+C); child process tree cleaned up.\n")
        return EXIT_INTERRUPTED

    if out_path:
        atomic_write_text(Path(out_path), stdout_text)
    elif stdout_text:
        sys.stdout.write(stdout_text)
        sys.stdout.flush()
    if stderr_text:
        _append_log(err_path, stderr_text)

    final_rc = rc if rc != 0 else (1 if json_err else 0)
    if out_path:
        status_val = parsed.get("status") if isinstance(parsed, dict) else None
        print(f"agy-run done: attempts={attempt} swaps={swaps} rc={final_rc} status={status_val}")
    return final_rc


if __name__ == "__main__":
    raise SystemExit(main())
