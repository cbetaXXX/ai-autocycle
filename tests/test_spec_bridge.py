"""Tests for tasks.md and constitution.md integration."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401

from orchestrator.spec_bridge import (
    Task,
    build_constitution_digest,
    mark_task_done,
    parse_tasks,
)


class SpecBridgeTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_dir.cleanup)
        self.root = Path(self.temporary_dir.name)

    def write_text(self, name, content, *, newline=""):
        path = self.root / name
        with path.open("w", encoding="utf-8", newline=newline) as stream:
            stream.write(content)
        return path


class ParseTasksTests(SpecBridgeTestCase):
    def test_parses_tasks_in_file_order_with_ids_positions_and_titles(self):
        path = self.write_text(
            "tasks.md",
            "# Tasks\n"
            "- [ ] T010 [P] First task\n"
            "  - [x] Completed without ID\n"
            "not a checkbox\n"
            "- [ ] Unlabelled task\n"
            "- [X] Ignored uppercase marker\n"
            "- [ ] T1000 Final task",
        )

        self.assertEqual(
            parse_tasks(path),
            [
                Task("T010", 1, 2, "T010 [P] First task", False),
                Task("task-3", 2, 3, "Completed without ID", True),
                Task("task-5", 4, 5, "Unlabelled task", False),
                Task("T1000", 6, 7, "T1000 Final task", False),
            ],
        )

    def test_empty_file_returns_no_tasks(self):
        path = self.write_text("tasks.md", "")
        self.assertEqual(parse_tasks(path), [])

    def test_missing_file_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            parse_tasks(self.root / "missing.md")

    def test_rejects_duplicate_task_ids(self):
        path = self.write_text(
            "tasks.md",
            "- [ ] T001 First task\n- [x] T002 Done\n- [ ] T001 Duplicate\n",
        )

        with self.assertRaisesRegex(ValueError, r"Duplicate task ID.*T001"):
            parse_tasks(path)

    def test_rejects_empty_and_whitespace_only_titles(self):
        for content in ("- [ ]\n", "- [ ]   \n", "- [x]\t\n"):
            with self.subTest(content=content):
                path = self.write_text("tasks.md", content)
                with self.assertRaisesRegex(ValueError, r"title is empty.*line 1"):
                    parse_tasks(path)


class MarkTaskDoneTests(SpecBridgeTestCase):
    def test_changes_only_target_marker_and_preserves_lf(self):
        path = self.write_text(
            "tasks.md",
            "# Header\n- [ ] T001 First\n- [ ] T002 Вторая\n- [x] T003 Done\n",
        )
        expected = (
            "# Header\n- [ ] T001 First\n- [x] T002 Вторая\n- [x] T003 Done\n"
        )

        mark_task_done(path, "T002")

        self.assertEqual(path.read_bytes(), expected.encode("utf-8"))

    def test_preserves_crlf_indentation_and_missing_final_newline(self):
        path = self.root / "tasks.md"
        original = b"# Header\r\n  - [ ] T001 First\r\n- [ ] T002 Second"
        path.write_bytes(original)

        mark_task_done(path, "T001")

        self.assertEqual(
            path.read_bytes(),
            b"# Header\r\n  - [x] T001 First\r\n- [ ] T002 Second",
        )

    def test_repeated_call_fails_without_writing(self):
        path = self.write_text("tasks.md", "- [x] T001 Done\n")
        original = path.read_bytes()

        with self.assertRaises(ValueError):
            mark_task_done(path, "T001")

        self.assertEqual(path.read_bytes(), original)

    def test_unknown_id_fails_without_writing(self):
        path = self.write_text("tasks.md", "- [ ] T001 First\n")
        original = path.read_bytes()

        with self.assertRaises(ValueError):
            mark_task_done(path, "T999")

        self.assertEqual(path.read_bytes(), original)

    def test_uses_atomic_replace_and_leaves_no_temporary_files(self):
        path = self.write_text("tasks.md", "- [ ] T001 First\n")

        with patch("orchestrator.spec_bridge.os.replace", wraps=os.replace) as replace:
            mark_task_done(path, "T001")

        replace.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [path])


class ConstitutionDigestTests(SpecBridgeTestCase):
    def test_extracts_rules_and_required_sections_without_commentary(self):
        content = """<!--
Hidden NON-NEGOTIABLE comment.
-->
# Test Constitution

## Core Principles

### I. Context

General explanatory text.
- Limit context to one repository.
- Do not modify unrelated files.
Example: excluded example text.
continued example text.
Rationale: excluded rationale text.
continued rationale text.

### II. Safety (NON-NEGOTIABLE)

- Keep every mandatory safety rule.
  This continuation is mandatory too.
- Never disclose credentials.

## Examples

### Fake rule (NON-NEGOTIABLE)
- Excluded sample rule.

## Additional Constraints

- Keep the GPL-3.0 license.
The complete constraints section is retained.

## Development Workflow

- Run the required tests.
The complete workflow section is retained.

## Governance

- Constitution changes require review.
The complete governance section is retained.
"""
        path = self.write_text("constitution.md", content)
        original = path.read_bytes()

        first = build_constitution_digest(path)
        second = build_constitution_digest(path)

        self.assertEqual(first, second)
        self.assertEqual(path.read_bytes(), original)
        for required in (
            "Limit context to one repository.",
            "Do not modify unrelated files.",
            "### II. Safety (NON-NEGOTIABLE)",
            "Keep every mandatory safety rule.",
            "This continuation is mandatory too.",
            "Never disclose credentials.",
            "## Additional Constraints",
            "Keep the GPL-3.0 license.",
            "The complete constraints section is retained.",
            "## Development Workflow",
            "Run the required tests.",
            "The complete workflow section is retained.",
            "## Governance",
            "Constitution changes require review.",
            "The complete governance section is retained.",
        ):
            with self.subTest(required=required):
                self.assertIn(required, first)
        for excluded in (
            "Hidden NON-NEGOTIABLE comment.",
            "General explanatory text.",
            "Example: excluded example text.",
            "continued example text.",
            "Rationale: excluded rationale text.",
            "continued rationale text.",
            "Excluded sample rule.",
        ):
            with self.subTest(excluded=excluded):
                self.assertNotIn(excluded, first)

    def test_missing_non_negotiable_rules_is_an_error(self):
        path = self.write_text(
            "constitution.md",
            "# Constitution\n\n## Governance\n- Review changes.\n",
        )
        original = path.read_bytes()

        with self.assertRaises(ValueError):
            build_constitution_digest(path)

        self.assertEqual(path.read_bytes(), original)

    def test_markers_inside_comments_and_examples_do_not_count(self):
        path = self.write_text(
            "constitution.md",
            "<!-- NON-NEGOTIABLE -->\n"
            "## Examples\n"
            "### Sample (NON-NEGOTIABLE)\n"
            "- Example only.\n",
        )

        with self.assertRaises(ValueError):
            build_constitution_digest(path)


if __name__ == "__main__":
    unittest.main()
