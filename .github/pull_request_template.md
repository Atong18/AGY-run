## Summary

<!-- Briefly describe what this PR changes and why. -->

## Related Issues

<!-- Link related issues, e.g. Closes #12 -->

## Type of Change

- [ ] Bug fix (`bug`)
- [ ] New feature (`enhancement`)
- [ ] Cross-process lock / failover change (`swap-guard`)
- [ ] MCP stdio bridge change (`mcp-bridge`)
- [ ] CLI wrapper / discovery change (`cli-wrapper`)
- [ ] Documentation or examples (`documentation`)
- [ ] CI / packaging / tooling (`ci`)

## Verification

<!-- Describe how you tested this change (OS, Python version, commands run). -->

- [ ] `python -m unittest discover -s tests -v` passes locally
- [ ] Verified entry points (`agy-run --help`, MCP `initialize` + `tools/list` handshakes) where applicable

## Checklist

- [ ] Keeps **zero third-party runtime dependencies** (Python >= 3.10 standard library only)
- [ ] Safe across **Windows, macOS, and Linux** (no hardcoded local paths; safe atomic writes and process-tree cleanup)
- [ ] Preserves **read-only / single-writer** and **anti-recursion** MCP defaults
- [ ] Contains **no secrets, tokens, personal paths, or private identifiers**
- [ ] Updated `README.md` / `README.zh-CN.md` / `examples/` if CLI flags, MCP tools, or environment variables changed
