# Multi-Agent Routing & Single-Writer Rules

Use these rules in your host agent instructions (e.g. `CLAUDE.md` or Antigravity global rules) to coordinate multiple local CLI agents safely without file conflicts or recursive MCP loops.

## 1. Anti-Recursion Topology

Never mount a host's own MCP bridge inside itself:

| Host IDE / CLI | Mounted MCP Servers | Deliberately Excluded |
| --- | --- | --- |
| **Antigravity (`agy`)** | `claude-cli` (`claude-cli-mcp`), `kiro-cli` (`kiro-cli-mcp`), `codex` (`codex-cli-mcp`) | `agy-mcp` (self-recursion) |
| **Claude Code (`claude`)** | `agy` (`agy-mcp`), `kiro-cli` (`kiro-cli-mcp`), `codex` (`codex-cli-mcp`) | `claude-cli-mcp` (self-recursion) |
| **Codex (`codex`)** | `agy` (`agy-mcp`), `claude-cli` (`claude-cli-mcp`), `kiro-cli` (`kiro-cli-mcp`) | `codex-cli-mcp` (self-recursion) |

Additionally, `claude-cli-mcp` passes `--strict-mcp-config --mcp-config '{"mcpServers":{}}'` by default (`disable_mcp=true`), so a delegated Claude Code child process neither loads redundant MCP tool schemas into its prompt cache nor calls back into the host.

## 2. Single-Writer Principle

1. **Read-only by default**: Every delegated MCP call (`ask_agy`, `ask_claude`, `ask_kiro`, `ask_codex`) runs in read-only mode (`read_only=true`).
2. **Host owns disk writes**: External agents return diagnostics, design reviews, or unified diffs. The primary host agent verifies the recommendations and applies all file edits itself.
3. **Explicit write opt-in**: Only pass `read_only=false` (or `sandbox="workspace-write"`) when the user explicitly authorizes the delegated agent to edit files directly, and never allow two agents to edit the same file concurrently.

## 3. Lean Prompts & Session Reuse

- Pass the workspace absolute path (`cd`), relevant file paths, and a clear question instead of pasting entire source files into the prompt.
- Preserve the returned `session_id` and pass it back on follow-up questions so the delegated CLI resumes its existing conversation instead of re-reading the codebase.

## 4. Background Workers with `agy-run`

When spawning multiple concurrent background `agy` workers (for parallel audits, batch scripts, or swarm workers):

- Invoke `agy-run` instead of calling `agy` directly.
- Every `agy-run` process and `agy-mcp` server shares the same cross-process file lock under `~/.gemini/agy-swap/.agy_swap_guard` (configurable via `AGY_SWAP_GUARD_DIR`).
- If several workers hit HTTP 429 or quota exhaustion at the same time, per-family monotonic counters (`family_seqs`) guarantee that `agy-swap next --family <family>` runs only once per family while the remaining workers reuse the fresh account and resume with `--conversation <id>`.
