"""Unit tests for atomic state and rejected queue persistence."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  # Adds the local src directory to sys.path.

import orchestrator.state_store as state_store
from orchestrator.schemas import SchemaError
from orchestrator.state_store import (
    append_rejected,
    load_rejected,
    load_state,
    save_state,
    write_report,
)


def valid_state():
    return {
        "schema_version": 1,
        "run_id": "20261230-120000-test",
        "mode": "run",
        "status": "running",
        "started_at": "2026-12-30T12:00:00Z",
        "updated_at": "2026-12-30T12:00:00Z",
        "finished_at": None,
        "repo_root": str(Path("/repo").resolve()),
        "worktree_path": str(Path("/repo-worktree").resolve()),
        "branch": "speckit-orchestrator/test",
        "tasks_path": str(Path("/repo/tasks.md").resolve()),
        "config_path": str(Path("/repo/config.json").resolve()),
        "constitution_path": str(Path("/repo/.specify/memory/constitution.md").resolve()),
        "stop_file": str(Path("/repo/STOP").resolve()),
        "run_options": {
            "max_tasks": 2,
            "timeout_seconds": 1800,
            "max_again": 2,
            "max_denied": 2,
        },
        "current_task_id": "T019",
        "exit_code": None,
        "error": None,
        "tasks": {
            "T019": {
                "task_id": "T019",
                "line_number": 187,
                "title": "Implement atomic state persistence",
                "status": "running",
                "again_count": 0,
                "denied_count": 0,
                "max_again": 2,
                "max_denied": 2,
                "baseline_commit": "a" * 40,
                "last_commit": None,
                "history": [
                    {
                        "timestamp": "2026-12-30T12:00:00Z",
                        "event": "router_selected",
                        "verdict": None,
                        "reason": "Route selected",
                    }
                ],
            }
        },
    }


def rejected_entry(task_id="T020", denied_count=1, timestamp="2026-12-30T12:01:00Z"):
    return {
        "task_id": task_id,
        "verdict": "denied",
        "reason": "gate_failed",
        "again_count": 0,
        "denied_count": denied_count,
        "timestamp": timestamp,
        "diff": "diff --git a/file.txt b/file.txt",
        "gate_log": "returncode: 1",
        "last_prompt": "Implement the scoped task",
    }


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_dir.cleanup)
        self.root = Path(self.temporary_dir.name)
        self.state_path = self.root / "state.json"

    def test_valid_round_trip_uses_atomic_replace_and_leaves_no_temp_files(self):
        state = valid_state()
        original_replace = state_store.os.replace

        with patch.object(state_store.os, "replace", wraps=original_replace) as replace:
            save_state(self.state_path, state)

        self.assertEqual(load_state(self.state_path), state)
        replace.assert_called_once()
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_save_state_validates_without_replacing_existing_file(self):
        original = '{"preserve": true}\n'
        self.state_path.write_text(original, encoding="utf-8")
        invalid = valid_state()
        invalid["status"] = "invalid"

        with self.assertRaises(SchemaError):
            save_state(self.state_path, invalid)

        self.assertEqual(self.state_path.read_text(encoding="utf-8"), original)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_load_state_rejects_missing_corrupt_and_invalid_files_without_writing(self):
        with self.assertRaises(FileNotFoundError):
            load_state(self.state_path)
        self.assertFalse(self.state_path.exists())

        for content in ("{not json", json.dumps({"schema_version": 1})):
            with self.subTest(content=content):
                self.state_path.write_text(content, encoding="utf-8")
                with self.assertRaises((ValueError, SchemaError)):
                    load_state(self.state_path)
                self.assertEqual(self.state_path.read_text(encoding="utf-8"), content)

    def test_rejected_is_created_and_two_appends_preserve_history(self):
        path = self.root / "rejected.json"
        self.assertEqual(load_rejected(path), [])
        first = rejected_entry()
        second = rejected_entry("T021", 2, "2026-12-30T12:02:00Z")

        append_rejected(path, first)
        append_rejected(path, second)

        self.assertEqual(load_rejected(path), [first, second])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), [first, second])
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_invalid_rejected_entry_does_not_modify_queue(self):
        path = self.root / "rejected.json"
        first = rejected_entry()
        append_rejected(path, first)
        original = path.read_bytes()
        invalid = rejected_entry("T021")
        invalid["verdict"] = "again"

        with self.assertRaises(SchemaError):
            append_rejected(path, invalid)

        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(load_rejected(path), [first])

    def test_corrupt_rejected_file_is_not_overwritten(self):
        path = self.root / "rejected.json"
        path.write_text("[{broken", encoding="utf-8")

        with self.assertRaises(ValueError):
            load_rejected(path)
        with self.assertRaises(ValueError):
            append_rejected(path, rejected_entry())

        self.assertEqual(path.read_text(encoding="utf-8"), "[{broken")

    def test_report_contains_completed_summary_task_details_and_rejection_links(self):
        state = valid_state()
        state.update(
            status="completed",
            finished_at="2026-12-30T12:05:00Z",
            updated_at="2026-12-30T12:05:00Z",
            exit_code=0,
            current_task_id=None,
        )
        task = state["tasks"]["T019"]
        task.update(status="approved", last_commit="b" * 40)
        task["history"].append(
            {
                "timestamp": "2026-12-30T12:04:00Z",
                "event": "approved",
                "verdict": "approved",
                "reason": "All gates passed",
            }
        )
        rejected = [rejected_entry("T020")]
        original_replace = state_store.os.replace

        with patch.object(state_store.os, "replace", wraps=original_replace) as replace:
            path = write_report(self.root / "RUN_REPORT.md", state, rejected)

        self.assertEqual(path, self.root / "RUN_REPORT.md")
        replace.assert_called_once()
        text = path.read_text(encoding="utf-8")
        for expected in (
            "# Run Report",
            state["run_id"],
            "**Mode:** run",
            "**Status:** completed",
            "**Started:** 2026-12-30T12:00:00Z",
            "**Finished:** 2026-12-30T12:05:00Z",
            "**Exit code:** 0",
            "## Summary",
            "| Processed | Approved | Rejected | Final rejected | Failed | Remaining |",
            "## Tasks",
            "| ID | Status | Again | Denied | Commit | Last reason |",
            "T019",
            "b" * 40,
            "All gates passed",
            "## Rejections",
            "rejected.json",
            "T020",
            "gate_failed",
            "2026-12-30T12:01:00Z",
            "**Stop file:**",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_report_covers_stopped_failed_and_remaining_tasks_without_secret_leaks(self):
        secret = "token-value-that-must-never-be-written"
        for status in ("stopped", "failed"):
            with self.subTest(status=status):
                state = valid_state()
                state.update(
                    run_id=f"20261230-120000-{status}",
                    status=status,
                    finished_at="2026-12-30T12:06:00Z",
                    exit_code=0 if status == "stopped" else 4,
                    error=f"{status}: {secret}",
                )
                task = state["tasks"]["T019"]
                task["status"] = status
                task["history"][0]["reason"] = f"Last reason: {secret}"
                path = self.root / f"RUN_REPORT-{status}.md"

                write_report(path, state, [])

                text = path.read_text(encoding="utf-8")
                self.assertIn(f"**Status:** {status}", text)
                self.assertIn(f"## Error / stop reason\n\n{status}:", text)
                self.assertIn("| 1 | 0 | 0 | 0 |", text)
                self.assertIn("No rejection entries.", text)
                self.assertNotIn(secret, text)

    def test_report_validates_inputs_and_preserves_existing_report_on_error(self):
        path = self.root / "RUN_REPORT.md"
        path.write_text("preserve this report\n", encoding="utf-8")
        invalid = valid_state()
        invalid["status"] = "invalid"

        with self.assertRaises(SchemaError):
            write_report(path, invalid, [])
        with self.assertRaises(SchemaError):
            write_report(path, valid_state(), [{"invalid": True}])

        self.assertEqual(path.read_text(encoding="utf-8"), "preserve this report\n")
        self.assertEqual(list(self.root.glob(".*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
