<p align="center">
  <img src="../assets/logo.svg" alt="AGY-run logo" width="64" height="64">
</p>

# AGY-run Architecture

This document details how AGY-run coordinates cross-process account swaps, detects genuine quota errors,
resumes interrupted conversations, and prevents multi-agent MCP recursion. For installation and usage, see
the [README](../README.md) ([English](../README.en.md)).

<p align="center">
  <img src="../assets/architecture.svg" alt="AGY-run architecture overview" width="94%">
</p>

## Package layout & responsibilities

| Module | CLI entry point | Responsibility |
| --- | --- | --- |
| `agy_run.discovery` | — | Cross-platform executable discovery (`env override` → known dirs → `PATH`), `.py` interpreter wrapping, Windows npm `.cmd` → `node <cli.js>` rewriting |
| `agy_run.swap_guard` | — | Cross-process file mutex, per-family monotonic `family_seqs` state, wall-clock-safe debounce, error-surface extraction, precise 429 detection, `agy` JSON parsing, atomic writes |
| `agy_run.mcp_core` | — | Pure-stdlib stdio JSON-RPC 2.0 loop, argument validation & injection guards, subprocess runner with tree-kill, ANSI stripping and 32 KB output truncation |
| `agy_run.cli` | `agy-run` (`python -m agy_run`) | Drop-in `agy` wrapper: archive & pass-through modes, `--prompt-file`, stdin replay, swap-and-resume loop |
| `agy_run.agy_mcp` | `agy-mcp` | `ask_agy` (plus compatible `ask_gemini`) backed by `agy`, integrated with `swap_guard` (up to 2 auto-swaps per call) |
| `agy_run.claude_mcp` | `claude-cli-mcp` | `ask_claude` backed by `claude`, read-only `plan` default and `disable_mcp=true` isolation |
| `agy_run.kiro_mcp` | `kiro-cli-mcp` | `ask_kiro` backed by `kiro-cli`, read-only tool allowlist (`fs_read,grep,glob,code,introspect`) and optional `mode="spec"` |
| `agy_run.codex_mcp` | `codex-cli-mcp` | `ask_codex` (plus compatible `codex`) backed by `codex exec - --json`, stdin prompts, read-only sandbox default, unrestricted `model` and `effort` pass-through up to `ultra` |

Runtime dependencies: **none** (Python ≥ 3.10 standard library only).

## Shared guard directory

All coordinating processes (`agy-mcp` servers and `agy-run` workers) resolve the same directory:
`$AGY_SWAP_GUARD_DIR` if set, otherwise `~/.gemini/agy-swap/.agy_swap_guard`.

```text
<guard dir>/
├── swap.lock         # zero-byte lock file; byte 0 is locked
└── last_swap.json    # latest swap state, replaced atomically
```

`last_swap.json`:

```json
{
  "swap_seq": 12,
  "family_seqs": { "gemini": 8, "claude": 4 },
  "last_swap_ts": 1767225600.0,
  "last_swap_iso": "2026-01-01T00:00:00",
  "family": "gemini",
  "pid": 4242
}
```

- `swap_seq`: global counter of successful swaps across all families.
- `family_seqs[family]`: **monotonic** counter per model family (`claude`, `gemini`, `gpt`, `argon`). This is
  the sole field used for causal de-duplication.
- `last_swap_ts`: wall-clock timestamp used only for the bounded short debounce between two real swaps.

## Cross-process locking

- **Windows:** `msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)` on byte 0.
- **macOS / Linux:** `fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)`.

Design details:

- The lock file is opened in `a+b` mode and **never written to**, eliminating cold-start races on Windows
  where one process writes bytes while another acquires a mandatory byte-range lock.
- Locking is non-blocking and polled (default 0.2 s) against a monotonic deadline, so a stuck holder raises a
  clean `TimeoutError` rather than hanging forever.
- Only retryable contention errors (`EACCES`, `EAGAIN`, `EDEADLK`, Windows sharing/lock errors `5`/`32`/`33`)
  trigger polling; permanent filesystem errors propagate immediately.

## Swap coordination algorithm

```mermaid
flowchart TD
    A["Before attempt: snap = family_seqs[family]"] --> B["Run agy"]
    B --> C{"Failed and quota error?"}
    C -->|"no"| Z["Return result"]
    C -->|"yes"| D{"swaps < max_swaps and budget left?"}
    D -->|"no"| Z
    D -->|"yes"| E["Acquire swap.lock"]
    E --> F{"family_seqs[family] > snap?"}
    F -->|"yes"| G["reused_recent_swap: release lock"]
    F -->|"no"| H{"0 <= now - last_swap_ts < min_gap?"}
    H -->|"yes"| I["Sleep clamped remainder (<= min_gap)"]
    H -->|"no"| J["Run: agy-swap next --family"]
    I --> J
    J --> K{"Swap ok?"}
    K -->|"no"| L["swap_failed: release lock & stop"]
    K -->|"yes"| M["Increment family_seqs[family], atomic write, release lock"]
    G --> N["Apply resume rules"]
    M --> N
    N --> A
```

### Why concurrent failures coalesce into one swap

Every worker reads `get_swap_snapshot(family)` **before** spawning `agy`. When four workers fail on the same
exhausted account, all four hold the same snapshot (e.g. `7`). Worker 1 acquires the lock first, sees
`cur_fam_seq == 7`, rotates the account, and atomically writes `8`. Workers 2–4 then acquire the lock in turn,
observe `8 > 7`, receive `action="reused_recent_swap"`, and retry immediately without touching `agy-swap`.

### Why consecutive empty accounts do not stall

Because the reuse check is causal (`cur_fam_seq > snap_fam_seq`) rather than a fixed cooldown window: if the
newly rotated account is also out of quota, the next attempt snapshots `8`, fails, enters the lock seeing
`8 == 8`, and rotates again immediately. The only delay between two real swaps is a short debounce
(`MIN_SWAP_GAP_SECONDS = 5.0`), applied strictly when `0.0 <= elapsed < min_gap_s` and clamped to
`min_gap_s`, making it completely immune to wall-clock rollback or forward jumps.

### Model-family isolation

Explicit `--family` (in `agy-run`) or `family` (in `ask_agy`) always takes precedence over `--model`
inference. Otherwise, `infer_swap_family(model)` resolves the family as:

| Substring in `--model` | Swap family |
| --- | --- |
| `claude` | `claude` |
| `argon` | `argon` |
| `gpt` | `gpt` |
| *(anything else / unset)* | `$AGY_DEFAULT_SWAP_FAMILY`, else `gemini` |

Each family tracks its own key in `family_seqs`, so a `gemini` rotation never suppresses a `claude` worker's
swap.

### Fault tolerance

- Missing `agy-swap` or non-zero exit returns `swap_failed`; the caller stops retrying immediately instead of
  spinning.
- If `agy-swap` succeeded but persisting `last_swap.json` fails, `coordinate_swap` still returns `ok=True`
  with a warning note so a completed swap is never treated as a failure.
- Lock timeout or unexpected error returns `lock_or_internal_error`.

## Precise quota detection

Only the **error surface** (`extract_error_surface`) is scanned:

1. Non-empty `stderr`.
2. The JSON `error` field (when present).
3. The response body **only** when the invocation is already marked failed (`rc != 0` or JSON error) and no
   structured `error` field was provided.

Normal stdout of a succeeding run is never scanned. A hit requires either a high-confidence phrase
(`resource_exhausted`, `quota exceeded`, `quota exhausted`, `rate limit exceeded`, `too many requests`,
`usage limit reached`, `credits balance is too low`, `capacity exhausted`, …) or a context-bound 429 match
(`HTTP/1.1 429`, `status code: 429`, `error: 429`, `429 Too Many Requests`, `429 RESOURCE_EXHAUSTED`, …).
Bare numbers such as `port 4290` or `line 429` never match.

## Conversation resume rules

Both `agy-run` and `agy-mcp` retain the latest `conversation_id` parsed from `agy --output-format json` or `stream-json` (automatically unwrapping `{"event": "result", "result": {...}}` envelopes and preserving `conversation_id` from partial streams):

| Condition after quota failure | Next attempt |
| --- | --- |
| `conversation_id` present **and** `num_turns > 0` | Pass `--conversation <id>` (or `--resume <id>` in `agy-mcp`), replace prompt with the continue prompt, drop piped stdin |
| `conversation_id` present, `num_turns == 0` | Pass `--conversation <id>`, preserve the **original** prompt so turn-0 work is not lost |
| No `conversation_id` | Replay original arguments and buffered piped stdin unchanged |
| Post-swap `--conversation` rejected by new account (`not found` / `permission denied`) | Automatic **one-shot fallback** per swap: drop `--conversation`, restore the original prompt and stdin, and retry in a fresh session on the new account (never drops a caller-supplied `session_id` if no swap occurred) |

Conflicting `-c` / `--continue` flags are stripped before adding `--conversation`, and both `--flag val` and
`--flag=val` forms are handled cleanly. Oversized prompts (`ask_agy` always; `agy-run --prompt-file` above 16,000 chars with `--output-format json`/`stream-json`) are delivered via `stdin` to avoid Windows 32 KB `CreateProcess` and Linux 128 KiB `MAX_ARG_STRLEN` command-line limits.

## Anti-recursion & security boundaries

1. **Non-cyclic host graph:** Antigravity never mounts `agy-mcp`; Claude Code never mounts `claude-cli-mcp`; Codex never mounts `codex-cli-mcp`.
2. **Child MCP stripping:** `claude-cli-mcp` passes `--strict-mcp-config --mcp-config '{"mcpServers":{}}'`
   by default (`disable_mcp=true`), preventing callback loops and prompt-cache inflation.
3. **Single-Writer read-only defaults:** `agy --mode plan`, `claude --permission-mode plan`, `kiro-cli
   --trust-tools fs_read,grep,glob,code,introspect`, `codex exec --sandbox read-only`.
4. **Argument & shell safety:** option tokens (`session_id`, `model`, `effort`, `family`, `mode`, `sandbox`, `profile`, `image`) are
   validated to reject newlines, NUL bytes, and leading `-`; every subprocess is spawned with an `argv` list (never
   `shell=True`); Windows console scripts install as native `.exe` launchers, and discovered npm `.cmd`/`.ps1`
   wrappers (like `claude.cmd` and `codex.cmd`) are rewritten to `[node, <package>/cli.js]`.

## Process hygiene & atomic persistence

- **Process-tree termination:** Windows spawns with `CREATE_NO_WINDOW` and cleans up via `taskkill /T /F /PID`;
  macOS and Linux spawn with `start_new_session=True` and clean up via `os.killpg(os.getpgid(pid), SIGKILL)`.
- **Output safety:** ANSI escape codes are stripped and responses above 32,000 characters are head/tail
  truncated (70% head / 30% tail) before returning to the MCP host.
- **Atomic writes:** `atomic_write_text` writes to a PID/thread/UUID-scoped temp file, flushes + `fsync`s,
  and calls `os.replace` with linear backoff retries to survive transient Windows sharing violations, always
  removing stale temp files on failure.
