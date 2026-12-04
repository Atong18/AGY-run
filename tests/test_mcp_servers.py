"""Tests for agy_mcp, claude_mcp, kiro_mcp and codex_mcp: stdio JSON-RPC handshake, validation and tool calls."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from agy_run import agy_mcp, claude_mcp, codex_mcp, kiro_mcp


def _stdio_exchange(
    module: str,
    requests: list[dict],
    *,
    extra_env: dict[str, str] | None = None,
) -> list[dict]:
    env = os.environ.copy()
    env["PYTHONPATH"] = SRC_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if extra_env:
        env.update(extra_env)

    payload = "\n".join(json.dumps(req) for req in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", module],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=20,
    )
    if proc.returncode != 0:
        raise AssertionError(f"{module} exited {proc.returncode}: {proc.stderr}")
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


class TestStdioHandshake(unittest.TestCase):
    def test_all_four_servers_initialize_and_list_tools(self) -> None:
        expected = [
            ("agy_run.agy_mcp", "agy-mcp", ["ask_agy"]),
            ("agy_run.claude_mcp", "claude-cli-mcp", ["ask_claude"]),
            ("agy_run.kiro_mcp", "kiro-cli-mcp", ["ask_kiro"]),
            ("agy_run.codex_mcp", "codex-cli-mcp", ["ask_codex"]),
        ]
        for module, server_name, tool_names in expected:
            with self.subTest(module=module):
                resps = _stdio_exchange(
                    module,
                    [
                        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                        {"jsonrpc": "2.0", "method": "notifications/initialized"},
                        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                        {"jsonrpc": "2.0", "id": 4, "method": "unknown/method"},
                    ],
                )
                self.assertEqual([r["id"] for r in resps], [1, 2, 3, 4])
                self.assertEqual(resps[0]["result"]["serverInfo"]["name"], server_name)
                self.assertEqual(resps[0]["result"]["protocolVersion"], "2024-11-05")
                self.assertEqual(resps[1]["result"], {})
                listed = [t["name"] for t in resps[2]["result"]["tools"]]
                self.assertEqual(listed, tool_names)
                self.assertEqual(resps[3]["error"]["code"], -32601)

    def test_agy_mcp_legacy_alias_env_flag(self) -> None:
        resps = _stdio_exchange(
            "agy_run.agy_mcp",
            [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}],
            extra_env={agy_mcp.ENV_LEGACY_ALIAS: "1"},
        )
        listed = [t["name"] for t in resps[0]["result"]["tools"]]
        self.assertEqual(listed, ["ask_agy", "ask_gemini"])

    def test_codex_mcp_legacy_alias_env_flag(self) -> None:
        resps = _stdio_exchange(
            "agy_run.codex_mcp",
            [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}],
            extra_env={codex_mcp.ENV_LEGACY_ALIAS: "1"},
        )
        listed = [t["name"] for t in resps[0]["result"]["tools"]]
        self.assertEqual(listed, ["ask_codex", "codex"])


class TestParameterValidation(unittest.TestCase):
    def test_agy_mcp_strict_validation(self) -> None:
        cases = [
            ("wrong_tool", {"prompt": "hi"}),
            ("ask_agy", {"prompt": "   "}),
            ("ask_agy", {"prompt": "hi", "read_only": "false"}),
            ("ask_agy", {"prompt": "hi", "timeout_s": True}),
            ("ask_agy", {"prompt": "hi", "timeout_s": 2}),
            ("ask_agy", {"prompt": "hi", "timeout_s": 9999}),
            ("ask_agy", {"prompt": "hi", "model": "--bad-flag"}),
            ("ask_agy", {"prompt": "hi", "session_id": "abc\ndef"}),
            ("ask_agy", {"prompt": "hi", "effort": "extreme"}),
            ("ask_agy", {"prompt": "hi", "family": "invalid"}),
            ("ask_agy", {"prompt": "hi", "cd": "/nonexistent_dir_xyz_987654"}),
        ]
        for tool, args in cases:
            with self.subTest(tool=tool, args=args):
                res = agy_mcp.handle_tool_call(tool, args)
                self.assertTrue(res["isError"])

    def test_claude_kiro_and_codex_strict_validation(self) -> None:
        for res in (
            claude_mcp.handle_tool_call("ask_claude", {"prompt": "hi", "disable_mcp": "yes"}),
            claude_mcp.handle_tool_call("ask_claude", {"prompt": "hi", "model": "-bad"}),
            kiro_mcp.handle_tool_call("ask_kiro", {"prompt": "hi", "mode": "bogus"}),
            kiro_mcp.handle_tool_call("ask_kiro", {"prompt": "hi", "timeout_s": 1}),
            codex_mcp.handle_tool_call("ask_codex", {"prompt": "hi", "sandbox": "invalid"}),
            codex_mcp.handle_tool_call("ask_codex", {"prompt": "hi", "model": "--bad"}),
            codex_mcp.handle_tool_call("ask_codex", {"prompt": "hi", "effort": "ultra;rm"}),
            codex_mcp.handle_tool_call("ask_codex", {"prompt": "hi", "image": ["nonexistent.png"]}),
            codex_mcp.handle_tool_call("ask_codex", {"prompt": "hi", "image": ["bad\x00path.png"]}),
        ):
            self.assertTrue(res["isError"])


class TestMockedToolExecution(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_agy_mcp_auto_swap_and_legacy_tool_name(self) -> None:
        state_file = self.tmp / "agy_calls.json"
        fake_agy = self.tmp / "fake_agy.py"
        fake_agy.write_text(
            f"""
import json, sys
from pathlib import Path
sf = Path({str(state_file)!r})
calls = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else []
calls.append(sys.argv[1:])
sf.write_text(json.dumps(calls), encoding="utf-8")
if len(calls) == 1:
    print(json.dumps({{"status": "ERROR", "conversation_id": "s-1", "num_turns": 1, "error": "RESOURCE_EXHAUSTED"}}))
    sys.exit(1)
print(json.dumps({{"status": "SUCCESS", "conversation_id": "s-1", "num_turns": 2, "response": "mcp ok"}}))
""",
            encoding="utf-8",
        )
        fake_swap = self.tmp / "fake_swap.py"
        fake_swap.write_text("print('swapped ok')\n", encoding="utf-8")

        env = {
            "AGY_EXE": str(fake_agy),
            "AGY_SWAP_EXE": str(fake_swap),
            "AGY_SWAP_GUARD_DIR": str(self.tmp / "guard"),
        }
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(agy_mcp, "SWAP_RETRY_DELAY_SECONDS", 0.0),
        ):
            # Also verify legacy ask_gemini name works seamlessly
            res = agy_mcp.handle_tool_call("ask_gemini", {"prompt": "review code", "cd": str(self.tmp)})

        self.assertFalse(res["isError"], res["content"][0]["text"])
        body = res["content"][0]["text"]
        self.assertIn("mcp ok", body)
        self.assertIn("session_id: s-1", body)
        self.assertIn("auto-swaps: 1", body)

        calls = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 2)
        self.assertIn("--mode", calls[0])
        self.assertIn("plan", calls[0])
        self.assertIn("--resume", calls[1])
        self.assertIn("s-1", calls[1])

    def test_agy_mcp_large_prompt_via_stdin_and_post_swap_fresh_fallback(self) -> None:
        state_file = self.tmp / "agy_fallback_calls.json"
        fake_agy = self.tmp / "fake_agy_fallback.py"
        fake_agy.write_text(
            f"""
import json, sys
from pathlib import Path
sf = Path({str(state_file)!r})
calls = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else []
calls.append({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}})
sf.write_text(json.dumps(calls), encoding="utf-8")
if len(calls) == 1:
    print(json.dumps({{"status": "ERROR", "conversation_id": "s-old", "num_turns": 1, "error": "RESOURCE_EXHAUSTED"}}))
    sys.exit(1)
if len(calls) == 2:
    print(json.dumps({{"status": "ERROR", "conversation_id": "s-old", "num_turns": 0, "error": 'conversation "s-old" not found'}}))
    sys.exit(1)
print(json.dumps({{"status": "SUCCESS", "conversation_id": "s-new", "num_turns": 1, "response": "recovered fresh"}}))
""",
            encoding="utf-8",
        )
        fake_swap = self.tmp / "fake_swap_fb.py"
        fake_swap.write_text("print('swapped ok')\n", encoding="utf-8")

        big_prompt = "P" * 40_000
        env = {
            "AGY_EXE": str(fake_agy),
            "AGY_SWAP_EXE": str(fake_swap),
            "AGY_SWAP_GUARD_DIR": str(self.tmp / "guard_fb"),
        }
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(agy_mcp, "SWAP_RETRY_DELAY_SECONDS", 0.0),
        ):
            res = agy_mcp.handle_tool_call("ask_agy", {"prompt": big_prompt, "cd": str(self.tmp)})

        self.assertFalse(res["isError"], res["content"][0]["text"])
        body = res["content"][0]["text"]
        self.assertIn("recovered fresh", body)
        self.assertIn("session_id: s-new", body)
        self.assertIn("fresh-session-fallback", body)

        calls = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 3)
        self.assertNotIn("-p", calls[0]["argv"])
        self.assertEqual(len(calls[0]["stdin"]), 40_000)
        self.assertIn("--resume", calls[1]["argv"])
        self.assertNotIn("--resume", calls[2]["argv"])
        self.assertEqual(len(calls[2]["stdin"]), 40_000)

    def test_claude_mcp_disables_nested_mcp_and_parses_json(self) -> None:
        capture = self.tmp / "claude_capture.json"
        fake_claude = self.tmp / "fake_claude.py"
        fake_claude.write_text(
            f"""
import json, sys
from pathlib import Path
Path({str(capture)!r}).write_text(json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}), encoding="utf-8")
print(json.dumps({{
    "result": "claude analysis complete",
    "session_id": "cl-42",
    "is_error": False,
    "num_turns": 3,
    "modelUsage": {{"claude-opus-5-5": {{}}}}
}}))
""",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"CLAUDE_EXE": str(fake_claude)}):
            res = claude_mcp.handle_tool_call(
                "ask_claude",
                {"prompt": "audit auth.py", "cd": str(self.tmp), "effort": "high"},
            )
        self.assertFalse(res["isError"], res["content"][0]["text"])
        text = res["content"][0]["text"]
        self.assertIn("claude analysis complete", text)
        self.assertIn("session_id: cl-42", text)
        self.assertIn("effort: high", text)

        got = json.loads(capture.read_text(encoding="utf-8"))
        self.assertEqual(got["stdin"], "audit auth.py")
        self.assertIn("--permission-mode", got["argv"])
        self.assertIn("plan", got["argv"])
        self.assertIn("--strict-mcp-config", got["argv"])
        self.assertIn('{"mcpServers":{}}', got["argv"])

    def test_kiro_mcp_readonly_tools_and_spec_mode_and_stream_json(self) -> None:
        capture = self.tmp / "kiro_capture.json"
        fake_kiro = self.tmp / "fake_kiro.py"
        fake_kiro.write_text(
            f"""
import json, sys
from pathlib import Path
Path({str(capture)!r}).write_text(json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}), encoding="utf-8")
print(json.dumps({{"type": "session", "session_id": "kr-99"}}))
print(json.dumps({{"type": "assistant_delta", "delta": "Part 1 "}}))
print(json.dumps({{"params": {{"update": {{"sessionUpdate": "agent_message", "content": {{"text": "Part 2"}}}}}}}}))
""",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"KIRO_EXE": str(fake_kiro)}):
            res = kiro_mcp.handle_tool_call(
                "ask_kiro",
                {"prompt": "draft spec", "cd": str(self.tmp), "mode": "spec"},
            )
        self.assertFalse(res["isError"], res["content"][0]["text"])
        text = res["content"][0]["text"]
        self.assertIn("Part 1 Part 2", text)
        self.assertIn("session_id: kr-99", text)
        self.assertIn("mode: spec", text)

        got = json.loads(capture.read_text(encoding="utf-8"))
        self.assertEqual(got["stdin"], "draft spec")
        self.assertIn("--trust-tools", got["argv"])
        self.assertIn(kiro_mcp.KIRO_READONLY_TOOLS, got["argv"])
        self.assertIn("--v3", got["argv"])
        self.assertIn("--mode", got["argv"])
        self.assertIn("spec", got["argv"])

    def test_kiro_mcp_success_mentioning_login_is_not_misclassified_as_auth_error(self) -> None:
        fake_kiro = self.tmp / "fake_kiro_login_doc.py"
        fake_kiro.write_text(
            """
import json
print(json.dumps({"type": "assistant_delta", "data": {"sessionId": "kr-doc", "delta": "If not logged in, run kiro-cli login."}}))
print(json.dumps({"type": "result", "data": {"text": "If not logged in, run kiro-cli login."}}))
""",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"KIRO_EXE": str(fake_kiro)}):
            res = kiro_mcp.handle_tool_call("ask_kiro", {"prompt": "review docs", "cd": str(self.tmp)})

        self.assertFalse(res["isError"], res["content"][0]["text"])
        body = res["content"][0]["text"]
        # Duplicate final summary event should not double-print the assistant text
        self.assertEqual(body.count("If not logged in, run kiro-cli login."), 1)
        self.assertIn("session_id: kr-doc", body)

    def test_kiro_stream_parser_handles_data_envelope_and_run_error(self) -> None:
        raw_ok = "\n".join(
            [
                json.dumps({"type": "message", "data": {"role": "user", "text": "echoed user prompt"}}),
                json.dumps({"type": "assistant_delta", "data": {"sessionId": "kr-data-1", "delta": "Hello "}}),
                json.dumps({"type": "result", "data": {"text": "Kiro"}}),
            ]
        )
        text, sid = kiro_mcp.parse_kiro_stream(raw_ok)
        self.assertEqual(text, "Hello Kiro")
        self.assertEqual(sid, "kr-data-1")

        raw_err = json.dumps(
            {"type": "runError", "data": {"sessionId": "kr-err-2", "stage": "quota", "message": "Model unavailable"}}
        )
        err_text, err_sid = kiro_mcp.parse_kiro_stream(raw_err)
        self.assertEqual(err_text, "Model unavailable")
        self.assertEqual(err_sid, "kr-err-2")

        # Even if kiro-cli exits 0 after emitting a runError with no assistant output, treat as error
        fake_kiro_err = self.tmp / "fake_kiro_run_err.py"
        fake_kiro_err.write_text(
            'import json\nprint(json.dumps({"type": "runError", "data": {"sessionId": "kr-e0", "message": "Quota blocked"}}))\n',
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"KIRO_EXE": str(fake_kiro_err)}):
            res = kiro_mcp.handle_tool_call("ask_kiro", {"prompt": "hi", "cd": str(self.tmp)})
        self.assertTrue(res["isError"])
        self.assertIn("Quota blocked", res["content"][0]["text"])
        self.assertIn("session_id: kr-e0", res["content"][0]["text"])

    def test_codex_mcp_unrestricted_model_ultra_effort_stdin_and_resume(self) -> None:
        capture = self.tmp / "codex_capture.json"
        fake_codex = self.tmp / "fake_codex.py"
        fake_codex.write_text(
            f"""
import json, sys
from pathlib import Path
Path({str(capture)!r}).write_text(json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}), encoding="utf-8")
print(json.dumps({{"type": "thread.started", "thread_id": "th-62-ultra"}}))
print(json.dumps({{"type": "item.completed", "item": {{"id": "item_0", "type": "error", "message": "deprecated config warning"}}}}))
print(json.dumps({{"type": "item.completed", "item": {{"id": "item_1", "type": "agent_message", "text": "SOL_62_ULTRA_OK"}}}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 1200, "cached_input_tokens": 900, "output_tokens": 20, "reasoning_output_tokens": 12}}}}))
""",
            encoding="utf-8",
        )
        # Verify relative image resolution against cd, `--` separator before `-`, sandbox & profile pass-through
        img_rel = Path("pics") / "ui.png"
        img_abs = self.tmp / img_rel
        img_abs.parent.mkdir(parents=True, exist_ok=True)
        img_abs.write_bytes(b"\x89PNG\r\n")

        big_prompt = "P" * 40000
        with mock.patch.dict(os.environ, {"CODEX_EXE": str(fake_codex)}):
            res1 = codex_mcp.handle_tool_call(
                "ask_codex",
                {
                    "prompt": big_prompt,
                    "cd": str(self.tmp),
                    "model": "gpt-6.2-sol",
                    "effort": "ultra",
                    "profile": "fast",
                    "image": [str(img_rel)],
                },
            )
        self.assertFalse(res1["isError"], res1["content"][0]["text"])
        t1 = res1["content"][0]["text"]
        self.assertIn("SOL_62_ULTRA_OK", t1)
        self.assertIn("session_id: th-62-ultra", t1)
        self.assertIn("model: gpt-6.2-sol", t1)
        self.assertIn("effort: ultra", t1)
        self.assertIn("cached:900", t1)

        got1 = json.loads(capture.read_text(encoding="utf-8"))
        self.assertEqual(len(got1["stdin"]), 40000)
        self.assertEqual(got1["argv"][0], "exec")
        self.assertIn("--sandbox", got1["argv"])
        self.assertIn("read-only", got1["argv"])
        self.assertIn("--profile", got1["argv"])
        self.assertIn("fast", got1["argv"])
        self.assertIn("--image", got1["argv"])
        self.assertIn(str(img_abs.resolve()), got1["argv"])
        self.assertIn("gpt-6.2-sol", got1["argv"])
        self.assertIn('model_reasoning_effort="ultra"', got1["argv"])
        self.assertEqual(got1["argv"][-2:], ["--", "-"])

        # Verify resume command ordering, `--` separator, explicit sandbox, and legacy "codex" tool alias
        with mock.patch.dict(os.environ, {"CODEX_EXE": str(fake_codex)}):
            res2 = codex_mcp.handle_tool_call(
                "codex",
                {
                    "prompt": "follow up",
                    "cd": str(self.tmp),
                    "session_id": "th-62-ultra",
                    "sandbox": "workspace-write",
                    "model": "gpt-6.2-astra",
                    "effort": "ultra",
                },
            )
        self.assertFalse(res2["isError"], res2["content"][0]["text"])
        self.assertIn("mode: writable", res2["content"][0]["text"])
        got2 = json.loads(capture.read_text(encoding="utf-8"))
        self.assertIn("resume", got2["argv"])
        self.assertIn("workspace-write", got2["argv"])
        self.assertEqual(got2["argv"][-3:], ["--", "th-62-ultra", "-"])

    def test_codex_jsonl_parser_handles_fatal_after_message_item_errors_and_traceback(self) -> None:
        # 1. Intermediate agent_message followed by turn.failed must still report error without masking
        raw_mid_fail = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "th-mid"}),
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Checking files..."}}),
                json.dumps({"type": "error", "message": "Reconnecting... waiting for network (401 Unauthorized)"}),
                json.dumps({"type": "error", "message": "401 Unauthorized"}),
                json.dumps({"type": "turn.failed", "error": {"message": "401 Unauthorized"}}),
            ]
        )
        txt, tid, is_err, _ = codex_mcp.parse_codex_jsonl(raw_mid_fail)
        self.assertTrue(is_err)
        self.assertEqual(tid, "th-mid")
        self.assertEqual(txt.count("401 Unauthorized"), 1)
        self.assertIn("[partial output]", txt)
        self.assertIn("Checking files...", txt)

        # 2. Only item.type == "error" with no turn.completed must surface error rather than empty success
        raw_item_only = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "th-ie"}),
                json.dumps({"type": "item.completed", "item": {"type": "error", "message": "Provider rejected request"}}),
            ]
        )
        txt2, tid2, is_err2, _ = codex_mcp.parse_codex_jsonl(raw_item_only)
        self.assertTrue(is_err2)
        self.assertEqual(tid2, "th-ie")
        self.assertIn("Provider rejected request", txt2)

        # 3. Non-JSON panic/traceback after thread.started must not be discarded
        raw_panic = json.dumps({"type": "thread.started", "thread_id": "th-p"}) + "\nthread 'main' panicked at crash\n"
        txt3, tid3, is_err3, _ = codex_mcp.parse_codex_jsonl(raw_panic)
        self.assertFalse(is_err3)
        self.assertEqual(tid3, "th-p")
        self.assertIn("panicked at crash", txt3)


if __name__ == "__main__":
    unittest.main()
