<div align="center">

<img src="assets/banner.svg" alt="AGY-run — Multi-CLI MCP bridge and 429 auto-swap runner" width="100%">

<p>
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

<p>
  <a href="https://github.com/Atong18/AGY-run/actions/workflows/ci.yml"><img src="https://github.com/Atong18/AGY-run/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-3776AB?logo=python&logoColor=white" alt="Python >= 3.10">
  <img src="https://img.shields.io/badge/dependencies-zero-2ea44f" alt="Zero Dependencies">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6f42c1" alt="Cross-Platform">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT License"></a>
</p>

<p><b>Zero proxies, zero dependencies: bridge your local Claude Code, Antigravity (Gemini), Kiro, and Codex CLIs over MCP — with cross-process 429 auto-swap and session resume.</b></p>

<p>
  <a href="#install--check">Install</a> ·
  <a href="#connect-to-your-host-cli">MCP Setup</a> ·
  <a href="#configure-agy-swap-auto-rotation">agy-swap Setup</a> ·
  <a href="#run-from-the-terminal">CLI Usage</a> ·
  <a href="#reference">Reference</a>
</p>

</div>

---

## What It Does

* **Proxy-free multi-CLI MCP bridge**: Exposes locally signed-in `agy`, `claude`, `kiro-cli`, and `codex` as minimal stdio MCP tools (`ask_agy`, `ask_claude`, `ask_kiro`, `ask_codex`) — **no token scraping, no API proxy**, and unrestricted model/reasoning pass-through (including latest models like `gpt-6.2-sol` / `gpt-6.2-astra` and `ultra` effort).
* **Automatic 429 swap & resume**: Pairs with [`agy-swap`](https://github.com/aklkbqx/agy-swap) to switch to the next healthy account in the same model family on genuine quota errors, resuming with `--conversation` (with one-shot fresh-session fallback if the new account rejects a cross-account conversation ID).
* **One swap across concurrent workers**: `agy-mcp` and parallel `agy-run` workers share one cross-process file lock and monotonic per-family counters, collapsing concurrent 429 bursts into a single swap.
* **Read-only, loop-free & zero dependencies**: Pure Python ≥ 3.10 stdlib with native `.exe` shims on Windows; delegated calls run read-only by default and child `claude` disables nested MCP servers.

---

## Install & Check

Requires **Python ≥ 3.10** and the official CLIs you want to bridge (`agy`, `claude`, `kiro-cli`, `codex`, signed in locally).

```bash
# Recommended: isolated global native binaries via uv
uv tool install git+https://github.com/Atong18/AGY-run.git

# Or pipx / pip
pipx install git+https://github.com/Atong18/AGY-run.git
# pip install git+https://github.com/Atong18/AGY-run.git
```

Verify discovered CLIs right after installation:

```bash
agy-run --doctor
```

This installs **5 native commands**:
* `agy-run` — quota-aware `agy` wrapper (pass-through + archive modes; also `python -m agy_run`)
* `agy-mcp` — stdio MCP server for Antigravity CLI (`ask_agy`, legacy alias `ask_gemini`)
* `claude-cli-mcp` — stdio MCP server for Claude Code (`ask_claude`)
* `kiro-cli-mcp` — stdio MCP server for Kiro CLI (`ask_kiro`, with `mode="spec"`)
* `codex-cli-mcp` — stdio MCP server for Codex CLI (`ask_codex`, legacy alias `codex`; stdin prompts, unrestricted models & reasoning effort up to `ultra`)

---

## Connect to Your Host CLI

Rule: **each host mounts only *other* CLIs, never itself** (prevents recursive loops).

### Most popular: orchestrate Gemini (`agy`), Kiro, and Codex inside Claude Code

```bash
claude mcp add --scope user agy      -- agy-mcp
claude mcp add --scope user kiro-cli -- kiro-cli-mcp
claude mcp add --scope user codex    -- codex-cli-mcp
```

Restart Claude Code and call it directly in chat:

```text
Use ask_agy (model gemini-4-neon-high) in read-only mode to audit concurrency risks in src/ and suggest a patch for me to apply.
```

> Pass the returned `session_id` on follow-ups to continue the same session.

<details>
<summary><b>Show Antigravity / Codex / JSON snippets & companion templates</b></summary>

**Claude Code** (`~/.claude.json`, see [`examples/mcp_config.claude_code.json`](examples/mcp_config.claude_code.json)):

```json
{
  "mcpServers": {
    "agy":      { "command": "agy-mcp",       "args": [] },
    "kiro-cli": { "command": "kiro-cli-mcp",  "args": [] },
    "codex":    { "command": "codex-cli-mcp", "args": [] }
  }
}
```

**Antigravity** (`~/.gemini/config/mcp_config.json`, see [`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json)):

```json
{
  "mcpServers": {
    "claude-cli": { "command": "claude-cli-mcp", "args": [] },
    "kiro-cli":   { "command": "kiro-cli-mcp",   "args": [] },
    "codex":      { "command": "codex-cli-mcp",  "args": [] }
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

> If a desktop GUI host launches with a minimal `PATH`, set `command` to the absolute binary path under `uv tool dir --bin`.
>
> Companion slash commands, skills, and single-writer rules live in [`examples/claude-commands/`](examples/claude-commands/), [`examples/antigravity-skills/`](examples/antigravity-skills/), and [`examples/routing-rules.md`](examples/routing-rules.md).

</details>

---

## Configure agy-swap Auto-Rotation

**Zero config inside AGY-run and no background daemon required.** Install [`aklkbqx/agy-swap`](https://github.com/aklkbqx/agy-swap) and sign in to your Google accounts — AGY-run discovers it automatically.

### 1. Install `agy-swap` (and `agy` if not installed yet)

```powershell
# Windows (PowerShell, verifies SHA-256)
irm https://agy-swap.aklkbqx.com/install.ps1 | iex
```

```bash
# macOS / Linux (Homebrew)
brew install aklkbqx/agy-swap/agy-swap

# Or universal shell installer (verifies SHA-256, installs to ~/.local/bin)
# curl -fsSL --proto '=https' --tlsv1.2 https://agy-swap.aklkbqx.com/install.sh | bash
```

> If another open terminal or IDE cannot find `agy-swap` right after install, reopen it (or add `~/.local/bin` to `PATH` if prompted by `install.sh`).
> If you haven't installed the official Antigravity CLI (`agy`) yet, run `agy-swap install-agy` to download and verify it (running `agy-swap add` without `agy` also offers `[Y/n]` auto-install).

### 2. Sign in & add accounts to `agy-swap`

Run the command below for each Google account (**no password is ever entered in the terminal** — sign-in uses the official `agy` browser OAuth flow; add at least **2 accounts** for auto-rotation):

```bash
agy-swap add
```

Follow whichever case applies:

1. **Import an already signed-in account**: If you are already logged in to `agy` or the Antigravity IDE, the first `agy-swap add` detects the unsaved session (`Active session detected ... Save this account? [y/N]`) — **explicitly enter `y`** (the default is `N`) to save it immediately without re-signing in, or enter `n` / press Enter to sign in a different account.
2. **Sign in a new account (first login, or adding your 2nd, 3rd, … account)**: Run `agy-swap add` (or press `a` inside the `agy-swap` TUI):
   * When prompted `Press Enter when ready to start login ...`, press **Enter** (`q` or `Ctrl+C` cancels safely and restores your previous active session).
   * `agy-swap` launches interactive `agy` login and opens your browser to Google OAuth. Follow the terminal and browser prompts to authorize (**pick "Use another account" for your 2nd+ account, otherwise it will just update the same account**).
   * Once authorized, `agy-swap` automatically captures the credential and exits the login flow (120 s timeout). Seeing `✓ Successfully saved account` means it is stored in your local vault (`~/.gemini/agy-swap/vault.json`, DPAPI-encrypted on Windows and `0600` on macOS/Linux).

> On headless/SSH machines without a browser, you can pipe an existing Antigravity OAuth JSON credential on stdin to `agy-swap add --token -`, or transfer accounts with `agy-swap backup export --include-secrets` / `backup import`.

### 3. Verify your accounts, quotas & AGY-run auto-discovery

```bash
agy-swap list              # list saved accounts, slot numbers, and active account (●)
agy-swap limits --refresh  # refresh live 5-hour & weekly Gemini / Claude & GPT quota from Google
agy-swap doctor            # check local vault, OAuth session, and agy CLI readiness
agy-run --doctor           # look for agy: [OK] and agy-swap: [OK] (zero extra config needed)
```

* **`VERIFY` badge**: If Google requires verification for an account (skipped during rotation; `agy-swap add` keeps your previous healthy account active and prompts `Open it in your browser now? [Y/n]`), you can also open the verification page anytime with `agy-swap verify <email-or-slot>`, then re-check with `agy-swap limits --refresh`.
* **Check active account / manual switching**: Run `agy-swap status` to see the active account, `agy-swap switch <slot-or-email>` (e.g. `agy-swap switch 1`) to switch manually, or `agy-swap` to open the TUI and press `Enter`.
* **Automatic rotation**: On genuine 429 / quota exhaustion, `agy-run` and `ask_agy` automatically take the shared lock, run `agy-swap next --family <claude|gemini|gpt|argon>`, and resume.
* **Custom path / optional**: If installed in a custom directory, set `AGY_SWAP_EXE=/path/to/agy-swap`. Without `agy-swap`, all MCP bridges, archive snapshots, `--prompt-file`, and timeouts still work standalone.

---

## Run from the Terminal

**Pass-through mode** (drop-in replacement for `agy`):

```bash
agy-run --model gemini-4-neon-high --output-format json -p "Summarize this repository's architecture"
```

**Archive mode** (ideal for parallel background workers; saves `.attemptN.json` / `.attemptN.err` snapshots and supports `--prompt-file`):

```bash
agy-run --out runs/task1.json --err runs/task1.err \
        --max-swaps 3 --timeout 1800 \
        --prompt-file prompts/task1.md \
        -- --model gemini-4-neon-high --output-format json --mode plan
```

---

## How It Works

<p align="center">
  <img src="assets/architecture.svg" alt="AGY-run architecture overview" width="92%">
</p>

* **Cross-process lock + causal dedupe**: Shares `swap.lock` and atomically written `last_swap.json` (per-family monotonic `family_seqs`) under `~/.gemini/agy-swap/.agy_swap_guard/`. N workers failing on one depleted account trigger 1 swap, while consecutive empty accounts rotate again immediately.
* **Strict 429 detection**: Scans only stderr, JSON `error`, and failed responses — never normal output bodies.
* **Single-writer defaults**: `ask_agy` (`--mode plan`), `ask_claude` (`--permission-mode plan` + `disable_mcp=true`), `ask_kiro` (read-only allowlist), and `ask_codex` (`--sandbox read-only`) default to read-only unless `read_only: false` is passed explicitly.

See [docs/architecture.md](docs/architecture.md) for lock semantics, state schema, and resume rules.

---

## Reference

<details>
<summary><b>1. <code>agy-run</code> flags & exit codes</b></summary>

Wrapper flags are parsed only at the start of `argv`; everything after `--` or the first unknown token is passed verbatim to `agy`.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--out <file>` | – | Archive mode: atomically write final stdout (keeps `.attemptN.json`) |
| `--err <file>` | – | Archive mode: write wrapper logs & stderr (keeps `.attemptN.err`) |
| `--max-swaps <n>` | `3` | Max auto-swaps per run (`0` disables rotation) |
| `--retry-delay <s>` | `5` | Seconds to pause after swap before retrying |
| `--timeout <s>` | `0` (unlimited) | Overall timeout budget across all attempts and swaps |
| `--prompt-file <file>` | – | Read UTF-8 prompt from file (auto-streams via stdin when large under `--output-format json`/`stream-json` to avoid OS argv limits) |
| `--family <name>` | inferred | Force swap family: `claude` / `gemini` / `gpt` / `argon` |
| `--continue-prompt <text>` | built-in | Custom prompt used when resuming a session with progress |
| `--doctor` / `--version` / `--help` | – | Environment check / version / usage |

**Exit codes**: `0` ok · `1` JSON error · `2` usage error · `124` timeout · `127` `agy` not found · `130` Ctrl+C (kills child tree).

</details>

<details>
<summary><b>2. MCP tool parameters (<code>ask_agy</code> / <code>ask_claude</code> / <code>ask_kiro</code> / <code>ask_codex</code>)</b></summary>

| Parameter | Tools | Default | Description |
| :--- | :--- | :--- | :--- |
| `prompt` | all | required | Task instructions (delivered via stdin; prefer file paths over pasting entire files) |
| `cd` | all | cwd | Absolute working directory for the delegated CLI |
| `session_id` | all | – | Previous `session_id` to continue the conversation |
| `read_only` | all | `true` | Read-only by default; pass `false` only for explicit file edits |
| `model` | all | – | Model alias or ID accepted by the target CLI (e.g. `gpt-6.2-sol`, `gpt-6.2-astra`, `agy models`) |
| `effort` | all | – | `low` / `medium` / `high` / `xhigh` / `max` (`ask_codex` also passes `ultra` and any future tier unrestricted) |
| `timeout_s` | all | `300` | Total timeout budget in seconds (`5`–`1800`) |
| `family` | `ask_agy` | inferred | Optional family override: `claude` / `gemini` / `gpt` / `argon` |
| `disable_mcp` | `ask_claude` | `true` | Disable child Claude's external MCP servers |
| `mode` | `ask_kiro` | – | `default` or `spec` |
| `sandbox` / `profile` / `image` | `ask_codex` | `read-only` | Explicit sandbox override, config profile, or attached image paths |

</details>

<details>
<summary><b>3. Environment variables</b></summary>

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `AGY_EXE` / `AGY_SWAP_EXE` / `CLAUDE_EXE` / `KIRO_EXE` / `CODEX_EXE` | Explicit CLI path override (fails loudly if invalid) | auto-discovered + `PATH` |
| `NODE_EXE` | Node.js binary for Windows npm `.cmd` → `node <cli.js>` rewrite | `node` on `PATH` |
| `AGY_SWAP_GUARD_DIR` | Shared directory for `swap.lock` and `last_swap.json` | `~/.gemini/agy-swap/.agy_swap_guard` |
| `AGY_DEFAULT_SWAP_FAMILY` | Fallback swap family when `--model` does not imply one | `gemini` |
| `AGY_MCP_LEGACY_ALIAS` / `CODEX_MCP_LEGACY_ALIAS` | Set `1` to also list `ask_gemini` / `codex` in `tools/list` | unset (direct calls always work) |

</details>

<details>
<summary><b>4. Development & offline tests</b></summary>

```bash
git clone https://github.com/Atong18/AGY-run.git
cd AGY-run
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

All unit tests run offline without accounts or network access, verified on Ubuntu, Windows, and macOS (Python 3.10 & 3.12) in GitHub Actions. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

</details>

---

## Acknowledgments & License

* Built to work alongside [aklkbqx/agy-swap](https://github.com/aklkbqx/agy-swap) and [Model Context Protocol](https://modelcontextprotocol.io/). Independent open-source project, not affiliated with Google, Anthropic, Amazon, or OpenAI.
* [MIT](LICENSE) © 2026 AGY-run Contributors
