"""Global account-swap coordinator shared by every agy caller on the machine.

Highlights
----------
* Cross-process file mutex (Windows ``msvcrt.LK_NBLCK`` / POSIX ``fcntl.flock``)
  so MCP servers and any number of background ``agy-run`` workers serialize swaps.
* Per-model-family monotonic ``family_seqs`` for causal de-duplication: a worker
  that hit a quota error only swaps if nobody else swapped *its* family since the
  worker's attempt started. N concurrent workers hitting 429 cause exactly one swap.
* Debounce gap clamped to ``[0, min_gap_s]`` so a wall-clock jump backwards can
  never stall callers, and an empty account is never stuck behind a fixed cooldown.
* Windows-safe atomic state writes (unique temp file + fsync + ``os.replace``
  with back-off retries).
* High-confidence HTTP 429 / quota error detection that ignores stray "429"
  substrings in timestamps, ports or line numbers.
* Robust parsing of ``agy --output-format json`` output.

State location: ``$AGY_SWAP_GUARD_DIR`` or ``~/.gemini/agy-swap/.agy_swap_guard``.
"""

from __future__ import annotations

import errno
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from agy_run.discovery import resolve_agy, resolve_agy_swap
from agy_run.mcp_core import run_cli_process

ENV_GUARD_DIR = "AGY_SWAP_GUARD_DIR"
ENV_DEFAULT_FAMILY = "AGY_DEFAULT_SWAP_FAMILY"

SWAP_FAMILIES = ("claude", "gemini", "gpt", "argon")

# Minimum gap (seconds) between two real swaps.
MIN_SWAP_GAP_SECONDS = 5.0

HTTP_429_RE = re.compile(
    r"(?:http[/\s]*\d(?:\.\d)?\s+|status(?:\s+code)?[:=\s]+|code[:=\s]+|error[:=\s]+)\b429\b"
    r"|\b429\b\s*(?:too\s+many|resource_exhausted|rate[\s_-]*limit)",
    re.IGNORECASE,
)

QUOTA_ERROR_PHRASES = (
    "resource_exhausted",
    "credits balance is too low",
    "quota exceeded",
    "quota exhausted",
    "quota reached",
    "out of quota",
    "insufficient quota",
    "rate limit exceeded",
    "rate_limit_exceeded",
    "too many requests",
    "usage limit reached",
    "limit reached",
    "capacity exhausted",
)

_RESUME_REJECT_RE = re.compile(
    r"(?:conversation|session)[^\n]{0,120}(?:not\s+found|does\s+not\s+exist|invalid|unknown|"
    r"permission\s+denied|access\s+denied|forbidden|unauthorized|not\s+owned|"
    r"does\s+not\s+belong|cannot\s+be\s+resumed)"
    r"|cannot\s+resume\b"
    r"|failed\s+to\s+(?:load|open|resume)\s+(?:conversation|session)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Paths (resolved lazily so env overrides apply at call time)
# ---------------------------------------------------------------------------


def guard_dir() -> Path:
    override = os.environ.get(ENV_GUARD_DIR, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".gemini" / "agy-swap" / ".agy_swap_guard"


def lock_file() -> Path:
    return guard_dir() / "swap.lock"


def state_file() -> Path:
    return guard_dir() / "last_swap.json"


# Backward-compatible resolvers returning a single path string.
def resolve_agy_exe() -> str | None:
    cmd = resolve_agy()
    return cmd[-1] if cmd else None


def resolve_agy_swap_exe() -> str | None:
    cmd = resolve_agy_swap()
    return cmd[-1] if cmd else None


# ---------------------------------------------------------------------------
# Classification & parsing
# ---------------------------------------------------------------------------


def infer_swap_family(model: str, default_family: str = "") -> str:
    """Map a model id to an agy-swap family (claude / gemini / gpt / argon)."""
    m = (model or "").lower()
    if "claude" in m:
        return "claude"
    if "argon" in m:
        return "argon"
    if "gpt" in m:
        return "gpt"
    fallback = (default_family or os.environ.get(ENV_DEFAULT_FAMILY) or "gemini").strip().lower()
    return fallback if fallback in SWAP_FAMILIES else "gemini"


def is_quota_error(text: str) -> bool:
    """True only for high-confidence quota phrases or a properly bounded HTTP 429."""
    raw = text or ""
    if not raw.strip():
        return False
    low = raw.lower()
    if any(phrase in low for phrase in QUOTA_ERROR_PHRASES):
        return True
    return bool(HTTP_429_RE.search(raw))


def is_resume_rejection_error(text: str) -> bool:
    """True when ``agy`` rejects resuming a conversation ID (e.g. across accounts after a swap)."""
    raw = text or ""
    if not raw.strip() or is_quota_error(raw):
        return False
    return bool(_RESUME_REJECT_RE.search(raw))


def extract_error_surface(stderr_text: str, parsed: dict[str, Any], resp_text: str, is_err: bool) -> str:
    """Collect only real error channels (never scan successful answer bodies)."""
    parts: list[str] = []
    if stderr_text and stderr_text.strip():
        parts.append(stderr_text.strip())
    err_field = parsed.get("error") if isinstance(parsed, dict) else None
    if err_field:
        parts.append(json.dumps(err_field, ensure_ascii=False) if isinstance(err_field, (dict, list)) else str(err_field))
    elif is_err and resp_text and resp_text.strip():
        parts.append(resp_text.strip())
    return "\n".join(parts)


_AGY_KEYS = ("response", "conversation_id", "status", "result", "error")
_AGY_RESULT_KEYS = ("response", "status", "result", "error")


def _extract_stream_conv_id(data: dict[str, Any]) -> str | None:
    sid = data.get("conversation_id") or data.get("session_id")
    if isinstance(sid, str) and sid.strip():
        return sid.strip()
    for nested_key in ("result", "step_update", "init"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            nsid = nested.get("conversation_id") or nested.get("session_id")
            if isinstance(nsid, str) and nsid.strip():
                return nsid.strip()
    return None


def _unpack_agy_dict(
    data: dict[str, Any],
    *,
    fallback_sid: str | None = None,
) -> tuple[str, str | None, bool, str | None, dict[str, Any]]:
    # Unwrap `agy --output-format stream-json` result envelopes:
    # {"event": "result", "result": {"conversation_id": ..., "status": ..., "response": ...}}
    if isinstance(data.get("result"), dict):
        inner = dict(data["result"])
        top_sid = data.get("conversation_id") or data.get("session_id")
        if top_sid and not (inner.get("conversation_id") or inner.get("session_id")):
            inner["conversation_id"] = top_sid
        data = inner

    resp = str(data.get("response") or data.get("result") or "")
    sid = data.get("conversation_id") or data.get("session_id") or fallback_sid
    status = str(data.get("status") or "").upper()
    is_err = bool(data.get("is_error")) or (status not in ("", "SUCCESS", "OK", "COMPLETED"))
    note = f"turns: {data['num_turns']}" if data.get("num_turns") is not None else None
    if is_err and not resp:
        err_val = data.get("error")
        resp = str(err_val) if err_val else json.dumps(data, ensure_ascii=False)
    return resp, str(sid) if sid else None, is_err, note, data


def parse_agy_json(raw_stdout: str) -> tuple[str, str | None, bool, str | None, dict[str, Any]]:
    """Parse ``agy --output-format json`` and ``stream-json`` output.

    Returns ``(response_text, conversation_id, is_error, note, parsed_dict)``.
    Scans lines from the end first (stream / log noise tolerant), unwraps
    ``stream-json`` ``result`` envelopes, preserves ``conversation_id`` from
    partial streams, and falls back to pretty-printed multi-line JSON.
    """
    text = (raw_stdout or "").strip()
    if not text:
        return "", None, False, None, {}

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    parsed_objs: list[dict[str, Any]] = []
    stream_sid: str | None = None
    for ln in reversed(lines):
        if not ln.startswith("{"):
            continue
        try:
            data = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        if not stream_sid:
            stream_sid = _extract_stream_conv_id(data)
        parsed_objs.append(data)

    for data in parsed_objs:
        if any(k in data for k in _AGY_RESULT_KEYS):
            return _unpack_agy_dict(data, fallback_sid=stream_sid)
    for data in parsed_objs:
        if any(k in data for k in _AGY_KEYS):
            return _unpack_agy_dict(data, fallback_sid=stream_sid)

    first, last = text.find("{"), text.rfind("}")
    if first != -1 and last > first:
        try:
            data = json.loads(text[first : last + 1])
            if isinstance(data, dict) and any(k in data for k in _AGY_KEYS):
                return _unpack_agy_dict(data, fallback_sid=stream_sid)
        except json.JSONDecodeError:
            pass
    return text, stream_sid, False, None, {}


# ---------------------------------------------------------------------------
# Cross-process lock & atomic state
# ---------------------------------------------------------------------------


def _is_lock_contention(exc: OSError) -> bool:
    """Retryable lock contention vs. a permanent filesystem error."""
    if getattr(exc, "winerror", None) in (32, 33, 5):
        return True
    return exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK)


@contextmanager
def acquire_global_lock(
    lock_path: Path | None = None,
    timeout_s: float = 180.0,
    poll_interval_s: float = 0.2,
) -> Iterator[None]:
    """Exclusive cross-process lock on ``lock_path`` (non-blocking polling with deadline).

    The file is opened in append mode and never written, which avoids the
    cold-start race of mandatory byte-range locks on Windows.
    """
    path = Path(lock_path) if lock_path is not None else lock_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+b")
    locked = False
    deadline = time.monotonic() + max(0.05, float(timeout_s))
    try:
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError as exc:
                if not _is_lock_contention(exc):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out after {round(timeout_s, 1)}s waiting for swap lock: {path}") from exc
                time.sleep(poll_interval_s)
        yield
    finally:
        if locked:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


# Backward-compatible private alias.
_acquire_global_lock = acquire_global_lock


def atomic_write_text(path: Path, content: str, retries: int = 8, delay_s: float = 0.05) -> None:
    """Atomic write: unique temp file + fsync + ``os.replace`` with back-off (Windows-safe)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    unique = f"{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex[:8]}"
    tmp_path = path.with_name(f"{path.name}.{unique}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        for idx in range(max(1, retries)):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if idx + 1 >= retries:
                    raise
                time.sleep(delay_s * (idx + 1))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def read_state(state_path: Path | None = None) -> dict[str, Any]:
    """Read the last-swap state with short retries for transient Windows sharing violations."""
    path = Path(state_path) if state_path is not None else state_file()
    for idx in range(3):
        try:
            if not path.exists():
                return {}
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except PermissionError:
            if idx < 2:
                time.sleep(0.03 * (idx + 1))
        except Exception:  # noqa: BLE001 - corrupt state is treated as empty
            return {}
    return {}


_read_state = read_state


def _int(val: Any) -> int:
    try:
        return int(val or 0)
    except (TypeError, ValueError):
        return 0


def _float(val: Any) -> float:
    try:
        return float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0


def get_swap_snapshot(family: str, state_path: Path | None = None) -> dict[str, Any]:
    """Snapshot the monotonic sequence numbers *before* each agy attempt."""
    state = read_state(state_path)
    fam_seqs = state.get("family_seqs") if isinstance(state.get("family_seqs"), dict) else {}
    return {
        "swap_seq": _int(state.get("swap_seq")),
        "family_seq": _int(fam_seqs.get(family)),
        "family": family,
        "ts": time.time(),
    }


def _default_swap_runner(family: str, timeout_s: int) -> tuple[bool, str]:
    cmd = resolve_agy_swap()
    if not cmd:
        return False, "agy-swap executable not found (install it or set AGY_SWAP_EXE)"
    res = run_cli_process(cmd + ["next", "--family", family], stdin_text=None, timeout_s=max(5, int(timeout_s)))
    detail = (res["stdout"] + "\n" + res["stderr"]).strip()
    ok = bool(res["ok"])
    return ok, detail or ("swapped" if ok else f"exit code {res['returncode']}")


def coordinate_swap(
    *,
    family: str,
    attempt_snapshot: dict[str, Any] | None = None,
    attempt_started_at: float | None = None,
    lock_path: Path | None = None,
    state_path: Path | None = None,
    swap_timeout_s: int = 120,
    min_gap_s: float = MIN_SWAP_GAP_SECONDS,
    swap_runner: Callable[[str], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Coordinate one account swap for ``family`` under the global lock.

    * With ``attempt_snapshot``: if the family's sequence advanced since the
      snapshot, another process already swapped -> reuse (``reused_recent_swap``).
    * Legacy ``attempt_started_at``: reuse if the same family swapped after it.
    * Debounce sleeps only for ``0 <= elapsed < min_gap_s`` and never longer than
      ``min_gap_s`` (immune to wall-clock rollback).
    * If the swap succeeded but persisting state fails, still return ``ok=True``.

    Returns ``{"ok", "action", "message", "swap_seq", "family_seq", "last_swap_ts"}``
    where ``action`` is ``swapped`` / ``reused_recent_swap`` / ``swap_failed`` /
    ``lock_or_internal_error``.
    """
    lpath = Path(lock_path) if lock_path is not None else lock_file()
    spath = Path(state_path) if state_path is not None else state_file()
    lock_wait_s = max(5.0, min(180.0, float(swap_timeout_s)))
    try:
        with acquire_global_lock(lock_path=lpath, timeout_s=lock_wait_s):
            state = read_state(spath)
            cur_seq = _int(state.get("swap_seq"))
            fam_seqs = dict(state["family_seqs"]) if isinstance(state.get("family_seqs"), dict) else {}
            cur_fam_seq = _int(fam_seqs.get(family))
            last_ts = _float(state.get("last_swap_ts"))

            base = {"swap_seq": cur_seq, "family_seq": cur_fam_seq, "last_swap_ts": last_ts}

            reused = False
            if attempt_snapshot is not None:
                reused = cur_fam_seq > _int(attempt_snapshot.get("family_seq"))
            elif attempt_started_at is not None and last_ts > 0.0:
                reused = state.get("family") == family and attempt_started_at < last_ts
            if reused:
                return {
                    "ok": True,
                    "action": "reused_recent_swap",
                    "message": f"another process already swapped the {family} family (seq={cur_fam_seq}); reusing it",
                    **base,
                }

            now = time.time()
            elapsed = now - last_ts
            if last_ts > 0.0 and 0.0 <= elapsed < min_gap_s:
                wait_s = min(min_gap_s, max(0.0, min_gap_s - elapsed))
                if wait_s > 0:
                    time.sleep(wait_s)

            if swap_runner is not None:
                ok, detail = swap_runner(family)
            else:
                ok, detail = _default_swap_runner(family, swap_timeout_s)
            if not ok:
                return {"ok": False, "action": "swap_failed", "message": detail, **base}

            new_ts = time.time()
            fam_seqs[family] = cur_fam_seq + 1
            new_state = {
                "swap_seq": cur_seq + 1,
                "family_seqs": fam_seqs,
                "last_swap_ts": new_ts,
                "last_swap_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(new_ts)),
                "family": family,
                "pid": os.getpid(),
            }
            warn = ""
            try:
                atomic_write_text(spath, json.dumps(new_state, ensure_ascii=False, indent=2) + "\n")
            except Exception as write_exc:  # noqa: BLE001
                warn = f" (warning: failed to persist swap state: {write_exc})"
            return {
                "ok": True,
                "action": "swapped",
                "message": (detail or "swapped") + warn,
                "swap_seq": cur_seq + 1,
                "family_seq": cur_fam_seq + 1,
                "last_swap_ts": new_ts,
            }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "action": "lock_or_internal_error",
            "message": str(exc),
            "swap_seq": 0,
            "family_seq": 0,
            "last_swap_ts": 0.0,
        }
