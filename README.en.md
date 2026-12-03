<div align="center">

<img src="assets/banner.svg" alt="AGY-run — Quota-aware multi-CLI MCP bridge and auto-swap runner" width="100%">

<p>
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

<p>
  <a href="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml"><img src="https://github.com/eesyfep/AGY-run/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-3776AB?logo=python&logoColor=white" alt="Python >= 3.10">
  <img src="https://img.shields.io/badge/dependencies-zero-2ea44f" alt="Zero Dependencies">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6f42c1" alt="Cross-Platform">
  <img src="https://img.shields.io/badge/MCP-compatible-ff6f00" alt="MCP Compatible">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT License"></a>
</p>

<p><b>Zero proxies, zero third-party dependencies: let Claude Code orchestrate your Gemini Ultra / Pro, Kiro, and Codex CLIs — with cross-process auto-swap and session resume on HTTP 429.</b></p>

<p>
  <a href="#key-features">Features</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#daily-usage">Usage</a> ·
  <a href="#loop-free-host-setup">MCP Setup</a> ·
  <a href="#architecture--how-it-works">Architecture</a> ·
  <a href="#reference">Reference</a>
</p>

</div>

---

## Key Features

If you subscribe to **Claude Pro / Max**, **Google Gemini Ultra / Pro (Antigravity)**, **Kiro**, and **Codex**, their CLIs normally live in silos — unused Gemini Ultra quota sits idle while long runs die mid-task on `429`. **AGY-run** connects them cleanly using only the Python standard library:

| Feature | What It Solves |
| :--- | :--- |
| **1. Proxy-free multi-CLI MCP bridge** | Exposes `agy` (Gemini 4), `claude`, and `kiro-cli` as minimal stdio MCP servers (`ask_agy`, `ask_claude`, `ask_kiro`). Keeps each official CLI's native subscription login — **no token scraping, no API proxy**. |
| **2. Automatic 429 swap & session resume** | Pairs with [`agy-swap`](https://github.com/aklkbqx/agy-swap) to rotate to the next healthy account in the same model family on genuine quota errors, then resumes the exact `--conversation`. |
| **3. Shared cross-process lock + monotonic dedupe** | Every `agy-mcp` server and background `agy-run` worker shares one OS file mutex and per-family monotonic `family_seqs`. **4 concurrent workers hitting 429 trigger 1 swap, not 4**, while back-to-back empty accounts still swap immediately. |
| **4. Single-writer & loop-free defaults** | Delegated CLIs run read-only by default (only the primary host writes files); hosts register only *other* CLIs, and child `claude` runs with `disable_mcp=true` to prevent recursion and cache bloat. |
| **5. Zero dependencies & native Windows `.exe`** | Pure Python ≥ 3.10 stdlib. Installs native `.exe` shims on Windows and rewrites npm `.cmd` wrappers to direct `node <cli.js>` calls, eliminating `cmd.exe` truncation and *BatBadBut* risks. |

---

## Quick Start

### 1. Install in one command

Requires **Python ≥ 3.10** and the official CLIs you want to bridge (`agy`, `claude`, `kiro-cli`, optional `codex`). Install [`agy-swap`](https://github.com/aklkbqx/agy-swap) if you want automatic account rotation.

```bash
# Recommended: isolated global native binaries via uv
uv tool install git+https://github.com/eesyfep/AGY-run.git

# Or pipx / pip
pipx install git+https://github.com/eesyfep/AGY-run.git
# pip install git+https://github.com/eesyfep/AGY-run.git
```

This registers **4 native commands** on your `PATH` (verify with `agy-run --version`):

| Command | Purpose |
| :--- | :--- |
| `agy-run` | Quota-aware `agy` wrapper (archive + pass-through modes; also `python -m agy_run`) |
| `agy-mcp` | Stdio MCP server exposing Antigravity CLI as `ask_agy` (compatible with `ask_gemini`) |
| `claude-cli-mcp` | Stdio MCP server exposing Claude Code as `ask_claude` |
| `kiro-cli-mcp` | Stdio MCP server exposing Kiro CLI as `ask_kiro` (with `mode="spec"`) |

### 2. Connect to your host (most popular: Claude Code orchestrating Gemini Ultra)

```bash
claude mcp add --scope user agy      -- agy-mcp
claude mcp add --scope user kiro-cli -- kiro-cli-mcp
```

> Using **Antigravity** or **Codex** as the primary host? Copy the snippet under [Loop-Free Host Setup](#loop-free-host-setup).

### 3. Run it right away

#### A. Orchestrate Gemini Ultra inside Claude Code

Restart Claude Code and call it directly in chat (or drop [`examples/claude-commands/`](examples/claude-commands/) into `~/.claude/commands/` for `/agy`, `/kiro`, `/xreview`):

```text
Use ask_agy (model gemini-4-neon-high) in read-only mode to audit concurrency risks across src/ and suggest a patch for me to apply.
```

* Pass the returned `session_id` on follow-ups to reuse context without re-reading the repo.

#### B. Run `agy-run` directly from terminal or background workers

**Pass-through mode** — drop-in replacement for `agy`:

```bash
agy-run --model gemini-4-neon-high --output-format json -p "Summarize this repository's architecture"
```

**Archive mode** — built for long batch jobs and parallel workers (saves `.attemptN.json` / `.attemptN.err` snapshots and supports `--prompt-file` for huge prompts):

```bash
agy-run --out runs/task1.json --err runs/task1.err \
        --max-swaps 3 --retry-delay 5 --timeout 1800 \
        --prompt-file prompts/task1.md \
        -- --model gemini-4-neon-high --output-format json --mode plan
```

#### C. Enable multi-account 429 auto-swap (with `agy-swap`)

AGY-run never touches credentials; rotation is delegated to [`aklkbqx/agy-swap`](https://github.com/aklkbqx/agy-swap):

1. Install `agy-swap`, add your Pro / Ultra accounts, and check quotas with `agy-swap limits`.
2. Run tasks via `agy-run` or `ask_agy`; on genuine quota exhaustion, AGY-run runs `agy-swap next --family <claude|gemini|gpt|argon>` under the shared lock and resumes with `--conversation`.
3. Without `agy-swap`, all MCP bridges, archive snapshots, `--prompt-file`, and total timeouts still work standalone.

---

## Daily Usage

### Loop-Free Host Setup

Rule: **each host registers only *other* CLIs, never itself.** Full templates live in [`examples/`](examples/).

| Primary Host | Mount These | Template |
| :--- | :--- | :--- |
| **Claude Code** | `agy-mcp`, `kiro-cli-mcp`, optional `codex` | [`examples/mcp_config.claude_code.json`](examples/mcp_config.claude_code.json) |
| **Antigravity** | `claude-cli-mcp`, `kiro-cli-mcp`, optional `codex` | [`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json) |
| **Codex** | `agy-mcp`, `claude-cli-mcp` | See TOML below |

<details>
<summary><b>Show full Antigravity / Claude Code / Codex config snippets</b></summary>

**Claude Code** (`~/.claude.json`):

```json
{
  "mcpServers": {
    "agy":      { "command": "agy-mcp",      "args": [] },
    "kiro-cli": { "command": "kiro-cli-mcp", "args": [] },
    "codex":    { "command": "codex",        "args": ["mcp-server"] }
  }
}
```

**Antigravity** (`~/.gemini/config/mcp_config.json`):

```json
{
  "mcpServers": {
    "claude-cli": { "command": "claude-cli-mcp", "args": [] },
    "kiro-cli":   { "command": "kiro-cli-mcp",   "args": [] },
    "codex":      { "command": "codex",          "args": ["mcp-server"] }
  }
}
```

**Codex** (`~/.codex/config.toml`):

```toml
[mcp_servers.agy]
command = "agy-mcp"

[mcp_servers.claude-cli]
command = "claude-cli-mcp"
```

> [!NOTE]
> If a GUI host starts with a minimal `PATH`, point `command` to the absolute path from `uv tool dir --bin` (e.g., `"<UV_TOOL_BIN>/agy-mcp"`).

</details>

Companion templates in `examples/`:
- [`examples/claude-commands/`](examples/claude-commands/): `/agy`, `/kiro`, `/codex`, `/xreview`, `/bg-ask`
- [`examples/antigravity-skills/`](examples/antigravity-skills/): `claude`, `kiro`, `codex`, `xreview`, `bg-ask`
- [`examples/routing-rules.md`](examples/routing-rules.md): drop-in single-writer routing guidelines

### Single-Writer Guardrails

1. **One writer on disk**: the primary host reviews delegated output and applies edits.
2. **Read-only by default**: `ask_agy` (`--mode plan`), `ask_claude` (`--permission-mode plan`), and `ask_kiro` (`fs_read,grep,glob,code,introspect`) default to read-only.
3. **Explicit write opt-in**: pass `read_only: false` only for intentionally delegated isolated edits.
4. **No recursive loops**: hosts never mount themselves, and child `claude` launches with `--strict-mcp-config --mcp-config '{"mcpServers":{}}'`.

---

## Architecture & How It Works

<p align="center">
  <img src="assets/architecture.svg" alt="AGY-run architecture overview" width="94%">
</p>

All `agy-mcp` servers and background `agy-run` workers share `swap.lock` (`msvcrt.LK_NBLCK` on Windows, `fcntl.flock` on Unix) and an atomically updated `last_swap.json` tracking per-family monotonic `family_seqs` in `~/.gemini/agy-swap/.agy_swap_guard/`.

* **No thundering herd**: N concurrent workers failing on one depleted account collapse into **1** swap; the remaining N-1 observe the incremented sequence and immediately resume.
* **No deadlocks on consecutive empty accounts**: if the new account is also depleted, the fresh snapshot matches the current sequence and rotates again immediately (bounded 5 s wall-clock-safe debounce).
* **Zero false positives**: only error surfaces (stderr / JSON `error` / failed response) are inspected with bounded 429 regexes.

See [docs/architecture.md](docs/architecture.md) for deep implementation details.

<details>
<summary><b>Show Mermaid topology & 4-worker concurrent swap sequence diagrams</b></summary>

```mermaid
flowchart LR
    subgraph Hosts["MCP Hosts (Single Writer)"]
        AG["Antigravity"]
        CC["Claude Code"]
        CX["Codex"]
    end

    subgraph Bridges["AGY-run stdio MCP Servers (Read-Only Default)"]
        AM["agy-mcp: ask_agy"]
        CM["claude-cli-mcp: ask_claude"]
        KM["kiro-cli-mcp: ask_kiro"]
    end

    subgraph Workers["Concurrent Workers"]
        W1["agy-run worker 1"]
        W2["agy-run worker 2"]
        WN["agy-run worker N"]
    end

    subgraph CLIs["Official CLIs (Native Logins)"]
        AGY["agy"]
        CL["claude"]
        KR["kiro-cli"]
    end

    AG --> CM
    AG --> KM
    CC --> AM
    CC --> KM
    CX --> AM
    CX --> CM

    AM --> AGY
    CM -->|"disable_mcp=true"| CL
    KM -->|"read-only allowlist"| KR
    W1 --> AGY
    W2 --> AGY
    WN --> AGY

    AM -.->|"429 / quota"| G
    W1 -.->|"429 / quota"| G
    W2 -.->|"429 / quota"| G
    WN -.->|"429 / quota"| G

    G[("swap_guard: swap.lock + family_seqs")] -->|"agy-swap next --family"| SW["agy-swap"]
```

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

    Note over W1,W4: Snapshot before attempt: family_seqs.gemini = 7
    W1->>L: acquire lock (non-blocking poll)
    W2-->>L: waits
    W3-->>L: waits
    W4-->>L: waits
    W1->>S: read gemini = 7 (matches snapshot)
    W1->>X: agy-swap next --family gemini
    X-->>W1: rotated to Account B
    W1->>S: atomic write gemini = 8
    W1->>L: release lock
    W2->>L: acquire lock
    W2->>S: read gemini = 8 > snapshot 7
    Note right of W2: reused_recent_swap, skip rotation
    W2->>L: release lock
    W3->>S: 8 > 7, reuse
    W4->>S: 8 > 7, reuse
    Note over W1,W4: Result: 1 swap instead of 4; all resume via --conversation
```

</details>

---

## Comparison

| Capability | **AGY-run** | Single `agy-mcp` bridge | `agy-swap` alone | API Proxy |
| :--- | :---: | :---: | :---: | :---: |
| Uses native official CLI login (zero token scraping) | ✅ | ✅ | ✅ | ❌ |
| Multi-CLI MCP bridge (Antigravity ⇄ Claude ⇄ Kiro ⇄ Codex) | ✅ | Partial | ❌ | ❌ |
| Per-family auto-swap + `--conversation` resume on 429 | ✅ | ❌ | Single swap only | Varies |
| Shared cross-process mutex across MCP & parallel CLI workers | ✅ | ❌ | ❌ | ❌ |
| Loop-free & single-writer defaults | ✅ | ❌ | N/A | N/A |
| Third-party runtime dependencies | **0** | Varies | N/A | Heavy |

---

## Reference

<details>
<summary><b>1. <code>agy-run</code> flags, resume rules & exit codes</b></summary>

`agy-run` parses wrapper flags only at the start of `argv`; everything after `--` or the first unknown token is passed verbatim to `agy`.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--out <file>` | – | Archive mode: atomically write final stdout (keeps `.attemptN.json`) |
| `--err <file>` | – | Archive mode: write wrapper logs & stderr (truncated on start, keeps `.attemptN.err`) |
| `--max-swaps <n>` | `3` | Max auto-swaps per invocation (`0` disables rotation) |
| `--retry-delay <s>` | `5` | Delay in seconds after swap before retrying |
| `--timeout <s>` | `0` (unlimited) | Total timeout budget across all attempts and swaps |
| `--prompt-file <file>` | – | Inject UTF-8 file contents into `-p` to bypass command-line limits |
| `--family <name>` | inferred | Force swap family: `claude`, `gemini`, `gpt`, or `argon` |
| `--continue-prompt <text>` | built-in | Custom prompt used when resuming a session with progress |
| `--help` / `--version` | – | Print usage or version and exit `0` |

**Resume rules**: `conversation_id` + `num_turns > 0` → `--conversation <id>` with continue prompt; zero progress or no ID → replay original prompt & stdin.

**Exit codes**: `0` success · `1` JSON error with rc 0 · `2` invalid flags · `124` timeout · `127` `agy` not found · `130` Ctrl+C (kills full process tree).

</details>

<details>
<summary><b>2. MCP tool parameters (<code>ask_agy</code> / <code>ask_claude</code> / <code>ask_kiro</code>)</b></summary>

| Parameter | Tools | Type / Default | Description |
| :--- | :--- | :--- | :--- |
| `prompt` | all | string (**required**) | Task instructions (prefer file paths over pasting entire files) |
| `cd` | all | string (cwd) | Absolute working directory for the delegated CLI |
| `session_id` | all | string | Previous `session_id` / `conversation_id` for multi-turn continuation |
| `read_only` | all | boolean (`true`) | Read-only by default; set `false` only for explicit file edits |
| `model` | all | string | Model alias or full ID accepted by the target CLI |
| `effort` | all | enum | `low` · `medium` · `high` · `xhigh` · `max` |
| `timeout_s` | all | integer (`300`) | Total timeout budget in seconds (`5`–`1800`) |
| `family` | `ask_agy` | enum | Force swap family: `claude` · `gemini` · `gpt` · `argon` |
| `disable_mcp` | `ask_claude` | boolean (`true`) | Disable child Claude's external MCP servers to save cache & stop loops |
| `mode` | `ask_kiro` | enum | `default` or `spec` |

</details>

<details>
<summary><b>3. Environment variables</b></summary>

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `AGY_EXE` | Explicit `agy` executable path or command | auto-discovered, `PATH` fallback |
| `AGY_SWAP_EXE` | Explicit `agy-swap` executable path or command | auto-discovered, `PATH` fallback |
| `CLAUDE_EXE` | Explicit `claude` executable path or command | auto-discovered, `PATH` fallback |
| `KIRO_EXE` | Explicit `kiro-cli` executable path or command | auto-discovered, `PATH` fallback |
| `NODE_EXE` | Explicit Node.js binary (Windows `.cmd` → `node` rewrite) | `node` on `PATH` |
| `AGY_SWAP_GUARD_DIR` | Shared directory for `swap.lock` and `last_swap.json` | `~/.gemini/agy-swap/.agy_swap_guard` |
| `AGY_DEFAULT_SWAP_FAMILY` | Default family when `--model` does not imply one | `gemini` |
| `AGY_MCP_LEGACY_ALIAS` | Set `1`/`true` to also list `ask_gemini` in `agy-mcp` `tools/list` | unset (`ask_gemini` calls always work) |

</details>

---

## Development & Tests

```bash
git clone https://github.com/eesyfep/AGY-run.git
cd AGY-run
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

All 36 unit tests run offline without real accounts, and GitHub Actions CI verifies Ubuntu, Windows, and macOS on Python 3.10 & 3.12. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## Acknowledgments & License

* Powered by [aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap) and [Model Context Protocol](https://modelcontextprotocol.io/). Independent community project, not affiliated with Google, Anthropic, Amazon, or OpenAI.
* [MIT](LICENSE) © 2026 AGY-run Contributors
