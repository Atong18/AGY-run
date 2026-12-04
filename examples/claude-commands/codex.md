---
description: Delegate isolated debugging, backend review, or read-only analysis to Codex CLI (via codex-cli-mcp)
---

Call the `codex` MCP server's `ask_codex` tool (`codex-cli-mcp`) to handle: $ARGUMENTS

Guidelines:
- Pass the current working directory (`cd`), relevant file paths, and a concise question instead of pasting entire source files.
- Pass through any requested `model` (e.g. `gpt-6.2-sol`, `gpt-6.2-astra`) and `effort` (up to `ultra`) verbatim without downgrading.
- Keep `read_only=true` (`--sandbox read-only`) by default (Single-Writer principle); switch to `read_only=false` only when the user explicitly requests direct edits.
- Reuse the returned `session_id` on follow-up turns and report the latest `session_id` in the summary.
