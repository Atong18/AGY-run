---
name: xreview
description: Run parallel read-only cross-reviews across Codex and Claude Code (plus optional Kiro) for code, diffs, or architecture proposals. Use when the user invokes /xreview or asks for a multi-model review.
---

# Multi-Model Parallel Cross-Review

Invoke `codex` (`codex`) and `claude-cli` (`ask_claude`) **in parallel** within the same turn (and optionally `kiro-cli` / `ask_kiro` when requested or logged in).

## Procedure

1. **Read-only isolation**: Keep every external model read-only (`sandbox="read-only"` / `read_only=true`) and pass the same working directory, target file paths, and review criteria (correctness, edge cases, concurrency/performance, regression risks).
2. **Parallel dispatch**: Launch all external MCP calls in the same turn to minimize wall-clock latency.
3. **Structured synthesis**: Present a unified summary to the user with:
   - **Consensus findings** (high-confidence issues to prioritize)
   - **Unique findings & disagreements** (attributed per model, with host verification)
   - **Recommended next steps** (applied solely by the host agent under the Single-Writer principle)
