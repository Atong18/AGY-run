---
description: Delegate isolated debugging, backend review, or read-only analysis to Codex CLI
---

Call the `codex` MCP server's `codex` tool to handle: $ARGUMENTS

Guidelines:
- Pass the current working directory (`cd`), relevant file paths, and a concise question instead of pasting entire source files.
- Keep `sandbox="read-only"` by default (Single-Writer principle). Ask Codex for diagnostics or a unified diff so the host agent can review and apply edits; switch to `sandbox="workspace-write"` only when the user explicitly requests direct edits.
- Reuse the returned `SESSION_ID` on follow-up turns and report the latest `SESSION_ID` in the summary.
