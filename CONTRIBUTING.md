# Contributing to AGY-run

Thank you for your interest in contributing to **AGY-run**! This guide covers our architecture principles, local development setup, testing expectations, and pull request workflow.

## Core Design Principles

Every contribution to AGY-run should preserve four invariants:

1. **Zero third-party runtime dependencies** — All runtime code under `src/agy_run/` must rely solely on the **Python >= 3.10 standard library**.
2. **Cross-platform reliability** — Changes must work cleanly on **Windows, macOS, and Linux**:
   - Never hardcode user directories or tool install paths; resolve executables via `Path.home()`, `shutil.which()`, and environment variable overrides (`AGY_EXE`, `AGY_SWAP_EXE`, `CLAUDE_EXE`, `KIRO_EXE`, `CODEX_EXE`, `NODE_EXE`, `AGY_SWAP_GUARD_DIR`, `AGY_DEFAULT_SWAP_FAMILY`).
   - Use OS-native file locking (`msvcrt.LK_NBLCK` on Windows, `fcntl.flock` on POSIX) and retry-backed atomic file replacement (`os.replace`) for shared lock state.
   - Clean up the entire child process tree on timeouts or `Ctrl+C` (`taskkill /T /F` on Windows, `os.killpg` on POSIX).
3. **Single-writer & anti-recursion safety** — MCP bridges must remain **read-only by default**, validate tool arguments against CLI option injection, and prevent recursive MCP calls (e.g., `disable_mcp=true` by default on `claude-cli-mcp`, read-only tool allowlists on `kiro-cli-mcp`, `--sandbox read-only` on `codex-cli-mcp`).
4. **Privacy & zero secret leakage** — Never commit real tokens, API keys, personal emails, local user paths, or private project names in code, tests, examples, or documentation.

## Repository Layout

```text
AGY-run/
├── src/agy_run/              # Pure-stdlib Python package
│   ├── cli.py                # agy-run CLI wrapper (archive & passthrough modes)
│   ├── swap_guard.py         # Cross-process mutex, monotonic family_seqs & 429 detection
│   ├── mcp_core.py           # Shared stdio JSON-RPC 2.0 loop, arg validation & process helpers
│   ├── discovery.py          # Cross-platform binary & environment discovery
│   ├── agy_mcp.py            # agy-mcp stdio server (ask_agy)
│   ├── claude_mcp.py         # claude-cli-mcp stdio server (ask_claude)
│   ├── kiro_mcp.py           # kiro-cli-mcp stdio server (ask_kiro)
│   └── codex_mcp.py          # codex-cli-mcp stdio server (ask_codex)
├── tests/                    # Offline unittest suite (no network or live accounts required)
├── examples/                 # Sanitized MCP configs, slash commands, skills & routing rules
├── assets/                   # Pure-SVG brand & architecture visuals (zero external fonts)
├── docs/                     # Architecture deep-dive & GitHub repository metadata
└── .github/                  # Cross-platform CI workflow & issue/PR templates
```

## Local Development Setup

```bash
git clone https://github.com/Atong18/AGY-run.git
cd AGY-run

python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (PowerShell):
# .venv\Scripts\Activate.ps1

pip install -e .
```

## Running Tests & Checks

All tests run completely offline using Python's built-in `unittest` module with temporary directories and deterministic mock CLI shims:

```bash
# Run the full test suite
python -m unittest discover -s tests -v

# Verify installed CLI entry points
agy-run --version
agy-run --doctor
agy-run --help
python -m agy_run --help
```

If you edit SVGs under `assets/` or JSON files under `docs/` / `examples/`, verify their syntax before pushing:

```bash
python -c "import xml.etree.ElementTree as ET, pathlib; [ET.parse(p) for p in pathlib.Path('assets').glob('*.svg')]"
python -c "import json, pathlib; [json.loads(p.read_text(encoding='utf-8')) for p in [pathlib.Path('docs/github-metadata.json'), *pathlib.Path('examples').glob('*.json')]]"
```

## Testing Guidelines

- Tests **must not** require internet access, real subscriptions, or installed third-party CLIs.
- Always isolate state in temporary directories (e.g., via `tempfile.TemporaryDirectory` and `AGY_SWAP_GUARD_DIR`) so tests never touch the developer's home directory.
- When fixing a bug in `swap_guard.py`, `cli.py`, or any MCP server, include a focused regression test covering the failure mode (such as lock contention, clock rollback, 429 parsing, argument validation, or stdio framing).

## Pull Request Process

1. Fork the repository and create a descriptive branch from `main` (e.g., `fix/swap-guard-retry`, `feat/kiro-spec-options`).
2. Keep commits focused and follow [Conventional Commits](https://www.conventionalcommits.org/) style (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `refactor:`).
3. Ensure `python -m unittest discover -s tests -v` passes with zero failures.
4. Update `README.md`, `README.en.md`, and `examples/` whenever you add or change CLI flags, MCP tools, or environment variables.
5. Open a pull request against `main` using the PR template and link any related issue.

## Issues & Questions

- Bug reports and feature requests: [GitHub Issues](https://github.com/Atong18/AGY-run/issues)
- Security reports: please follow [SECURITY.md](SECURITY.md) rather than opening a public issue.
