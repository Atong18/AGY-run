---
description: Delegate read-only code review, Spec breakdown, or second-opinion analysis to Kiro CLI
---

Call the `kiro-cli` MCP server's `ask_kiro` tool to handle: $ARGUMENTS

Guidelines:
- Pass the current working directory (`cd`), relevant file paths, and a concise objective.
- Keep `read_only=true` by default (Single-Writer principle, allowlisting read-only built-in tools only). Pass `mode="spec"` when the user asks for a Spec-driven breakdown; set `read_only=false` only when the user explicitly authorizes direct edits.
- Reuse the returned `session_id` on follow-up turns. If the tool reports that Kiro CLI is not logged in, instruct the user to run `kiro-cli login` in a terminal.
