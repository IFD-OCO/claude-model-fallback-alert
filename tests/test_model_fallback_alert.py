"""Offline tests. All test files and the synthetic home stay under this directory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "model_fallback_alert.py"
sys.path.insert(0, str(HERE.parent))
import model_fallback_alert as alert


def marker(**more):
    row = {"type": "system", "isSidechain": False, "subtype": "model_refusal_fallback",
           "originalModel": "claude-opus-5-5", "fallbackModel": "claude-opus-4-8",
           "apiRefusalCategory": "cyber", "timestamp": "2026-12-06T01:23:45.678Z",
           "content": "private content", "apiRefusalExplanation": "private explanation"}
    row.update(more)
    return row


def assistant(model, sidechain=False):
    return {"type": "assistant", "isSidechain": sidechain, "message": {"model": model}}


def line(row):
    return json.dumps(row).encode() + b"\n"


class AlertTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=str(HERE))
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.transcript = self.root / "fixture.jsonl"
        self.transcript.touch()
        self.env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root),
                        PYTHONDONTWRITEBYTECODE="1", TMP=str(self.root), TEMP=str(self.root),
                        TMPDIR=str(self.root))
        self.env.pop("CLAUDE_EXPECTED_MODEL_PREFIX", None)
        self.payload = {"transcript_path": str(self.transcript), "session_id": "session-1",
                        "hook_event_name": "UserPromptSubmit"}
        self.state = self.root / ".claude" / "hook_state" / "model-fallback-alert"

    def run_cli(self, *args, data=b"", env=None):
        return subprocess.run([sys.executable, "-B", str(SCRIPT)] + list(args),
                              input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=str(self.root), env=env or self.env, check=False, timeout=15)

    def hook(self, **extra_env):
        result = self.run_cli(data=json.dumps(self.payload).encode(),
                              env=dict(self.env, **extra_env))
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        return json.loads(result.stdout) if result.stdout else None

    def test_fallback_notifies_both_audiences_once(self):
        self.transcript.write_bytes(line(marker()))
        out = self.hook()
        self.assertIn("claude-opus-5-5 -> claude-opus-4-8", out["systemMessage"])
        self.assertIn("category: cyber", out["systemMessage"])
        self.assertIn("2026-12-06T01:23:45.678Z", out["systemMessage"])
        self.assertIn("permitted work", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.payload["hook_event_name"] = "PostToolUse"
        self.assertIsNone(self.hook())
        self.assertNotIn("private", json.dumps(out))
        state, = self.state.glob("*.json")
        self.assertTrue(json.loads(state.read_text())["notified"])

    def test_post_tool_use_name_preserved(self):
        self.transcript.write_bytes(line(marker()))
        self.payload["hook_event_name"] = "PostToolUse"
        self.assertEqual(self.hook()["hookSpecificOutput"]["hookEventName"], "PostToolUse")

    def test_no_marker_no_output_even_if_model_differs(self):
        self.transcript.write_bytes(line(assistant("claude-opus-4-8")) + line({"type": "user",
                                   "subtype": "model_refusal_fallback", "message": marker()}))
        self.assertIsNone(self.hook())

    def test_invalid_input_and_broken_records_fail_open(self):
        for input_data in (b"", b"{", b"null", b"[]", b'{"hook_event_name":[]}'):
            result = self.run_cli(data=input_data)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
        self.transcript.write_bytes(b'{"assistant":\xff}\n[0]\n')
        self.assertIsNone(self.hook())
        with self.transcript.open("ab") as f:
            f.write(line(marker()))
        self.assertIsNotNone(self.hook())

    def test_prefix_opt_in_on_previously_scanned_transcript(self):
        self.transcript.write_bytes(line(assistant("claude-opus-4-8")))
        self.assertIsNone(self.hook())
        out = self.hook(CLAUDE_EXPECTED_MODEL_PREFIX="claude-opus-5")
        self.assertIn("cause unknown", out["systemMessage"])
        self.assertIn("claude-opus-4-8", out["systemMessage"])

    def test_prefix_only_checks_last_real_mainline_assistant(self):
        self.transcript.write_bytes(b"".join(line(r) for r in (
            assistant("claude-opus-4-8"), assistant("claude-opus-5-5"),
            assistant("claude-opus-4-8", True), assistant("<synthetic>"))))
        self.assertIsNone(self.hook(CLAUDE_EXPECTED_MODEL_PREFIX="claude-opus-5"))

    def test_explicit_signal_takes_precedence(self):
        self.transcript.write_bytes(line(assistant("claude-opus-4-8")) + line(marker()))
        self.assertIn("fallback recorded", self.hook(
            CLAUDE_EXPECTED_MODEL_PREFIX="claude-opus-5")["systemMessage"])

    def test_waits_for_partial_record_then_notifies(self):
        data = line(marker())
        self.transcript.write_bytes(data[:-2])
        self.assertIsNone(self.hook())
        with self.transcript.open("ab") as f:
            f.write(data[-2:])
        self.assertIsNotNone(self.hook())

    def test_file_truncation_restarts_offset(self):
        self.transcript.write_bytes(b"{}\n" * 300)
        self.assertIsNone(self.hook())
        self.transcript.write_bytes(line(marker()))
        self.assertIsNotNone(self.hook())

    def test_first_scan_limited_to_last_four_mib(self):
        self.transcript.write_bytes(line(marker()) + b"x" * (alert.FIRST_TAIL + 9) + b"\n")
        self.assertIsNone(self.hook())
        with self.transcript.open("ab") as f:
            f.write(line(marker()))
        self.assertIsNotNone(self.hook())

    def test_same_cleaned_id_would_not_merge_sessions(self):
        self.transcript.write_bytes(line(marker()))
        for sid in ("../session", ".._session"):
            self.payload["session_id"] = sid
            self.assertIsNotNone(self.hook())
        self.assertEqual(len(list(self.state.glob("*.json"))), 2)

    def test_unknown_metadata_never_printed_and_scan_is_read_only(self):
        self.transcript.write_bytes(line(marker(originalModel={"private": 7},
                  fallbackModel="private string", timestamp="<private>",
                  apiRefusalCategory=["private data"])))
        result = self.run_cli("--scan", str(self.transcript))
        self.assertEqual(json.loads(result.stdout), {"kind": "fallback", "from": "unknown",
                         "to": "unknown", "category": "unknown", "ts": "unknown"})
        self.assertFalse(self.state.exists())

    def test_scan_all_recursive_counts_only_explicit_rows(self):
        nested = self.root / "sub"
        nested.mkdir()
        self.transcript.write_bytes(line(marker()) + line(assistant("claude-opus-4-8")))
        (nested / "second.jsonl").write_bytes(b'{"assistant":,}\n' + line(marker()).rstrip())
        (nested / "skip.txt").write_bytes(line(marker()))
        result = self.run_cli("--scan-all", str(self.root), env=dict(
            self.env, CLAUDE_EXPECTED_MODEL_PREFIX="other"))
        self.assertEqual(result.returncode, 0)
        lines = result.stdout.decode().splitlines()
        self.assertEqual((len(lines), lines[-1]), (4, "Total: 2"))
        self.assertEqual({s.split("\t")[-1] for s in lines[1:3]}, {"fixture.jsonl", "second.jsonl"})
        self.assertNotIn(str(self.root), result.stdout.decode())
        self.assertFalse(self.state.exists())

    def test_scan_all_default_fake_home(self):
        target = self.root / ".claude" / "projects"
        target.mkdir(parents=True)
        (target / "a.jsonl").write_bytes(line(marker()))
        out = self.run_cli("--scan-all")
        self.assertEqual(out.returncode, 0)
        self.assertIn(b"Total: 1", out.stdout)
        self.assertFalse(self.state.exists())

    def test_lock_contention_keeps_state_unchanged(self):
        self.assertIsNone(self.hook())
        self.transcript.write_bytes(line(marker()))
        lock, = self.state.glob("*.lock")
        with lock.open("a+b") as f:
            alert.try_lock(f)
            self.assertIsNone(self.hook())
        self.assertIsNotNone(self.hook())

    def test_no_warning_if_state_cannot_be_saved(self):
        self.transcript.write_bytes(line(marker()))
        with mock.patch.object(alert, "save_state", side_effect=OSError()):
            with self.assertRaises(OSError):
                alert.notice(self.payload, self.state)
        self.assertIsNotNone(self.hook())


if __name__ == "__main__":
    unittest.main()
