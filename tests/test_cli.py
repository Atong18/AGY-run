"""End-to-end tests for agy-run CLI wrapper (archive mode, pass-through, resume, stdin replay, timeout)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from agy_run import cli


def _run_cli(args: list[str], *, env: dict[str, str], stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged["PYTHONPATH"] = SRC_DIR + (os.pathsep + merged["PYTHONPATH"] if merged.get("PYTHONPATH") else "")
    merged.update(env)
    return subprocess.run(
        [sys.executable, "-m", "agy_run", *args],
        env=merged,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


class TestArgParsing(unittest.TestCase):
    def test_parse_wrapper_argv_variants(self) -> None:
        opts, rest = cli._parse_wrapper_argv(
            ["--out", "a.json", "--max-swaps=2", "--family", "CLAUDE", "--", "--model", "x", "-p", "hi"]
        )
        self.assertEqual(opts["out"], "a.json")
        self.assertEqual(opts["max_swaps"], 2)
        self.assertEqual(opts["family"], "claude")
        self.assertEqual(rest, ["--model", "x", "-p", "hi"])

    def test_parse_wrapper_argv_transparent_passthrough(self) -> None:
        opts, rest = cli._parse_wrapper_argv(["--model", "gemini-4-neon-high", "-p", "hello"])
        self.assertIsNone(opts["out"])
        self.assertEqual(rest, ["--model", "gemini-4-neon-high", "-p", "hello"])

    def test_parse_wrapper_argv_rejects_bad_values(self) -> None:
        bad_cases = [
            ["--max-swaps", "-1", "--", "-p", "x"],
            ["--max-swaps", "abc", "--", "-p", "x"],
            ["--retry-delay", "nan", "--", "-p", "x"],
            ["--retry-delay", "-0.5", "--", "-p", "x"],
            ["--timeout", "inf", "--", "-p", "x"],
            ["--family", "invalid", "--", "-p", "x"],
            ["--continue-prompt", "   ", "--", "-p", "x"],
            ["--out"],
        ]
        for argv in bad_cases:
            with self.subTest(argv=argv):
                with self.assertRaises(ValueError):
                    cli._parse_wrapper_argv(argv)

    def test_build_resume_args_strips_continue_and_respects_replace_prompt(self) -> None:
        orig = ["-c", "--model", "gemini-4-neon-high", "-p", "original prompt"]
        kept = cli._build_resume_args(orig, "cid-1", "continue!", replace_prompt=False)
        self.assertNotIn("-c", kept)
        self.assertEqual(kept, ["--model", "gemini-4-neon-high", "--conversation", "cid-1", "-p", "original prompt"])

        replaced = cli._build_resume_args(orig, "cid-1", "continue!", replace_prompt=True)
        self.assertEqual(replaced, ["--model", "gemini-4-neon-high", "--conversation", "cid-1", "-p", "continue!"])


class TestCliEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.guard_dir = self.tmp / "guard"
        self.swap_log = self.tmp / "swap.log"
        self.agy_log = self.tmp / "agy.log"
        self.fake_swap = self.tmp / "fake_swap.py"
        self.fake_swap.write_text(
            f"""
import os, sys
from pathlib import Path
Path({str(self.swap_log)!r}).open("a", encoding="utf-8").write(" ".join(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_SWAP_FAIL") == "1":
    sys.stderr.write("no accounts left\\n")
    sys.exit(1)
print("swapped to next account")
""",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_fake_agy(self, script_body: str) -> Path:
        p = self.tmp / "fake_agy.py"
        p.write_text(script_body, encoding="utf-8")
        return p

    def _base_env(self, fake_agy: Path) -> dict[str, str]:
        return {
            "AGY_EXE": str(fake_agy),
            "AGY_SWAP_EXE": str(self.fake_swap),
            "AGY_SWAP_GUARD_DIR": str(self.guard_dir),
        }

    def test_help_and_version_and_usage_errors(self) -> None:
        env = {"AGY_SWAP_GUARD_DIR": str(self.guard_dir)}
        r_help = _run_cli(["--help"], env=env)
        self.assertEqual(r_help.returncode, 0)
        self.assertIn("agy-run", r_help.stdout)

        r_ver = _run_cli(["--version"], env=env)
        self.assertEqual(r_ver.returncode, 0)
        self.assertIn("agy-run ", r_ver.stdout)

        fake_agy = self._write_fake_agy("print('ok')\n")
        r_doc = _run_cli(["--doctor"], env=self._base_env(fake_agy))
        self.assertEqual(r_doc.returncode, 0, r_doc.stderr)
        self.assertIn("[OK]", r_doc.stdout)
        self.assertIn(str(fake_agy), r_doc.stdout)
        self.assertIn(str(self.fake_swap), r_doc.stdout)
        self.assertIn(str(self.guard_dir), r_doc.stdout)
        self.assertIn("agy-swap add", r_doc.stdout)
        self.assertIn("agy-swap limits --refresh", r_doc.stdout)

        r_doc_missing = _run_cli(
            ["--doctor"],
            env={
                "AGY_EXE": str(self.tmp / "missing_agy.exe"),
                "AGY_SWAP_EXE": str(self.tmp / "missing_swap.exe"),
                "CODEX_EXE": str(self.tmp / "missing_codex.exe"),
                "AGY_SWAP_GUARD_DIR": str(self.guard_dir),
            },
        )
        self.assertEqual(r_doc_missing.returncode, 0, r_doc_missing.stderr)
        self.assertIn("[MISSING]", r_doc_missing.stdout)
        self.assertIn("[OPTIONAL]", r_doc_missing.stdout)
        self.assertIn("codex", r_doc_missing.stdout)
        self.assertIn("CODEX_EXE", r_doc_missing.stdout)
        self.assertIn("429 auto-swap is disabled", r_doc_missing.stdout)

        r_bad = _run_cli(["--family", "bogus", "--", "-p", "hi"], env=env)
        self.assertEqual(r_bad.returncode, 2)

        r_missing_pf = _run_cli(["--prompt-file", str(self.tmp / "nope.txt"), "--", "-p", "x"], env=env)
        self.assertEqual(r_missing_pf.returncode, 2)

    def test_transparent_passthrough_mode(self) -> None:
        fake_agy = self._write_fake_agy(
            """
import json, sys
print(json.dumps({"status": "SUCCESS", "conversation_id": "c-pass", "response": "echo:" + " ".join(sys.argv[1:])}))
"""
        )
        res = _run_cli(
            ["--model", "gemini-4-neon-high", "--output-format", "json", "-p", "hello world"],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout.strip())
        self.assertEqual(data["conversation_id"], "c-pass")
        self.assertIn("hello world", data["response"])

    def test_archive_mode_instant_429_preserves_original_prompt_and_stdin(self) -> None:
        state_file = self.tmp / "calls.json"
        fake_agy = self._write_fake_agy(
            f"""
import json, sys
from pathlib import Path

sf = Path({str(state_file)!r})
calls = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else []
stdin_data = sys.stdin.read() if not sys.stdin.isatty() else ""
calls.append({{"argv": sys.argv[1:], "stdin": stdin_data}})
sf.write_text(json.dumps(calls), encoding="utf-8")

if len(calls) == 1:
    print(json.dumps({{"status": "ERROR", "conversation_id": "conv-zero", "num_turns": 0, "error": "HTTP/2 429 RESOURCE_EXHAUSTED"}}))
    sys.exit(1)

print(json.dumps({{"status": "SUCCESS", "conversation_id": "conv-zero", "num_turns": 1, "response": "recovered"}}))
"""
        )
        out_json = self.tmp / "out" / "final.json"
        err_log = self.tmp / "out" / "final.err"
        res = _run_cli(
            [
                "--out",
                str(out_json),
                "--err",
                str(err_log),
                "--retry-delay",
                "0",
                "--",
                "--model",
                "gemini-4-neon-high",
                "--output-format",
                "json",
                "-p",
                "original task prompt",
            ],
            env=self._base_env(fake_agy),
            stdin_text="piped context payload",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("swaps=1", res.stdout)
        self.assertEqual(json.loads(out_json.read_text(encoding="utf-8"))["response"], "recovered")
        self.assertTrue(Path(f"{out_json}.attempt1.json").is_file())
        self.assertTrue(Path(f"{out_json}.attempt2.json").is_file())
        self.assertTrue(Path(f"{err_log}.attempt1.err").is_file())
        self.assertTrue(Path(f"{err_log}.attempt2.err").is_file())

        calls = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 2)
        # Instant 429 (num_turns=0) MUST keep original prompt AND replay piped stdin!
        self.assertIn("original task prompt", calls[1]["argv"])
        self.assertIn("--conversation", calls[1]["argv"])
        self.assertIn("conv-zero", calls[1]["argv"])
        self.assertEqual(calls[0]["stdin"], "piped context payload")
        self.assertEqual(calls[1]["stdin"], "piped context payload")
        self.assertEqual(self.swap_log.read_text(encoding="utf-8").strip(), "next --family gemini")

    def test_mid_turn_quota_replaces_prompt_and_persists_active_conv_id(self) -> None:
        state_file = self.tmp / "calls_progress.json"
        fake_agy = self._write_fake_agy(
            f"""
import json, sys
from pathlib import Path

sf = Path({str(state_file)!r})
calls = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else []
calls.append(sys.argv[1:])
sf.write_text(json.dumps(calls), encoding="utf-8")

if len(calls) == 1:
    # Made progress (num_turns=2), then hit quota
    print(json.dumps({{"status": "ERROR", "conversation_id": "conv-sticky", "num_turns": 2, "error": "quota exceeded"}}))
    sys.exit(1)
if len(calls) == 2:
    # Second attempt fails without emitting any conversation_id
    sys.stderr.write("HTTP/2 429 Too Many Requests\\n")
    sys.exit(1)

print(json.dumps({{"status": "SUCCESS", "conversation_id": "conv-sticky", "num_turns": 3, "response": "all done"}}))
"""
        )
        prompt_file = self.tmp / "prompt.txt"
        prompt_file.write_text("Long multi-line prompt\nLine 2", encoding="utf-8")

        out_json = self.tmp / "final2.json"
        res = _run_cli(
            [
                "--out",
                str(out_json),
                "--max-swaps",
                "3",
                "--retry-delay",
                "0",
                "--prompt-file",
                str(prompt_file),
                "--continue-prompt",
                "RESUME_HERE",
                "--",
                "--model",
                "claude-opus-5-5-high",
                "--output-format",
                "json",
            ],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        calls = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 3)
        # Attempt 1 got the prompt from --prompt-file
        self.assertIn("Long multi-line prompt\nLine 2", calls[0])
        # Attempt 2 resumed conv-sticky with RESUME_HERE because num_turns=2 > 0
        self.assertIn("--conversation", calls[1])
        self.assertIn("conv-sticky", calls[1])
        self.assertIn("RESUME_HERE", calls[1])
        # Attempt 3 still preserved conv-sticky AND latched RESUME_HERE even though attempt 2 had no progress!
        self.assertIn("--conversation", calls[2])
        self.assertIn("conv-sticky", calls[2])
        self.assertIn("RESUME_HERE", calls[2])
        self.assertNotIn("Long multi-line prompt\nLine 2", calls[2])
        # Model family inferred as claude
        self.assertEqual(
            self.swap_log.read_text(encoding="utf-8").strip().splitlines(),
            ["next --family claude", "next --family claude"],
        )

    def test_explicit_family_overrides_model_inference(self) -> None:
        state_file = self.tmp / "calls_fam.json"
        fake_agy = self._write_fake_agy(
            f"""
import json, sys
from pathlib import Path
sf = Path({str(state_file)!r})
calls = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else []
calls.append(sys.argv[1:])
sf.write_text(json.dumps(calls), encoding="utf-8")
if len(calls) == 1:
    sys.stderr.write("HTTP/2 429 Too Many Requests\\n")
    sys.exit(1)
print(json.dumps({{"status": "SUCCESS", "conversation_id": "c-fam", "response": "ok"}}))
"""
        )
        res = _run_cli(
            [
                "--family",
                "gemini",
                "--retry-delay",
                "0",
                "--",
                "--model",
                "claude-opus-5-5-high",
                "--output-format",
                "json",
                "-p",
                "override family test",
            ],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.swap_log.read_text(encoding="utf-8").strip(), "next --family gemini")

    def test_timeout_kills_child_and_returns_124(self) -> None:
        fake_agy = self._write_fake_agy("import time; time.sleep(10)\n")
        res = _run_cli(
            ["--timeout", "1.8", "--", "-p", "slow"],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(res.returncode, 124)

    def test_swap_failure_stops_immediately(self) -> None:
        fake_agy = self._write_fake_agy(
            'import sys; sys.stderr.write("status code: 429\\n"); sys.exit(1)\n'
        )
        env = self._base_env(fake_agy)
        env["FAKE_SWAP_FAIL"] = "1"
        res = _run_cli(
            ["--max-swaps", "3", "--retry-delay", "0", "--", "-p", "hello"],
            env=env,
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("swap failed", res.stderr)
        self.assertEqual(len(self.swap_log.read_text(encoding="utf-8").strip().splitlines()), 1)

    def test_open_idle_stdin_pipe_does_not_hang(self) -> None:
        """Running agy-run -p under a non-interactive harness with an open idle stdin pipe must not block."""
        fake_agy = self._write_fake_agy('print("fast ok")\n')
        r_fd, w_fd = os.pipe()
        try:
            env = os.environ.copy()
            env["PYTHONPATH"] = SRC_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            env.update(self._base_env(fake_agy))
            proc = subprocess.run(
                [sys.executable, "-m", "agy_run", "-p", "hi"],
                stdin=r_fd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=5,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "fast ok")
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_large_prompt_file_streams_via_stdin_without_argv_overflow(self) -> None:
        capture = self.tmp / "big_capture.json"
        fake_agy = self._write_fake_agy(
            f"""
import json, sys
from pathlib import Path
stdin_data = sys.stdin.read()
Path({str(capture)!r}).write_text(json.dumps({{"argv": sys.argv[1:], "stdin_len": len(stdin_data)}}), encoding="utf-8")
print(json.dumps({{"status": "SUCCESS", "conversation_id": "c-big", "num_turns": 1, "response": "big ok"}}))
"""
        )
        big_file = self.tmp / "big_prompt.md"
        big_payload = "X" * 40_000
        big_file.write_text(big_payload, encoding="utf-8")

        # Without --output-format json/stream-json, oversized --prompt-file exits cleanly with usage error (2)
        r_plain = _run_cli(
            ["--prompt-file", str(big_file), "--", "--model", "gemini-4-neon-high"],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(r_plain.returncode, 2)
        self.assertIn("--output-format json", r_plain.stderr)

        # With --output-format json, oversized --prompt-file bypasses argv via stdin (no WinError 206 / E2BIG)
        res = _run_cli(
            ["--prompt-file", str(big_file), "--", "--model", "gemini-4-neon-high", "--output-format", "json"],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        got = json.loads(capture.read_text(encoding="utf-8"))
        self.assertNotIn("-p", got["argv"])
        self.assertEqual(got["stdin_len"], 40_000)

    def test_post_swap_cross_account_resume_rejection_falls_back_to_fresh_session(self) -> None:
        state_file = self.tmp / "calls_fallback.json"
        fake_agy = self._write_fake_agy(
            f"""
import json, sys
from pathlib import Path
sf = Path({str(state_file)!r})
calls = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else []
calls.append({{"argv": sys.argv[1:], "stdin": sys.stdin.read() if not sys.stdin.isatty() else ""}})
sf.write_text(json.dumps(calls), encoding="utf-8")

if len(calls) == 1:
    print(json.dumps({{"event": "result", "result": {{"status": "ERROR", "conversation_id": "conv-acct-a", "num_turns": 1, "error": "HTTP/2 429 RESOURCE_EXHAUSTED"}}}}))
    sys.exit(1)
if len(calls) == 2:
    # New account rejects old account's conversation_id
    print(json.dumps({{"event": "result", "result": {{"status": "ERROR", "conversation_id": "conv-acct-a", "num_turns": 0, "error": 'conversation "conv-acct-a" not found'}}}}))
    sys.exit(1)
print(json.dumps({{"event": "result", "result": {{"status": "SUCCESS", "conversation_id": "conv-acct-b", "num_turns": 1, "response": "fresh ok"}}}}))
"""
        )
        res = _run_cli(
            [
                "--retry-delay",
                "0",
                "--",
                "--model",
                "gemini-4-neon-high",
                "--output-format",
                "stream-json",
                "-p",
                "original task",
            ],
            env=self._base_env(fake_agy),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("fresh ok", res.stdout)
        calls = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 3)
        self.assertIn("--conversation", calls[1]["argv"])
        self.assertIn("conv-acct-a", calls[1]["argv"])
        # Attempt 3 fell back to fresh session (no --conversation) with original prompt restored
        self.assertNotIn("--conversation", calls[2]["argv"])
        self.assertIn("original task", calls[2]["argv"])


if __name__ == "__main__":
    unittest.main()
