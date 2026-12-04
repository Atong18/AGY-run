"""Tests for agy_run.discovery and env-based path resolution."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from agy_run import discovery, swap_guard


class TestDiscovery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_env_override_py_script_returns_python_argv(self) -> None:
        fake_agy = self.tmp / "fake_agy.py"
        fake_agy.write_text("print('ok')\n", encoding="utf-8")

        with mock.patch.dict(os.environ, {discovery.ENV_AGY_EXE: str(fake_agy)}):
            cmd = discovery.resolve_agy()
        self.assertEqual(cmd, [sys.executable, str(fake_agy)])

    def test_env_override_missing_path_fails_loudly(self) -> None:
        missing = str(self.tmp / "does_not_exist_12345.exe")
        with mock.patch.dict(os.environ, {discovery.ENV_AGY_EXE: missing}):
            self.assertIsNone(discovery.resolve_agy())

    def test_windows_npm_cmd_shim_rewrites_to_node_js(self) -> None:
        npm_dir = self.tmp / "npm"
        js_entry = npm_dir / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
        js_entry.parent.mkdir(parents=True, exist_ok=True)
        js_entry.write_text("console.log('ok');\n", encoding="utf-8")

        shim = npm_dir / "claude.cmd"
        shim.write_text("@echo off\n", encoding="utf-8")

        fake_node = self.tmp / "node.exe"
        fake_node.write_text("", encoding="utf-8")

        with (
            mock.patch.object(discovery, "IS_WINDOWS", True),
            mock.patch.dict(
                os.environ,
                {
                    discovery.ENV_CLAUDE_EXE: str(shim),
                    discovery.ENV_NODE_EXE: str(fake_node),
                },
            ),
        ):
            cmd = discovery.resolve_claude()
        self.assertEqual(cmd, [str(fake_node), str(js_entry)])

    def test_guard_dir_env_override(self) -> None:
        custom_dir = self.tmp / "custom_guard"
        with mock.patch.dict(os.environ, {swap_guard.ENV_GUARD_DIR: str(custom_dir)}):
            self.assertEqual(swap_guard.guard_dir(), custom_dir)
            self.assertEqual(swap_guard.lock_file(), custom_dir / "swap.lock")
            self.assertEqual(swap_guard.state_file(), custom_dir / "last_swap.json")

    def test_resolve_agy_swap_finds_gopath_bin(self) -> None:
        gopath = self.tmp / "gopath"
        exe_name = "agy-swap.exe" if discovery.IS_WINDOWS else "agy-swap"
        fake_bin = gopath / "bin" / exe_name
        fake_bin.parent.mkdir(parents=True, exist_ok=True)
        fake_bin.write_text("", encoding="utf-8")

        fake_home = self.tmp / "empty_home"
        fake_local = self.tmp / "empty_local"
        env = {
            discovery.ENV_AGY_SWAP_EXE: "",
            "GOPATH": str(gopath),
            "LOCALAPPDATA": str(fake_local),
        }
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(Path, "home", return_value=fake_home),
            mock.patch.object(discovery, "_posix_bin_dirs", return_value=[]),
            mock.patch("shutil.which", return_value=None),
        ):
            cmd = discovery.resolve_agy_swap()
        self.assertEqual(cmd, [str(fake_bin)])

    def test_resolve_codex_rewrites_cmd_ps1_and_extensionless_using_sibling_node(self) -> None:
        npm_dir = self.tmp / "npm"
        js_entry = npm_dir / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        js_entry.parent.mkdir(parents=True, exist_ok=True)
        js_entry.write_text("console.log('ok');\n", encoding="utf-8")

        sibling_node = npm_dir / "node.exe"
        sibling_node.write_text("", encoding="utf-8")

        for shim_name in ("codex.cmd", "codex.ps1", "codex"):
            shim = npm_dir / shim_name
            shim.write_text("shim\n", encoding="utf-8")
            with (
                mock.patch.object(discovery, "IS_WINDOWS", True),
                mock.patch("shutil.which", return_value=None),
                mock.patch.dict(
                    os.environ,
                    {
                        discovery.ENV_CODEX_EXE: str(shim),
                        discovery.ENV_NODE_EXE: "",
                    },
                ),
            ):
                cmd = discovery.resolve_codex()
            self.assertEqual(cmd, [str(sibling_node), str(js_entry)], shim_name)

        missing = str(self.tmp / "missing_codex.exe")
        with mock.patch.dict(os.environ, {discovery.ENV_CODEX_EXE: missing}):
            self.assertIsNone(discovery.resolve_codex())


if __name__ == "__main__":
    unittest.main()
