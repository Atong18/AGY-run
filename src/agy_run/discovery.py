"""Cross-platform executable discovery for agy / agy-swap / claude / kiro-cli / codex.

Resolution order for every tool:

1. Explicit environment override (``AGY_EXE``, ``AGY_SWAP_EXE``, ``CLAUDE_EXE``,
   ``KIRO_EXE``, ``CODEX_EXE``). The value may be an absolute path or a bare command name that
   is looked up on ``PATH``. If it is set but cannot be resolved, discovery
   fails loudly instead of silently picking another binary.
2. Well-known per-user / system install locations on Windows, macOS and Linux.
3. ``shutil.which`` on ``PATH``.

Every resolver returns an *argv prefix* (``list[str]``) rather than a single
path, so that:

* ``*.py`` overrides are executed with the current interpreter (handy for
  shims and tests on every OS);
* npm ``*.cmd`` shims on Windows are rewritten to ``node <cli.js>`` whenever
  the real script can be located, avoiding ``cmd.exe`` argument re-parsing
  (the "BatBadBut" class of issues). ``NODE_EXE`` overrides the node binary.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

ENV_AGY_EXE = "AGY_EXE"
ENV_AGY_SWAP_EXE = "AGY_SWAP_EXE"
ENV_CLAUDE_EXE = "CLAUDE_EXE"
ENV_KIRO_EXE = "KIRO_EXE"
ENV_CODEX_EXE = "CODEX_EXE"
ENV_NODE_EXE = "NODE_EXE"


def _env_dir(name: str, fallback: Path) -> Path:
    val = os.environ.get(name, "").strip()
    return Path(val) if val else fallback


def _local_appdata() -> Path:
    return _env_dir("LOCALAPPDATA", Path.home() / "AppData" / "Local")


def _roaming_appdata() -> Path:
    return _env_dir("APPDATA", Path.home() / "AppData" / "Roaming")


def _program_files() -> Path:
    return _env_dir("ProgramFiles", Path("C:/Program Files"))


def _posix_bin_dirs() -> list[Path]:
    home = Path.home()
    dirs = [
        home / ".local" / "bin",
        home / "bin",
        home / ".npm-global" / "bin",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ]
    if IS_MACOS:
        dirs.insert(2, Path("/opt/homebrew/bin"))
    else:
        dirs.insert(2, Path("/home/linuxbrew/.linuxbrew/bin"))
    return dirs


def to_command(path: str) -> list[str]:
    """Convert a resolved file path into an argv prefix suitable for ``subprocess``."""
    low = path.lower()
    if low.endswith(".py"):
        return [sys.executable, path]
    if IS_WINDOWS:
        p = Path(path)
        if low.endswith((".js", ".mjs", ".cjs")):
            node = resolve_node(p.parent)
            if node:
                return [node, path]
        elif low.endswith((".cmd", ".bat", ".ps1")) or (not p.suffix and (p.parent / "node_modules").is_dir()):
            node_cmd = _npm_shim_to_node(p)
            if node_cmd:
                return node_cmd
    return [path]


def resolve_node(hint_dir: Path | None = None) -> str | None:
    """Locate the Node.js binary (``NODE_EXE`` override -> ``hint_dir`` -> ``PATH`` -> well-known Windows dirs)."""
    override = os.environ.get(ENV_NODE_EXE, "").strip().strip('"')
    if override:
        expanded = os.path.expanduser(override)
        if os.path.isfile(expanded):
            return expanded
        return shutil.which(expanded)

    if IS_WINDOWS and hint_dir is not None:
        sibling = hint_dir / "node.exe"
        if sibling.is_file():
            return str(sibling)

    found = shutil.which("node")
    if found:
        return found

    if IS_WINDOWS:
        for cand in (
            _program_files() / "nodejs" / "node.exe",
            _local_appdata() / "Programs" / "nodejs" / "node.exe",
        ):
            if cand.is_file():
                return str(cand)
    return None


# npm shim name -> package-relative JS entry candidates
_NPM_JS_ENTRIES: dict[str, list[tuple[str, ...]]] = {
    "claude": [
        ("@anthropic-ai", "claude-code", "cli.js"),
        ("@anthropic-ai", "claude-code", "cli.mjs"),
    ],
    "codex": [
        ("@openai", "codex", "bin", "codex.js"),
    ],
}


def _npm_shim_to_node(shim: Path) -> list[str] | None:
    """Rewrite an npm ``foo.cmd``/``foo.ps1``/extensionless shim to ``node <package>/cli.js`` when possible."""
    entries = _NPM_JS_ENTRIES.get(shim.stem.lower())
    if not entries:
        return None
    node = resolve_node(shim.parent)
    if not node:
        return None
    modules = shim.parent / "node_modules"
    for parts in entries:
        js = modules.joinpath(*parts)
        if js.is_file():
            return [node, str(js)]
    return None


def find_executable(
    *,
    env_var: str | None,
    names: list[str],
    candidates: list[Path],
) -> list[str] | None:
    """Generic resolver: env override -> known locations -> PATH."""
    if env_var:
        override = os.environ.get(env_var, "").strip().strip('"')
        if override:
            expanded = os.path.expanduser(override)
            if os.path.isfile(expanded):
                return to_command(expanded)
            found = shutil.which(expanded)
            return to_command(found) if found else None

    for cand in candidates:
        try:
            if cand.is_file():
                return to_command(str(cand))
        except OSError:
            continue

    for name in names:
        found = shutil.which(name)
        if found:
            return to_command(found)
    return None


def _bin_candidates(stem: str, windows_extra: list[Path]) -> list[Path]:
    if IS_WINDOWS:
        return windows_extra
    return [d / stem for d in _posix_bin_dirs()]


def resolve_agy() -> list[str] | None:
    """Antigravity CLI (``agy``)."""
    home = Path.home()
    win = [
        _local_appdata() / "agy" / "bin" / "agy.exe",
        _local_appdata() / "Programs" / "agy" / "agy.exe",
        home / ".local" / "bin" / "agy.exe",
    ]
    cands = _bin_candidates("agy", win)
    if not IS_WINDOWS:
        cands = [home / ".agy" / "bin" / "agy"] + cands
    return find_executable(env_var=ENV_AGY_EXE, names=["agy"], candidates=cands)


def _go_bin_dirs() -> list[Path]:
    dirs: list[Path] = []
    gopath = os.environ.get("GOPATH", "").strip()
    if gopath:
        for entry in gopath.split(os.pathsep):
            cleaned = entry.strip()
            if cleaned:
                dirs.append(Path(cleaned).expanduser() / "bin")
    default_go_bin = Path.home() / "go" / "bin"
    if default_go_bin not in dirs:
        dirs.append(default_go_bin)
    return dirs


def resolve_agy_swap() -> list[str] | None:
    """Account switcher (``agy-swap``)."""
    home = Path.home()
    go_bins = _go_bin_dirs()
    win = [
        _local_appdata() / "Programs" / "agy-swap" / "agy-swap.exe",
        _local_appdata() / "agy-swap" / "agy-swap.exe",
        home / ".local" / "bin" / "agy-swap.exe",
        *(d / "agy-swap.exe" for d in go_bins),
        home / ".cargo" / "bin" / "agy-swap.exe",
    ]
    cands = _bin_candidates("agy-swap", win)
    if not IS_WINDOWS:
        cands = cands + [d / "agy-swap" for d in go_bins] + [home / ".cargo" / "bin" / "agy-swap"]
    return find_executable(env_var=ENV_AGY_SWAP_EXE, names=["agy-swap"], candidates=cands)


def resolve_claude() -> list[str] | None:
    """Claude Code CLI (``claude``). Prefers the native binary over npm shims."""
    home = Path.home()
    npm_dir = _roaming_appdata() / "npm"
    win = [
        npm_dir / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe",
        home / ".local" / "bin" / "claude.exe",
        home / ".claude" / "local" / "claude.exe",
        npm_dir / "claude.cmd",
    ]
    cands = _bin_candidates("claude", win)
    if not IS_WINDOWS:
        cands = [home / ".claude" / "local" / "claude"] + cands
    return find_executable(env_var=ENV_CLAUDE_EXE, names=["claude"], candidates=cands)


def resolve_kiro() -> list[str] | None:
    """Kiro CLI (``kiro-cli``)."""
    win = [
        _local_appdata() / "Kiro-Cli" / "kiro-cli.exe",
        _local_appdata() / "Programs" / "Kiro-Cli" / "kiro-cli.exe",
        _program_files() / "Kiro-Cli" / "kiro-cli.exe",
    ]
    cands = _bin_candidates("kiro-cli", win)
    if IS_MACOS:
        cands = cands + [Path("/Applications/Kiro CLI.app/Contents/MacOS/kiro-cli")]
    return find_executable(env_var=ENV_KIRO_EXE, names=["kiro-cli"], candidates=cands)


def resolve_codex() -> list[str] | None:
    """OpenAI Codex CLI (``codex``). Rewrites Windows npm ``codex.cmd`` to ``node codex.js``."""
    home = Path.home()
    npm_dir = _roaming_appdata() / "npm"
    win = [
        home / ".local" / "bin" / "codex.exe",
        npm_dir / "codex.cmd",
    ]
    cands = _bin_candidates("codex", win)
    return find_executable(env_var=ENV_CODEX_EXE, names=["codex"], candidates=cands)
