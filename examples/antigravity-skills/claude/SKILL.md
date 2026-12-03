---
name: claude
description: Delegate isolated architecture review, deep reasoning, or code audit to the local Claude Code CLI via MCP. Use when the user invokes /claude or explicitly asks to consult Claude Code.
---

# Consult Claude Code MCP

Delegate the task to the local Claude Code CLI through the `claude-cli` MCP server's `ask_claude` tool.

## Guidelines

1. **Lean prompts**: Pass the absolute working directory (`cd`), relevant file paths, and a clear objective rather than pasting entire source files.
2. **Forward model & effort**: If the user specifies a model or reasoning effort, map them to `model` and `effort` (`low` / `medium` / `high` / `xhigh` / `max`).
3. **Read-only & MCP isolation by default**: Keep `read_only=true` and `disable_mcp=true` (saves prompt-cache tokens and prevents recursive MCP loops). Set `read_only=false` only when the user explicitly authorizes direct file edits.
4. **Session reuse**: Pass the returned `session_id` on follow-up questions in the same task, and record the latest `session_id` in your summary.
5. **Inspect schema first**: If the MCP tool is lazy-loaded, read its schema before invoking it.
