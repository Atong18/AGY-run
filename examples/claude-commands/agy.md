---
description: Delegate read-only code analysis, frontend review, or architecture second opinions to Antigravity CLI (agy)
---

Call the `agy` MCP server's `ask_agy` tool (backed by the local `agy` CLI with shared cross-process account-swap protection) to handle: $ARGUMENTS

Guidelines:
- Pass the current working directory (`cd`), relevant file paths, and a concise objective instead of pasting entire source files.
- If the user specifies a model, effort level, or swap family, forward `model`, `effort` (`low` / `medium` / `high` / `xhigh` / `max`), and `family` (`claude` / `gemini` / `gpt` / `argon`). Run `agy models` to inspect available model IDs.
- Keep `read_only=true` by default (Single-Writer principle, maps to `--mode plan`). Set `read_only=false` only when the user explicitly authorizes direct file edits.
- Reuse the returned `session_id` on follow-up turns in the same task.
