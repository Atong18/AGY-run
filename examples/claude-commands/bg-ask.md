---
description: Dispatch a background subagent to call an external model MCP asynchronously without blocking the main session
---

Spawn a background subagent (`run_in_background=true`) to asynchronously invoke the user-requested external MCP server (`codex` / `agy` / `kiro-cli`) for: $ARGUMENTS

Guidelines:
- Provide the background subagent with the target MCP server name, working directory (`cd`), relevant file paths, concise task description, and instructions to stay read-only and return both the findings and `session_id` / `SESSION_ID`.
- Immediately confirm to the user that the background task has started so the main session remains free for other work.
