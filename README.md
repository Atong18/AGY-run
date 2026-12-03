<div align="center">

<img src="assets/banner.svg" alt="AGY-run — quota-aware multi-CLI bridge for Antigravity, Claude Code, Kiro and Codex" width="100%">

<p>
  <b>English</b> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p>
  <a href="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml"><img src="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-3776AB?logo=python&logoColor=white" alt="Python >= 3.10">
  <img src="https://img.shields.io/badge/dependencies-zero-2ea44f" alt="Zero dependencies">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6f42c1" alt="Cross-platform">
  <img src="https://img.shields.io/badge/MCP-compatible-ff6f00" alt="MCP compatible">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

<p><b>Let your AI coding CLIs call each other — and keep running when an account hits its quota.</b></p>

</div>

---

**AGY-run** is a zero-dependency Python toolkit (pure standard library, Python 3.10+) that connects the
official CLIs you already subscribe to — **Antigravity (`agy`)**, **Claude Code (`claude`)**, **Kiro
(`kiro-cli`)** and **Codex (`codex`)** — via anti-recursion stdio MCP servers, and wraps `agy` in a
**quota-aware auto-swap runner**. When an `agy` run hits HTTP 429 or "quota exhausted", AGY-run rotates to
the next account of the same model family through [`agy-swap`](https://github.com/aklkbqx/agy-swap) and
**resumes the same conversation** with `--conversation`.

What makes it safe under heavy concurrency: every MCP server (`agy-mcp`) and every background `agy-run`
worker on the machine **shares one cross-process mutex lock and one monotonic per-family swap counter
(`family_seqs`)**. Four workers hitting 429 at the same instant trigger **one** account swap, not four —
and consecutive empty accounts are rotated immediately without getting stuck behind a fixed cooldown.

## Table of contents

- [Why AGY-run](#why-agy-run)
- [Features](#features)
- [How it works](#how-it-works)
- [Installation](#installation)
- [Quick start](#quick-start)
- [`agy-run`: the auto-swap runner](#agy-run-the-auto-swap-runner)
- [MCP servers](#mcp-servers)
- [Anti-recursion host setup](#anti-recursion-host-setup)
- [Single Writer principle](#single-writer-principle)
- [Environment variables](#environment-variables)
- [Working with agy-swap](#working-with-agy-swap)
- [Comparison](#comparison)
- [Development & tests](#development--tests)
- [FAQ](#faq)
- [Acknowledgements](#acknowledgements)
- [License](#license)

## Why AGY-run

| Pain point | What AGY-run does |
| --- | --- |
| Each coding CLI is an island; getting a second opinion across Antigravity, Claude Code, Kiro and Codex means manual copy-paste. | Exposes `agy`, `claude` and `kiro-cli` as stdio **MCP servers** (`ask_agy`, `ask_claude`, `ask_kiro`), paired cleanly with `codex mcp-server`. |
| A long `agy` job fails mid-run with `429 RESOURCE_EXHAUSTED`. | `agy-run` and `agy-mcp` detect genuine quota errors, swap account for the matching **model family**, and **resume the conversation** instead of restarting. |
| Several parallel workers hit 429 together and each one rotates — burning through your whole account pool. | A **cross-process file lock** plus monotonic per-family `family_seqs` counters coalesce concurrent failures into **a single swap**. |
| API reverse proxies are brittle, extract tokens from official clients, and add third-party risk. | **No proxy, no token handling.** AGY-run spawns only the official CLIs using their own logged-in sessions. |
| Windows `.cmd` / `.bat` shims expose CLI wrappers to the *BatBadBut* argument-injection class of bugs. | Installed entry points are **native `.exe` launchers** on Windows, and npm `.cmd` shims (e.g. `claude.cmd`) are rewritten directly to `node <cli.js>` — never through `cmd.exe`. |
| Agents calling agents calling agents… | Each host registers only the *other* CLIs, delegates default to **read-only**, and Claude children start **with MCP servers disabled**. |

## Features

- 🔒 **Shared cross-process mutex** — `msvcrt.LK_NBLCK` byte-range locking on Windows and `fcntl.flock` on macOS/Linux; `agy-mcp` and any number of `agy-run` workers coordinate through one lock file.
- 🔢 **Causal de-duplication via `family_seqs`** — every attempt snapshots its model family's monotonic counter before running; if the counter advanced while you failed, another process already swapped and you simply retry.
- 🧭 **Family-scoped rotation** — `claude`, `gemini`, `gpt` and `argon` families are inferred from `--model` (or forced via `--family`) and stay completely isolated from each other.
- ⏱️ **Wall-clock-safe debounce** — only a short bounded debounce (default 5 s) separates real swaps; immune to system clock jumps, and never a fixed cooldown that stalls on back-to-back empty accounts.
- 🎯 **Precise 429 & quota detection** — scans only the error surface (stderr, JSON `error`, or failed body) with boundary-aware patterns so a `429` in a timestamp, port or line number never causes a false swap.
- ♻️ **Smart session resume** — tracks `active_conv_id`; resumes with `--conversation` and a continue prompt once progress was made (`num_turns > 0`), or replays the original prompt on an immediate turn-0 429.
- 🗂️ **Dual runner modes** — *archive mode* (`--out` / `--err` + per-attempt `.attemptN` snapshots) for parallel batch workers, and *transparent pass-through mode* as a drop-in replacement for `agy`.
- 📄 **`--prompt-file` & stdin replay** — load huge prompts from a UTF-8 file to bypass Windows command-line limits; piped stdin is buffered once and replayed across retries without blocking on idle non-interactive pipes.
- 🧹 **Process hygiene & atomic writes** — timeouts and Ctrl+C terminate the entire child process tree (`taskkill /T /F` on Windows, process-group `SIGKILL` on Unix); state and `--out` files use `fsync` + `os.replace` with Windows-friendly backoff retries.
- 🪶 **Zero runtime dependencies** — pure Python ≥ 3.10 standard library.

## How it works

### Multi-host anti-recursion topology

<p align="center">
  <img src="assets/architecture.svg" alt="AGY-run architecture: hosts, MCP bridges, shared swap guard" width="94%">
</p>

```mermaid
flowchart LR
    subgraph Hosts["MCP hosts (Single Writer lives here)"]
        AG["Antigravity"]
        CC["Claude Code"]
        CX["Codex"]
    end

    subgraph Bridges["AGY-run stdio MCP servers (read-only by default)"]
        AM["agy-mcp: ask_agy"]
        CM["claude-cli-mcp: ask_claude"]
        KM["kiro-cli-mcp: ask_kiro"]
    end

    subgraph Workers["Concurrent background jobs"]
        W1["agy-run worker 1"]
        W2["agy-run worker 2"]
        WN["agy-run worker N"]
    end

    subgraph CLIs["Official CLIs (local subscriptions)"]
        AGY["agy"]
        CL["claude"]
        KR["kiro-cli"]
    end

    AG -->|"registers"| CM
    AG -->|"registers"| KM
    CC -->|"registers"| AM
    CC -->|"registers"| KM
    CX -->|"registers"| AM
    CX -->|"registers"| CM

    AM --> AGY
    CM -->|"disable_mcp=true"| CL
    KM -->|"read-only tool allowlist"| KR
    W1 --> AGY
    W2 --> AGY
    WN --> AGY

    AM -.->|"429 / quota"| G
    W1 -.->|"429 / quota"| G
    W2 -.->|"429 / quota"| G
    WN -.->|"429 / quota"| G

    G[("swap_guard: swap.lock + family_seqs")] -->|"agy-swap next --family"| SW["agy-swap"]
```

A host never registers its own bridge (Antigravity omits `agy-mcp`; Claude Code omits `claude-cli-mcp`),
and `claude-cli-mcp` launches child `claude` processes with `--strict-mcp-config --mcp-config '{"mcpServers":{}}'`
by default — eliminating both recursive loops and prompt-cache bloat from nested MCP schemas.

### Cross-process mutex swap sequence

When four concurrent `gemini` workers hit HTTP 429 at nearly the same instant:

```mermaid
sequenceDiagram
    autonumber
    participant W1 as Worker 1
    participant W2 as Worker 2
    participant W3 as Worker 3
    participant W4 as Worker 4
    participant L as swap.lock
    participant S as last_swap.json (family_seqs)
    participant X as agy-swap

    Note over W1,W4: Every attempt first snapshots family_seqs.gemini = 7
    W1->>L: acquire lock (non-blocking poll)
    W2-->>L: contended, wait
    W3-->>L: contended, wait
    W4-->>L: contended, wait
    W1->>S: read gemini = 7 (equals snapshot)
    W1->>X: agy-swap next --family gemini
    X-->>W1: switched to account B
    W1->>S: atomic write gemini = 8
    W1->>L: release lock
    W2->>L: acquire lock
    W2->>S: read gemini = 8 > snapshot 7
    Note right of W2: reused_recent_swap, skip swap
    W2->>L: release lock
    W3->>S: 8 > 7, reuse
    W4->>S: 8 > 7, reuse
    Note over W1,W4: Result: 1 swap instead of 4. All workers resume with --conversation.
    Note over W1,W4: If account B is also empty, the next 429 snapshots 8, reads 8, and swaps again immediately.
```

Because coordination compares per-family monotonic counters (`cur_fam_seq > snap_fam_seq`) rather than
enforcing a long cooldown window:

- **No thundering herd:** N workers failing on the same exhausted account collapse into **1** swap.
- **No stuck empty accounts:** If the newly rotated account is also out of quota, the next attempt takes a
  fresh snapshot (`8`), sees `cur == snap`, and rotates again right away (bounded only by a short
  wall-clock-safe debounce, default 5 s).
- **No cross-family interference:** Swapping `gemini` never blocks or satisfies a `claude`, `gpt` or `argon`
  worker.

For full implementation details (lock semantics, JSON state schema, error-surface extraction, resume rules
and process-tree cleanup), see [docs/architecture.md](docs/architecture.md).

## Installation

Requirements: **Python 3.10+** plus whichever official CLIs you want to use (`agy`, `claude`, `kiro-cli`,
optional `codex`). Automatic account rotation additionally uses
[`agy-swap`](https://github.com/aklkbqx/agy-swap).

```bash
# Recommended: isolated global install with uv
uv tool install git+https://github.com/eesyfep/AGY-run.git

# or pipx
pipx install git+https://github.com/eesyfep/AGY-run.git

# or plain pip
pip install git+https://github.com/eesyfep/AGY-run.git
```

Installation registers four commands on your `PATH` (and `python -m agy_run` is equivalent to `agy-run`):

| Command | Module | Role |
| --- | --- | --- |
| `agy-run` | `agy_run.cli:main` | Quota-aware auto-swap wrapper around `agy` (archive + pass-through modes) |
| `agy-mcp` | `agy_run.agy_mcp:main` | stdio MCP server exposing Antigravity CLI as `ask_agy` |
| `claude-cli-mcp` | `agy_run.claude_mcp:main` | stdio MCP server exposing Claude Code CLI as `ask_claude` |
| `kiro-cli-mcp` | `agy_run.kiro_mcp:main` | stdio MCP server exposing Kiro CLI as `ask_kiro` |

> [!TIP]
> **Windows native `.exe` & BatBadBut protection:** `uv` and `pip` build **native `.exe` launchers** for all
> four entry points on Windows, so MCP hosts spawn them directly with no `cmd.exe` and no `.cmd` / `.bat`
> wrapper. Likewise, when `discovery.py` resolves an npm-installed CLI such as `claude.cmd`, it prefers the
> native binary and otherwise rewrites the shim directly to `[node, <package>/cli.js]`, avoiding the
> *BatBadBut* class of batch-file argument-parsing bugs altogether.

## Quick start

```bash
# 1. Verify installation
agy-run --version
agy-run --help

# 2. Drop-in replacement for agy with automatic swap & resume
agy-run --model gemini-4-neon-high --output-format json -p "Summarize the architecture of this repo"

# 3. Register the MCP servers in your host (see Anti-recursion host setup below), then ask:
#    "Use ask_claude to review src/ for race conditions."
```

## `agy-run`: the auto-swap runner

`agy-run` consumes its own wrapper options **only from the front of the argument list**. Everything after
`--` (or starting at the first unrecognised flag) is passed through to `agy` verbatim.

### Mode 1 — archive mode (batch & parallel workers)

```bash
agy-run --out runs/task1.json --err runs/task1.err \
        --max-swaps 3 --retry-delay 5 --timeout 1800 \
        --prompt-file prompts/task1.md \
        -- --model gemini-4-neon-high --output-format json --mode plan
```

- Final stdout is written atomically to `--out`; wrapper logs and child stderr are written to `--err`.
- Every attempt is preserved as `<out>.attemptN.json` and `<err>.attemptN.err` for auditability.
- Prints a one-line summary on completion: `agy-run done: attempts=2 swaps=1 rc=0 status=SUCCESS`.

### Mode 2 — transparent pass-through (drop-in `agy` replacement)

```bash
agy-run --model gemini-4-neon-high --output-format json -p "Your task"
```

Stdout, stderr and exit code match `agy` directly while adding transparent swap-and-resume.

### Runner options

| Option | Default | Description |
| --- | --- | --- |
| `--out <file>` | – | Archive mode: write final stdout atomically to `<file>` (+ `.attemptN.json` snapshots). |
| `--err <file>` | – | Archive mode: write wrapper log and child stderr to `<file>` (reset on start, + `.attemptN.err`). |
| `--max-swaps <n>` | `3` | Maximum automatic account swaps for this run (`0` disables swapping). |
| `--retry-delay <s>` | `5` | Pause in seconds after a successful swap before retrying. |
| `--timeout <s>` | `0` (unlimited) | Overall time budget across all attempts and swaps. |
| `--prompt-file <file>` | – | Read a UTF-8 prompt from `<file>` and inject it as `-p` (avoids CLI length limits). |
| `--family <name>` | inferred | Force the `agy-swap` family: `claude`, `gemini`, `gpt` or `argon`. |
| `--continue-prompt <text>` | built-in | Custom prompt used when resuming a conversation that already made progress. |
| `--help` / `--version` | – | Print usage text or package version and exit `0`. |

### Resume rules & exit codes

| State after a quota error | Next attempt |
| --- | --- |
| `conversation_id` returned **and** `num_turns > 0` | `--conversation <id>` + continue prompt (piped stdin not replayed) |
| `conversation_id` returned, no progress yet | `--conversation <id>` + **original** prompt |
| No `conversation_id` | Original arguments and piped stdin replayed |

Exit codes: `0` success · `1` JSON-reported error (when `agy` returned 0) · `2` invalid wrapper arguments ·
`124` overall timeout · `127` `agy` not found · `130` interrupted (Ctrl+C) · otherwise `agy`'s own exit code.

## MCP servers

All three servers implement MCP over stdio (JSON-RPC 2.0: `initialize`, `ping`, `tools/list`, `tools/call`),
strictly validate CLI tokens against argument injection, return `session_id` in the response header for
multi-turn continuity, and truncate oversized output (32,000 chars) to protect the host context window.

| Server (`command`) | Tool | Backing CLI | Safe defaults |
| --- | --- | --- | --- |
| `agy-mcp` | `ask_agy` *(legacy `ask_gemini` always accepted)* | `agy` | `--mode plan` (read-only), shared `swap_guard` (up to 2 auto-swaps per call), strict `timeout_s` budget |
| `claude-cli-mcp` | `ask_claude` | `claude` | `--permission-mode plan`, `disable_mcp=true` (`--strict-mcp-config --mcp-config '{"mcpServers":{}}'`) |
| `kiro-cli-mcp` | `ask_kiro` | `kiro-cli` | Read-only allowlist `fs_read,grep,glob,code,introspect`, optional `mode="spec"` |

Tool arguments:

| Argument | Applies to | Type / Default | Description |
| --- | --- | --- | --- |
| `prompt` | all | string, **required** | Task prompt. Pass workspace/file paths and goals rather than pasting full files. |
| `cd` | all | string (cwd) | Absolute working directory for the delegated CLI. |
| `session_id` | all | string | Previous `session_id` / `conversation_id` to continue the conversation. |
| `read_only` | all | boolean (`true`) | Keep delegates read-only; set `false` only when edits are explicitly authorised. |
| `model` | all | string | Model alias or full ID accepted by the underlying CLI. |
| `effort` | all | enum | `low` · `medium` · `high` · `xhigh` · `max` |
| `timeout_s` | all | integer (`300`) | Overall timeout budget in seconds (`5`–`1800`). |
| `family` | `ask_agy` | enum | Optional `agy-swap` family override: `claude` · `gemini` · `gpt` · `argon`. |
| `disable_mcp` | `ask_claude` | boolean (`true`) | Strip nested MCP servers from the child Claude process. |
| `mode` | `ask_kiro` | enum | `default` or `spec` (Kiro Spec mode). |

## Anti-recursion host setup

Core rule: **each host mounts only the *other* CLIs, never itself.** Ready-to-use configs live in
[`examples/`](examples/).

**Antigravity** — mount `claude-cli`, `kiro-cli` and optional `codex` ([`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json)):

```json
{
  "mcpServers": {
    "claude-cli": { "command": "claude-cli-mcp", "args": [] },
    "kiro-cli":   { "command": "kiro-cli-mcp",   "args": [] },
    "codex":      { "command": "codex",          "args": ["mcp-server"] }
  }
}
```

**Claude Code** — mount `agy`, `kiro-cli` and optional `codex` ([`examples/mcp_config.claude_code.json`](examples/mcp_config.claude_code.json)):

```json
{
  "mcpServers": {
    "agy":      { "command": "agy-mcp",      "args": [] },
    "kiro-cli": { "command": "kiro-cli-mcp", "args": [] },
    "codex":    { "command": "codex",        "args": ["mcp-server"] }
  }
}
```

Or register via the Claude Code CLI:

```bash
claude mcp add --scope user agy      -- agy-mcp
claude mcp add --scope user kiro-cli -- kiro-cli-mcp
```

**Codex** — add to `~/.codex/config.toml`:

```toml
[mcp_servers.agy]
command = "agy-mcp"

[mcp_servers.claude-cli]
command = "claude-cli-mcp"
```

> [!NOTE]
> GUI hosts sometimes inherit a minimal `PATH`. If a host cannot locate `agy-mcp` by bare name, use the
> absolute binary path printed by `uv tool dir --bin` or `python -m site --user-base`, e.g.
> `"<UV_TOOL_BIN>/agy-mcp"`.

Ready-made slash commands, skills and routing templates are included in `examples/`:

- [`examples/claude-commands/`](examples/claude-commands/) — `/agy`, `/kiro`, `/codex`, `/xreview`, `/bg-ask`
- [`examples/antigravity-skills/`](examples/antigravity-skills/) — `claude`, `kiro`, `codex`, `xreview`, `bg-ask`
- [`examples/routing-rules.md`](examples/routing-rules.md) — drop-in multi-agent routing and Single-Writer rules

## Single Writer principle

Multi-agent setups fail most often when two agents edit the same files concurrently. AGY-run enforces four
guardrails by default:

1. **One writer:** the host agent owns disk writes and applies verified edits.
2. **Read-only delegates:** `ask_agy` (`--mode plan`), `ask_claude` (`--permission-mode plan`) and `ask_kiro`
   (`--trust-tools fs_read,grep,glob,code,introspect`) run read-only and return findings, reviews or patches
   as text.
3. **Explicit write opt-in:** pass `read_only: false` only when delegating an isolated write task end-to-end,
   never concurrently on the same files.
4. **No nested MCP loops:** hosts exclude their own bridge and Claude children start with an empty MCP config.

## Environment variables

| Variable | Purpose | Default |
| --- | --- | --- |
| `AGY_EXE` | Override path or command for Antigravity CLI (`agy`) | auto-detect, then `PATH` |
| `AGY_SWAP_EXE` | Override path or command for `agy-swap` | auto-detect, then `PATH` |
| `CLAUDE_EXE` | Override path or command for Claude Code CLI (`claude`) | auto-detect, then `PATH` |
| `KIRO_EXE` | Override path or command for Kiro CLI (`kiro-cli`) | auto-detect, then `PATH` |
| `NODE_EXE` | Override Node.js binary used when rewriting npm `.cmd` shims on Windows | `node` on `PATH` |
| `AGY_SWAP_GUARD_DIR` | Directory holding `swap.lock` and `last_swap.json` | `~/.gemini/agy-swap/.agy_swap_guard` |
| `AGY_DEFAULT_SWAP_FAMILY` | Fallback swap family when `--model` does not match a known family | `gemini` |
| `AGY_MCP_LEGACY_ALIAS` | Set `1` / `true` to also advertise `ask_gemini` in `agy-mcp`'s `tools/list` | unset (`ask_gemini` calls still accepted) |

> [!IMPORTANT]
> Explicit `*_EXE` overrides fail loudly if the target does not exist rather than silently picking another
> binary. Keep `AGY_SWAP_GUARD_DIR` identical (or unset) across every MCP server and `agy-run` worker so they
> share the same lock.

## Working with agy-swap

AGY-run never stores, reads or forwards credentials. Account rotation is delegated to
[aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap):

1. Install `agy-swap` and enroll your accounts according to its README.
2. Check available quotas with `agy-swap limits`.
3. Run tasks through `agy-run` or `ask_agy`. On a quota error, AGY-run acquires the shared lock and invokes:

   ```bash
   agy-swap next --family <claude|gemini|gpt|argon>
   ```

4. If the swap fails (pool exhausted or `agy-swap` not installed), AGY-run stops immediately and surfaces
   the error rather than looping.

Without `agy-swap`, all MCP bridges, archive logging, `--prompt-file` and timeout controls still work
normally; quota errors are simply returned as-is.

## Comparison

| Capability | **AGY-run** | Single `agy-mcp` bridge | `agy-swap` alone | API reverse proxy |
| --- | :---: | :---: | :---: | :---: |
| Official CLI logins only (zero token extraction) | ✅ | ✅ | ✅ | ❌ |
| Cross-CLI MCP interop (Antigravity ⇄ Claude Code ⇄ Kiro ⇄ Codex) | ✅ | partial | ❌ | ❌ |
| Automatic family-scoped swap on 429 / quota | ✅ | ❌ | manual / per call | varies |
| Automatic `--conversation` resume after swap | ✅ | ❌ | ❌ | ❌ |
| N concurrent workers coalesce into 1 swap (`family_seqs`) | ✅ | ❌ | ❌ | ❌ |
| Shared lock across MCP servers **and** CLI workers | ✅ | ❌ | ❌ | ❌ |
| Anti-recursion & Single-Writer defaults | ✅ | ❌ | n/a | n/a |
| Third-party runtime dependencies | **0** | varies | n/a | many |

## Development & tests

```bash
git clone https://github.com/eesyfep/AGY-run.git
cd AGY-run

python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .

python -m unittest discover -s tests -v
```

The test suite requires no internet access and no real accounts. It verifies real multi-process lock races,
monotonic `family_seqs` de-duplication, cross-family isolation, wall-clock rollback safety, precise 429
matching vs. false positives, CLI argument validation, archive & pass-through modes, stdin replay, and the
stdio `initialize` + `tools/list` protocol handshake for all three MCP servers. GitHub Actions CI runs the
matrix across Ubuntu, Windows and macOS on Python 3.10 and 3.12.

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Report security issues privately via
[SECURITY.md](SECURITY.md).

## FAQ

<details>
<summary><b>Is this an API reverse proxy? Does it touch my tokens?</b></summary>

No. AGY-run never reads, stores or proxies credentials. It only invokes the official CLIs as local
subprocesses, relying on their own authentication state. Account switching is delegated to `agy-swap`.
</details>

<details>
<summary><b>Why not just retry on 429, or use a fixed cooldown?</b></summary>

Retrying on an exhausted account fails immediately, while letting N concurrent workers each swap skips N
accounts at once. A fixed cooldown (say 60 s) breaks when two consecutive accounts are both empty.
Monotonic `family_seqs` solves both: concurrent failures on the same account coalesce into one swap, while
consecutive empty accounts rotate immediately.
</details>

<details>
<summary><b>Can a <code>429</code> printed by my own code trigger an unwanted swap?</b></summary>

No. AGY-run inspects only error channels (stderr, the JSON `error` field, or the response body of an already
failed run) and matches 429 only with HTTP/status/rate-limit context — never bare numbers like ports or line
numbers.
</details>

<details>
<summary><b>Does it work on macOS and Linux as well as Windows?</b></summary>

Yes. Windows uses `msvcrt.LK_NBLCK` + `taskkill /T /F`; macOS and Linux use `fcntl.flock` + process-group
`SIGKILL`. Executables are discovered across platform-standard directories and `PATH`, and every binary can
be overridden via environment variables.
</details>

## Acknowledgements

- [aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap) — the account-switching engine AGY-run coordinates.
- [Model Context Protocol](https://modelcontextprotocol.io/) — the open protocol powering the CLI bridges.
- The teams behind Google Antigravity, Anthropic Claude Code, AWS Kiro and OpenAI Codex.

AGY-run is an independent community project and is not affiliated with or endorsed by Google, Anthropic,
Amazon or OpenAI. Please use it in accordance with each provider's terms of service.

## License

[MIT](LICENSE) © 2026 AGY-run Contributors
