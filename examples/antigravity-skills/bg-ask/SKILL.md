---
name: bg-ask
description: Dispatch a background subagent to call an external model MCP (codex / claude-cli / kiro-cli) asynchronously without blocking the main conversation. Use when the user invokes /bg-ask or wants non-blocking delegation.
---

# Asynchronous Background Model Delegation

When a task is long-running (such as a deep audit or large-repo investigation) and should not block the main window, delegate it through a background subagent.

## Procedure

1. **Resolve target**: Identify the external MCP server requested by the user (`codex` / `claude-cli` / `kiro-cli`) and the specific objective.
2. **Spawn a background subagent**:
   - Define (if not already defined in the session) a read-only delegator subagent with MCP tools enabled (e.g. `mcp-delegator`).
   - Invoke the subagent with the target MCP name, working directory (`cd`), relevant file paths, concise task instructions, and the requirement to stay read-only and report back findings plus `session_id` / `SESSION_ID`.
3. **Release the main window immediately**: Inform the user briefly that the background task is running; the system will notify you automatically when the subagent completes.
