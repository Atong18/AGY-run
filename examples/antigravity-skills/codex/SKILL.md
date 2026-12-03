---
name: codex
description: Delegate isolated code analysis, debugging, or backend review to the local Codex CLI via MCP. Use when the user invokes /codex or explicitly asks to consult Codex.
---

# Consult Codex MCP

Delegate the task to the local Codex CLI through the `codex` MCP server's `codex` tool.

## Guidelines

1. **Lean prompts**: Pass the absolute working directory (`cd`), relevant file paths, and a specific question instead of pasting full source files.
2. **Read-only by default (Single-Writer principle)**: Keep `sandbox="read-only"` and ask for diagnostics or a unified diff so the host agent can review and apply edits; switch to `sandbox="workspace-write"` only when the user explicitly authorizes direct edits.
3. **Session reuse**: Reuse the task's `SESSION_ID` on follow-up turns and note the updated `SESSION_ID` in your reply.
4. **Inspect schema first**: If the MCP tool is lazy-loaded, read its schema before invoking it.
