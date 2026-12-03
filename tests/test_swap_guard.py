"""Tests for agy_run.swap_guard: locks, family_seqs, rollback immunity, 429 detection, JSON parsing."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from agy_run import swap_guard


class TestQuotaAndParsing(unittest.TestCase):
    def test_is_quota_error_positive_cases(self) -> None:
        positives = [
            "HTTP/2 429",
            "HTTP/1.1 429 Too Many Requests",
            "status code: 429",
            "status=429",
            "code: 429",
            "error: 429",
            "429 RESOURCE_EXHAUSTED",
            "429 rate_limit",
            "429 too many requests",
            "RESOURCE_EXHAUSTED: try again later",
            "Credits balance is too low",
            "Quota exceeded for model",
            "Quota exhausted",
            "Insufficient quota",
            "rate_limit_exceeded",
            "Usage limit reached",
            "Capacity exhausted",
        ]
        for msg in positives:
            with self.subTest(msg=msg):
                self.assertTrue(swap_guard.is_quota_error(msg))

    def test_is_quota_error_rejects_false_positives(self) -> None:
        negatives = [
            "",
            "   \n  ",
            "2026-04-29 14:29:00 INFO started",
            "SyntaxError at line 429 in module.py",
            "Server listening on port 8429",
            "Processed 429 records successfully",
            "commit 429deadbeef merged",
            "HTTP/1.1 200 OK (body length 429)",
            "file_429.txt not found",
        ]
        for msg in negatives:
            with self.subTest(msg=msg):
                self.assertFalse(swap_guard.is_quota_error(msg))

    def test_extract_error_surface_ignores_success_body(self) -> None:
        surface = swap_guard.extract_error_surface(
            stderr_text="",
            parsed={"status": "SUCCESS", "response": "HTTP/2 429 RESOURCE_EXHAUSTED in docs"},
            resp_text="HTTP/2 429 RESOURCE_EXHAUSTED in docs",
            is_err=False,
        )
        self.assertEqual(surface, "")
        self.assertFalse(swap_guard.is_quota_error(surface))

    def test_extract_error_surface_captures_error_field_and_stderr(self) -> None:
        surface = swap_guard.extract_error_surface(
            stderr_text="status code: 429",
            parsed={"status": "ERROR", "error": {"code": "RESOURCE_EXHAUSTED"}},
            resp_text="ignored when error field present",
            is_err=True,
        )
        self.assertIn("status code: 429", surface)
        self.assertIn("RESOURCE_EXHAUSTED", surface)
        self.assertTrue(swap_guard.is_quota_error(surface))

    def test_parse_agy_json_variants(self) -> None:
        # 1. Noisy log lines followed by single-line JSON
        raw = 'loading plugins...\n{"response": "done", "conversation_id": "c-1", "status": "SUCCESS", "num_turns": 2}\n'
        resp, sid, is_err, note, data = swap_guard.parse_agy_json(raw)
        self.assertEqual(resp, "done")
        self.assertEqual(sid, "c-1")
        self.assertFalse(is_err)
        self.assertEqual(note, "turns: 2")
        self.assertEqual(data["num_turns"], 2)

        # 2. Pretty-printed multi-line JSON with error status
        pretty = json.dumps(
            {"conversation_id": "c-2", "status": "FAILED", "error": "quota exceeded"},
            indent=2,
        )
        resp, sid, is_err, note, data = swap_guard.parse_agy_json(f"banner\n{pretty}\n")
        self.assertEqual(resp, "quota exceeded")
        self.assertEqual(sid, "c-2")
        self.assertTrue(is_err)
        self.assertIsNone(note)

        # 3. Plain text fallback
        resp, sid, is_err, note, data = swap_guard.parse_agy_json("plain output only")
        self.assertEqual(resp, "plain output only")
        self.assertIsNone(sid)
        self.assertFalse(is_err)
        self.assertEqual(data, {})

    def test_parse_agy_stream_json_envelope_and_partial_stream(self) -> None:
        # 1. Successful stream-json result envelope
        stream_ok = "\n".join(
            [
                json.dumps({"event": "init", "conversation_id": "c-stream-ok", "init": {}}),
                json.dumps({"event": "step_update", "step_update": {"conversation_id": "c-stream-ok", "text_delta": "OK"}}),
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "conversation_id": "c-stream-ok",
                            "status": "SUCCESS",
                            "response": "OK\n",
                            "num_turns": 1,
                        },
                    }
                ),
            ]
        )
        resp, sid, is_err, note, data = swap_guard.parse_agy_json(stream_ok)
        self.assertEqual(resp, "OK\n")
        self.assertEqual(sid, "c-stream-ok")
        self.assertFalse(is_err)
        self.assertEqual(note, "turns: 1")
        self.assertEqual(data["status"], "SUCCESS")

        # 2. Error stream-json result envelope (e.g. 429 quota)
        stream_err = json.dumps(
            {
                "event": "result",
                "result": {
                    "conversation_id": "c-stream-err",
                    "status": "ERROR",
                    "response": "",
                    "error": "HTTP/2 429 RESOURCE_EXHAUSTED",
                    "num_turns": 2,
                },
            }
        )
        resp, sid, is_err, note, data = swap_guard.parse_agy_json(stream_err)
        self.assertEqual(resp, "HTTP/2 429 RESOURCE_EXHAUSTED")
        self.assertEqual(sid, "c-stream-err")
        self.assertTrue(is_err)
        self.assertEqual(note, "turns: 2")
        self.assertEqual(data["error"], "HTTP/2 429 RESOURCE_EXHAUSTED")
        self.assertTrue(swap_guard.is_quota_error(swap_guard.extract_error_surface("", data, resp, True)))

        # 3. Partial stream aborted after init/step_update still preserves conversation_id
        partial = "\n".join(
            [
                json.dumps({"event": "init", "conversation_id": "c-partial", "init": {}}),
                json.dumps({"event": "step_update", "step_update": {"conversation_id": "c-partial", "step_index": 0}}),
            ]
        )
        _, sid, is_err, _, _ = swap_guard.parse_agy_json(partial)
        self.assertEqual(sid, "c-partial")
        self.assertFalse(is_err)

    def test_is_resume_rejection_error(self) -> None:
        self.assertTrue(swap_guard.is_resume_rejection_error('conversation "abc-123" not found'))
        self.assertTrue(swap_guard.is_resume_rejection_error("session xyz permission denied"))
        self.assertTrue(swap_guard.is_resume_rejection_error("failed to resume conversation"))
        self.assertFalse(swap_guard.is_resume_rejection_error("file foo.py not found"))
        self.assertFalse(swap_guard.is_resume_rejection_error("HTTP/2 429 RESOURCE_EXHAUSTED"))

    def test_infer_swap_family(self) -> None:
        self.assertEqual(swap_guard.infer_swap_family("claude-opus-5-5-high"), "claude")
        self.assertEqual(swap_guard.infer_swap_family("orchestrator-argon"), "argon")
        self.assertEqual(swap_guard.infer_swap_family("gpt-5-high"), "gpt")
        self.assertEqual(swap_guard.infer_swap_family("gemini-4-neon-high"), "gemini")

        with mock.patch.dict(os.environ, {swap_guard.ENV_DEFAULT_FAMILY: "claude"}):
            self.assertEqual(swap_guard.infer_swap_family(""), "claude")
            self.assertEqual(swap_guard.infer_swap_family("", default_family="argon"), "argon")

        with mock.patch.dict(os.environ, {swap_guard.ENV_DEFAULT_FAMILY: "unknown"}):
            self.assertEqual(swap_guard.infer_swap_family(""), "gemini")


class TestSwapCoordination(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.lock_path = self.tmp / "swap.lock"
        self.state_path = self.tmp / "last_swap.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_multiprocess_lock_race_executes_exactly_one_swap(self) -> None:
        """Four concurrent OS processes hitting 429 on the same family must swap exactly once."""
        counter_file = self.tmp / "swap_calls.log"
        worker_script = self.tmp / "race_worker.py"
        worker_script.write_text(
            f"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, {SRC_DIR!r})
from agy_run.swap_guard import coordinate_swap

lock_path = Path(sys.argv[1])
state_path = Path(sys.argv[2])
counter_path = Path(sys.argv[3])
snap = json.loads(sys.argv[4])

def runner(fam: str):
    time.sleep(0.15)
    with open(counter_path, "a", encoding="utf-8") as fh:
        fh.write(fam + "\\n")
    return True, "switched"

res = coordinate_swap(
    family="gemini",
    attempt_snapshot=snap,
    lock_path=lock_path,
    state_path=state_path,
    swap_timeout_s=30,
    min_gap_s=0.0,
    swap_runner=runner,
)
print(json.dumps(res))
""",
            encoding="utf-8",
        )

        snap = swap_guard.get_swap_snapshot("gemini", state_path=self.state_path)
        procs = [
            subprocess.Popen(
                [sys.executable, str(worker_script), str(self.lock_path), str(self.state_path), str(counter_file), json.dumps(snap)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(4)
        ]

        results = []
        for proc in procs:
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, f"worker failed: {err}")
            results.append(json.loads(out.strip()))

        actions = [r["action"] for r in results]
        self.assertEqual(actions.count("swapped"), 1, f"unexpected actions: {actions}")
        self.assertEqual(actions.count("reused_recent_swap"), 3, f"unexpected actions: {actions}")
        self.assertTrue(all(r["ok"] for r in results))

        calls = counter_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(calls, ["gemini"])

        state = swap_guard.read_state(self.state_path)
        self.assertEqual(state["swap_seq"], 1)
        self.assertEqual(state["family_seqs"]["gemini"], 1)

    def test_lock_timeout_when_held_by_another_process(self) -> None:
        ready_file = self.tmp / "lock_ready"
        holder = self.tmp / "holder.py"
        holder.write_text(
            f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {SRC_DIR!r})
from agy_run.swap_guard import acquire_global_lock

lock_path = Path(sys.argv[1])
ready_path = Path(sys.argv[2])
with acquire_global_lock(lock_path=lock_path, timeout_s=10):
    ready_path.write_text("locked", encoding="utf-8")
    time.sleep(2.5)
""",
            encoding="utf-8",
        )
        proc = subprocess.Popen([sys.executable, str(holder), str(self.lock_path), str(ready_file)])
        try:
            deadline = time.monotonic() + 10.0
            while not ready_file.exists():
                self.assertLess(time.monotonic(), deadline, "holder never acquired lock")
                time.sleep(0.05)

            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                with swap_guard.acquire_global_lock(lock_path=self.lock_path, timeout_s=0.35, poll_interval_s=0.05):
                    pass
            elapsed = time.monotonic() - t0
            self.assertGreaterEqual(elapsed, 0.25)
            self.assertLess(elapsed, 2.0)
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_consecutive_empty_accounts_advance_monotonic_family_seq(self) -> None:
        calls: list[str] = []

        def runner(fam: str) -> tuple[bool, str]:
            calls.append(fam)
            return True, f"acct-{len(calls)}"

        # Attempt 1 fails on empty account #1
        snap1 = swap_guard.get_swap_snapshot("gemini", state_path=self.state_path)
        r1 = swap_guard.coordinate_swap(
            family="gemini",
            attempt_snapshot=snap1,
            lock_path=self.lock_path,
            state_path=self.state_path,
            min_gap_s=0.0,
            swap_runner=runner,
        )
        self.assertEqual(r1["action"], "swapped")
        self.assertEqual(r1["family_seq"], 1)

        # Attempt 2 starts AFTER swap #1 -> fresh snapshot -> immediately hits empty account #2
        snap2 = swap_guard.get_swap_snapshot("gemini", state_path=self.state_path)
        self.assertEqual(snap2["family_seq"], 1)
        r2 = swap_guard.coordinate_swap(
            family="gemini",
            attempt_snapshot=snap2,
            lock_path=self.lock_path,
            state_path=self.state_path,
            min_gap_s=0.0,
            swap_runner=runner,
        )
        self.assertEqual(r2["action"], "swapped")
        self.assertEqual(r2["family_seq"], 2)
        self.assertEqual(len(calls), 2)

    def test_cross_family_isolation(self) -> None:
        calls: list[str] = []

        def runner(fam: str) -> tuple[bool, str]:
            calls.append(fam)
            return True, f"swapped-{fam}"

        gemini_snap = swap_guard.get_swap_snapshot("gemini", state_path=self.state_path)
        claude_snap = swap_guard.get_swap_snapshot("claude", state_path=self.state_path)

        # Gemini swaps first
        rg = swap_guard.coordinate_swap(
            family="gemini",
            attempt_snapshot=gemini_snap,
            lock_path=self.lock_path,
            state_path=self.state_path,
            min_gap_s=0.0,
            swap_runner=runner,
        )
        self.assertEqual(rg["action"], "swapped")

        # Claude took its snapshot before gemini swapped, but must STILL swap its own family
        rc = swap_guard.coordinate_swap(
            family="claude",
            attempt_snapshot=claude_snap,
            lock_path=self.lock_path,
            state_path=self.state_path,
            min_gap_s=0.0,
            swap_runner=runner,
        )
        self.assertEqual(rc["action"], "swapped")
        self.assertEqual(calls, ["gemini", "claude"])

        state = swap_guard.read_state(self.state_path)
        self.assertEqual(state["swap_seq"], 2)
        self.assertEqual(state["family_seqs"], {"gemini": 1, "claude": 1})

    def test_wall_clock_rollback_does_not_stall_debounce(self) -> None:
        # Simulate last_swap_ts 1 hour in the future (wall clock jumped backwards)
        future_state = {
            "swap_seq": 3,
            "family_seqs": {"gemini": 3},
            "last_swap_ts": time.time() + 3600.0,
            "family": "gemini",
        }
        self.state_path.write_text(json.dumps(future_state), encoding="utf-8")
        snap = swap_guard.get_swap_snapshot("gemini", state_path=self.state_path)

        t0 = time.monotonic()
        res = swap_guard.coordinate_swap(
            family="gemini",
            attempt_snapshot=snap,
            lock_path=self.lock_path,
            state_path=self.state_path,
            min_gap_s=3.0,
            swap_runner=lambda fam: (True, "ok"),
        )
        elapsed = time.monotonic() - t0
        self.assertTrue(res["ok"])
        self.assertEqual(res["action"], "swapped")
        self.assertEqual(res["family_seq"], 4)
        self.assertLess(elapsed, 1.0)

    def test_atomic_write_retries_permission_error_and_cleans_tmp(self) -> None:
        target = self.tmp / "atomic.json"
        real_replace = os.replace
        attempts = {"n": 0}

        def flaky_replace(src: Path | str, dst: Path | str) -> None:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise PermissionError("transient lock")
            real_replace(src, dst)

        with mock.patch("os.replace", side_effect=flaky_replace):
            swap_guard.atomic_write_text(target, '{"ok": true}\n', retries=5, delay_s=0.01)

        self.assertEqual(attempts["n"], 3)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}\n')
        leftovers = list(self.tmp.glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_state_persist_failure_still_returns_ok(self) -> None:
        snap = swap_guard.get_swap_snapshot("gemini", state_path=self.state_path)
        with mock.patch.object(swap_guard, "atomic_write_text", side_effect=OSError("disk full")):
            res = swap_guard.coordinate_swap(
                family="gemini",
                attempt_snapshot=snap,
                lock_path=self.lock_path,
                state_path=self.state_path,
                min_gap_s=0.0,
                swap_runner=lambda fam: (True, "switched"),
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["action"], "swapped")
        self.assertIn("disk full", res["message"])


if __name__ == "__main__":
    unittest.main()
