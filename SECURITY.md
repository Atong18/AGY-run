# Security Policy

## Supported Versions

Security fixes are applied to the latest release on the `main` branch.

| Version | Supported |
| ------- | --------- |
| `1.x` (`main`) | Yes |

## Security Model & Threat Surface

**AGY-run** orchestrates local CLI binaries (`agy`, `agy-swap`, `claude`, `kiro-cli`) over standard I/O and coordinates local account swaps through a file lock. It does **not** run a network proxy, does **not** transmit credentials to third-party servers, and does **not** persist API keys or session tokens.

Key built-in hardening measures include:

- **Option injection protection**: Tool parameters passed to upstream CLI flags are validated to reject leading dashes (`-`), newlines, and NUL bytes.
- **Native executable wrappers on Windows**: Installing via `uv tool install` or `pip install` generates native `.exe` console entry points rather than `.cmd` / `.bat` shims, avoiding `cmd.exe` argument-injection classes (such as BatBadBut).
- **Read-only & anti-recursion defaults**: MCP servers run in read-only mode by default, follow a single-writer collaboration model, and disable nested MCP loading (`disable_mcp=true`) or restrict tools via explicit allowlists.
- **Bounded output & process-tree cleanup**: Subprocess outputs are truncated before returning to the host context, and timed-out or interrupted child process trees are forcibly terminated.
- **Local state hygiene**: Only non-secret coordination metadata (such as monotonic `family_seqs` counters, timestamps, and lock files) is written to `AGY_SWAP_GUARD_DIR`.

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues or pull requests.**

Instead, use GitHub's Private Vulnerability Reporting for this repository:

- **Report privately**: https://github.com/eesyfep/AGY-run/security/advisories/new

When submitting a report, please include:

1. A clear description of the vulnerability and its potential impact (for example: command/option injection, path traversal, lock-file symlink attack, or unintended write/recursion escalation).
2. Minimal steps to reproduce or a proof-of-concept (with all personal tokens, paths, and credentials redacted).
3. Affected component(s), OS, and Python / AGY-run version.
4. Any suggested remediation, if known.

### Disclosure Timeline

- We aim to acknowledge receipt of private reports within **72 hours**.
- Confirmed vulnerabilities will be fixed privately and disclosed responsibly once a patched release is available.
