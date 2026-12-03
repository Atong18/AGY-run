---
description: Run parallel read-only cross-reviews across Codex and Antigravity (plus optional Kiro)
---

In a single turn, call the `codex` MCP (`codex`) and `agy` MCP (`ask_agy`) in parallel (and optionally `kiro-cli` MCP's `ask_kiro` if requested or authenticated) to perform a read-only cross-review of: $ARGUMENTS

Guidelines:
- Keep every external agent in read-only mode (`sandbox="read-only"` / `read_only=true`). Send the same working directory, target file paths, and review checklist (correctness, edge cases, concurrency/performance, regression risks).
- Synthesize the responses into three sections:
  1. **Consensus findings** (high confidence, address first)
  2. **Unique findings & disagreements** (attributed by model, with host verification)
  3. **Actionable next steps** (applied solely by the host agent under the Single-Writer principle)
