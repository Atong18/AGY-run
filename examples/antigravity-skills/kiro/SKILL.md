---
name: kiro
description: Delegate read-only code analysis, Spec breakdown, or second-opinion review to the local Kiro CLI via MCP. Use when the user invokes /kiro or explicitly asks to consult Kiro.
---

# Consult Kiro CLI MCP

Delegate the task to the local Kiro CLI through the `kiro-cli` MCP server's `ask_kiro` tool.

## Guidelines

1. **Lean prompts**: Pass the absolute working directory (`cd`), relevant file paths, and a concise objective.
2. **Read-only by default (Single-Writer principle)**: Keep `read_only=true` (restricts Kiro to read-only tools). Pass `mode="spec"` when the user requests Spec-driven decomposition; set `read_only=false` only when direct file edits are explicitly authorized.
3. **Session reuse**: Pass the returned `session_id` on follow-up turns. If the tool reports that Kiro CLI is not logged in, instruct the user to run `kiro-cli login` in a terminal.
4. **Inspect schema first**: If the MCP tool is lazy-loaded, read its schema before invoking it.
