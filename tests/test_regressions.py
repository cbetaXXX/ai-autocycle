"""Regression checks for the remaining first-group documentation and path bugs."""

import json
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import helpers
from helpers import make_git_repo, run_git

import orchestrator.cli as cli
from orchestrator.spec_bridge import parse_tasks
from orchestrator.state_store import load_state


class FirstGroupRegressionTests(unittest.TestCase):
    def test_core_modules_meet_the_hard_limit_and_refactored_target(self):
        source = helpers.REPO_ROOT / "src" / "orchestrator"
        for path in source.glob("*.py"):
            with self.subTest(path=path.name):
                self.assertLessEqual(
                    len(path.read_text(encoding="utf-8").splitlines()), 800
                )
        for name in ("cli.py", "gates.py", "schemas.py"):
            with self.subTest(target=name):
                path = source / name
                self.assertLessEqual(
                    len(path.read_text(encoding="utf-8").splitlines()), 500
                )

    def test_project_tasks_checklist_is_complete_and_parseable(self):
        path = (
            helpers.REPO_ROOT
            / "specs"
            / "001-speckit-orchestrator"
            / "tasks.md"
        )
        tasks = parse_tasks(path)
        self.assertEqual(
            [task.id for task in tasks], [f"T{number:03d}" for number in range(1, 37)]
        )
        self.assertTrue(all(task.checked for task in tasks))

    def test_research_documents_the_implemented_default_worktree_path(self):
        research = (
            helpers.REPO_ROOT
            / "specs"
            / "001-speckit-orchestrator"
            / "research.md"
        ).read_text(encoding="utf-8")
        readme = (helpers.REPO_ROOT / "README.md").read_text(encoding="utf-8")
        expected = ".speckit-orchestrator/worktrees/<run_id>"
        self.assertIn(expected, research)
        self.assertIn(expected, readme)
        self.assertNotIn("../<repo>-orchestrator-<run_id>", research)


class AbsoluteStatePathTests(unittest.TestCase):
    def setUp(self):
        self.repo, cleanup = make_git_repo()
        self.repo = self.repo.resolve()
        self.addCleanup(cleanup)
        self.tasks = self.repo / "tasks.md"
        self.config = self.repo / "config.json"
        self.constitution = self.repo / ".specify" / "memory" / "constitution.md"
        self.tasks.write_text("- [x] T001 Already complete\n", encoding="utf-8")
        self.config.write_text(
            json.dumps(
                {
                    "models": {"router": "router-model"},
                    "routes": {
                        "executor": "executor-model",
                        "reviewer": "reviewer-model",
                    },
                    "limits": {"max_again": 2, "max_denied": 2},
                }
            ),
            encoding="utf-8",
        )
        self.constitution.parent.mkdir(parents=True)
        self.constitution.write_text(
            "# Constitution\n\n## Rules (NON-NEGOTIABLE)\n- MUST stay in scope.\n",
            encoding="utf-8",
        )
        run_git(
            self.repo,
            "add",
            "tasks.md",
            "config.json",
            ".specify",
        )
        run_git(self.repo, "commit", "--quiet", "-m", "Add path fixtures")
        self.state_dir = self.repo / ".speckit-orchestrator"

    def invoke(self, arguments):
        stdout = StringIO()
        stderr = StringIO()
        with (
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
            patch.object(cli.os, "getcwd", return_value=str(self.repo)),
        ):
            code = cli.main(arguments)
        self.assertEqual((code, stderr.getvalue()), (0, ""))
        return stdout.getvalue()

    def run_arguments(self):
        return [
            "--tasks",
            "tasks.md",
            "--config",
            "config.json",
            "--constitution",
            ".specify/memory/constitution.md",
        ]

    def test_state_report_and_status_json_share_absolute_input_paths(self):
        self.invoke(["run", *self.run_arguments()])
        state = load_state(self.state_dir / "state.json")
        expected = {
            "tasks_path": self.tasks,
            "config_path": self.config,
            "constitution_path": self.constitution,
        }
        for field, path in expected.items():
            with self.subTest(field=field):
                self.assertEqual(Path(state[field]), path)
                self.assertTrue(Path(state[field]).is_absolute())

        report = (self.state_dir / "RUN_REPORT.md").read_text(encoding="utf-8")
        for path in expected.values():
            self.assertIn(str(path), report)

        status = json.loads(self.invoke(["status", "--json"]))
        self.assertEqual(
            {field: status[field] for field in expected},
            {field: str(path) for field, path in expected.items()},
        )

    def test_legacy_blank_input_paths_remain_invalid_and_untouched(self):
        self.invoke(["run", *self.run_arguments()])
        path = self.state_dir / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        for field in ("tasks_path", "config_path", "constitution_path"):
            for blank in ("", " \t"):
                with self.subTest(field=field, blank=blank):
                    legacy = dict(state)
                    legacy[field] = blank
                    path.write_text(json.dumps(legacy), encoding="utf-8")
                    before = path.read_bytes()
                    with self.assertRaises(ValueError):
                        load_state(path)
                    self.assertEqual(path.read_bytes(), before)

    def test_legacy_relative_state_is_read_only_normalized_and_can_be_replaced(self):
        self.invoke(["run", *self.run_arguments()])
        path = self.state_dir / "state.json"
        legacy = json.loads(path.read_text(encoding="utf-8"))
        relative = {
            "tasks_path": "tasks.md",
            "config_path": "config.json",
            "constitution_path": ".specify/memory/constitution.md",
        }
        legacy.update(relative)
        path.write_text(json.dumps(legacy), encoding="utf-8")
        before = path.read_bytes()

        status = json.loads(self.invoke(["status", "--json"]))
        self.assertEqual(path.read_bytes(), before)
        for field, relative_path in relative.items():
            with self.subTest(field=field):
                expected = (self.repo / relative_path).resolve()
                self.assertEqual(Path(status[field]), expected)
                self.assertTrue(Path(status[field]).is_absolute())

        self.invoke(["run", *self.run_arguments()])
        replaced = json.loads(path.read_text(encoding="utf-8"))
        for field in relative:
            self.assertTrue(Path(replaced[field]).is_absolute())


if __name__ == "__main__":
    unittest.main()
