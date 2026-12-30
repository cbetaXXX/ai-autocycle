"""Tests for the read-only status command and run initialization."""

import json
import os
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import helpers
from helpers import make_git_repo, run_git

import orchestrator.cli as cli
from orchestrator.gates import GateResult
from orchestrator.runner_opencode import ProcessResult
from orchestrator.schemas import validate_state
from orchestrator.state_store import append_rejected, load_rejected, load_state, save_state


class CliTests(unittest.TestCase):
    def setUp(self):
        self.repo, cleanup = make_git_repo()
        self.repo = self.repo.resolve()
        self.addCleanup(cleanup)
        self.tasks = self.repo / "tasks.md"
        self.config = self.repo / "config.json"
        self.constitution = self.repo / ".specify/memory/constitution.md"
        self.constitution.parent.mkdir(parents=True)
        self.constitution.write_text(
            "# Constitution\n\n## Rules (NON-NEGOTIABLE)\n- MUST stay in scope.\n",
            encoding="utf-8",
        )
        self.tasks.write_text(
            "- [ ] T001 Implement first task\n"
            "- [x] T002 Already complete\n"
            "- [ ] T003 Implement second task\n",
            encoding="utf-8",
        )
        self.write_config()
        run_git(self.repo, "add", "tasks.md", "config.json", ".specify")
        run_git(self.repo, "commit", "--quiet", "-m", "Add orchestrator fixtures")
        self.initial_commits = int(run_git(self.repo, "rev-list", "--count", "HEAD").stdout)
        self.state_dir = self.repo / ".speckit-orchestrator"
    def write_config(self, **updates):
        config = {
            "models": {"router": "router-model"},
            "routes": {"executor": "executor-model", "reviewer": "reviewer-model"},
            "limits": {"max_again": 2, "max_denied": 3},
            "timeout_seconds": 120,
        }
        config.update(updates)
        self.config.write_text(json.dumps(config), encoding="utf-8")
    def invoke(self, arguments, cwd=None):
        stdout = StringIO()
        stderr = StringIO()
        with (
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
            patch.object(cli.os, "getcwd", return_value=str(cwd or self.repo)),
        ):
            code = cli.main(arguments)
        return code, stdout.getvalue(), stderr.getvalue()
    def valid_state(self):
        return {
            "schema_version": 1,
            "run_id": "20261230-120000-test",
            "mode": "run",
            "status": "completed",
            "started_at": "2026-12-30T12:00:00Z",
            "updated_at": "2026-12-30T12:01:00Z",
            "finished_at": "2026-12-30T12:01:00Z",
            "repo_root": str(self.repo),
            "worktree_path": str(self.repo / "worktree"),
            "branch": "speckit-orchestrator/test",
            "tasks_path": str(self.tasks),
            "config_path": str(self.config),
            "constitution_path": str(self.constitution),
            "stop_file": str(self.repo / "STOP"),
            "run_options": {
                "max_tasks": 2,
                "timeout_seconds": 120,
                "max_again": 2,
                "max_denied": 3,
            },
            "current_task_id": "T001",
            "exit_code": 1,
            "error": "denied: gate_failed",
            "tasks": {
                "T001": {
                    "task_id": "T001",
                    "line_number": 1,
                    "title": "Implement first task",
                    "status": "final_rejected",
                    "again_count": 2,
                    "denied_count": 3,
                    "max_again": 2,
                    "max_denied": 3,
                    "baseline_commit": "a" * 40,
                    "last_commit": None,
                    "history": [],
                }
            },
        }
    def run_arguments(self, *extra):
        return [
            "run",
            "--tasks",
            str(self.tasks),
            "--config",
            str(self.config),
            "--constitution",
            str(self.constitution),
            *extra,
        ]
    def test_status_prints_human_summary_without_changing_files(self):
        self.state_dir.mkdir()
        path = self.state_dir / "state.json"
        save_state(path, self.valid_state())
        before = path.read_bytes()
        code, stdout, stderr = self.invoke(["status", "--state-dir", str(self.state_dir)])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        for expected in (
            "Run ID: 20261230-120000-test",
            "Mode: run",
            "Status: completed",
            "Current task: T001",
            "T001: final_rejected, again=2, denied=3",
            "Exit code: 1",
            "Error / stop reason: denied: gate_failed",
            f"Worktree: {self.repo / 'worktree'}",
            "Branch: speckit-orchestrator/test",
            f"Tasks: {self.tasks}",
            f"Config: {self.config}",
            f"Constitution: {self.constitution}",
            f"STOP: {self.repo / 'STOP'}",
        ):
            self.assertIn(expected, stdout)
        self.assertEqual(path.read_bytes(), before)
    def test_status_json_is_validated_state_and_does_not_write(self):
        self.state_dir.mkdir()
        path = self.state_dir / "state.json"
        state = self.valid_state()
        save_state(path, state)
        before = path.read_bytes()
        code, stdout, stderr = self.invoke(
            ["status", "--state-dir", str(self.state_dir), "--json"]
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout), state)
        self.assertEqual(path.read_bytes(), before)
    def test_status_missing_or_corrupt_state_returns_two_without_rewriting(self):
        for content in (None, "{broken", '{"schema_version": 1}'):
            with self.subTest(content=content):
                path = self.state_dir / "state.json"
                if path.exists():
                    path.unlink()
                if content is not None:
                    self.state_dir.mkdir(exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                code, stdout, stderr = self.invoke(
                    ["status", "--state-dir", str(self.state_dir)]
                )
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("status:", stderr)
                if content is None:
                    self.assertFalse(path.exists())
                else:
                    self.assertEqual(path.read_text(encoding="utf-8"), content)
    def test_parser_recognizes_all_subcommands_and_documented_flags(self):
        parser = cli.build_parser()
        run = parser.parse_args(
            self.run_arguments(
                "--state-dir",
                "state",
                "--max-tasks",
                "1",
                "--timeout",
                "30",
                "--max-again",
                "1",
                "--max-denied",
                "1",
                "--dry-run",
            )
        )
        self.assertEqual(run.command, "run")
        self.assertEqual(run.max_tasks, 1)
        self.assertEqual(run.timeout, 30)
        self.assertEqual(run.max_again, 1)
        self.assertEqual(run.max_denied, 1)
        self.assertTrue(run.dry_run)
        retry = parser.parse_args(
            [
                "retry-rejected",
                "--tasks",
                "tasks.md",
                "--config",
                "config.json",
                "--constitution",
                "constitution.md",
                "--state-dir",
                "state",
                "--task",
                "T001",
                "--task",
                "T003",
                "--max-tasks",
                "2",
                "--timeout",
                "40",
                "--max-again",
                "1",
                "--max-denied",
                "2",
                "--dry-run",
            ]
        )
        self.assertEqual(retry.command, "retry-rejected")
        self.assertEqual(retry.task, ["T001", "T003"])
    def test_dry_run_selects_unchecked_tasks_with_limit_and_has_no_side_effects(self):
        before = {
            path.relative_to(self.repo).as_posix(): path.read_bytes()
            for path in self.repo.rglob("*")
            if path.is_file() and ".git" not in path.parts
        }
        head = run_git(self.repo, "rev-parse", "HEAD").stdout.strip()
        with patch.object(cli, "create_worktree") as create, patch.object(
            cli, "run_opencode"
        ) as opencode:
            code, stdout, stderr = self.invoke(
                self.run_arguments("--dry-run", "--max-tasks", "1")
            )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Selected tasks (1):", stdout)
        self.assertIn("T001", stdout)
        self.assertNotIn("T003", stdout)
        create.assert_not_called()
        opencode.assert_not_called()
        self.assertFalse(self.state_dir.exists())
        self.assertEqual(run_git(self.repo, "rev-parse", "HEAD").stdout.strip(), head)
        after = {
            path.relative_to(self.repo).as_posix(): path.read_bytes()
            for path in self.repo.rglob("*")
            if path.is_file() and ".git" not in path.parts
        }
        self.assertEqual(after, before)
    def test_dry_run_without_tasks_and_cli_limit_overrides(self):
        self.tasks.write_text("- [x] T001 Done\n", encoding="utf-8")
        code, stdout, stderr = self.invoke(
            self.run_arguments(
                "--dry-run", "--max-again", "4", "--max-denied", "5", "--timeout", "7"
            )
        )
        self.assertEqual(code, 0, stderr)
        self.assertIn("No unchecked tasks selected.", stdout)
        self.assertFalse(self.state_dir.exists())
    def test_run_and_status_from_subdirectory_use_repository_paths(self):
        subdirectory = self.repo / "nested" / "deeper"
        subdirectory.mkdir(parents=True)
        original_head = run_git(self.repo, "rev-parse", "HEAD").stdout.strip()
        with patch.object(cli, "_execute_run", return_value=0):
            code, stdout, stderr = self.invoke(
                self.run_arguments(
                    "--max-tasks", "1", "--max-again", "4", "--max-denied", "5", "--timeout", "9"
                ),
                cwd=subdirectory,
            )
        self.assertEqual(code, 0, stderr)
        self.assertIn("Initialized run", stdout)
        state = load_state(self.state_dir / "state.json")
        validate_state(state)
        self.assertEqual(state["status"], "running")
        self.assertEqual(state["mode"], "run")
        self.assertEqual(state["repo_root"], str(self.repo.resolve()))
        self.assertEqual(state["stop_file"], str((self.repo / "STOP").resolve()))
        self.assertEqual(
            state["run_options"],
            {"max_tasks": 1, "timeout_seconds": 9, "max_again": 4, "max_denied": 5},
        )
        self.assertEqual(state["current_task_id"], "T001")
        self.assertEqual(state["tasks"]["T001"]["status"], "pending")
        self.assertIsNone(state["tasks"]["T001"]["baseline_commit"])
        worktree = Path(state["worktree_path"])
        self.addCleanup(lambda: run_git(self.repo, "worktree", "remove", "--force", str(worktree), check=False))
        self.assertEqual(run_git(worktree, "rev-parse", "HEAD").stdout.strip(), original_head)
        self.assertEqual(state["branch"], f"speckit-orchestrator/{state['run_id']}")
        self.assertEqual(run_git(self.repo, "rev-parse", "HEAD").stdout.strip(), original_head)
        self.assertNotIn("T003", state["tasks"])
        self.assertFalse((self.state_dir / "rejected.json").exists())
        self.assertFalse((self.state_dir / "RUN_REPORT.md").exists())
        status_code, status_stdout, status_stderr = self.invoke(["status"], cwd=subdirectory)
        self.assertEqual((status_code, status_stderr), (0, ""))
        self.assertIn(f"Run ID: {state['run_id']}", status_stdout)
        self.assertFalse((subdirectory / ".speckit-orchestrator").exists())
    def test_run_custom_worktree_settings_are_applied(self):
        self.write_config(
            worktree={"base_ref": "HEAD", "path": "custom-worktree", "branch": "custom-branch"}
        )
        with patch.object(cli, "_execute_run", return_value=0):
            code, stdout, stderr = self.invoke(self.run_arguments())
        self.assertEqual(code, 0, stderr)
        state = load_state(self.state_dir / "state.json")
        self.assertEqual(state["branch"], "custom-branch")
        self.assertEqual(Path(state["worktree_path"]), (self.repo / "custom-worktree").resolve())
        self.addCleanup(
            lambda: run_git(
                self.repo, "worktree", "remove", "--force", state["worktree_path"], check=False
            )
        )
    def test_run_validates_all_inputs_before_changes(self):
        cases = []
        original_tasks = self.tasks.read_text(encoding="utf-8")
        original_config = self.config.read_text(encoding="utf-8")
        original_constitution = self.constitution.read_text(encoding="utf-8")
        self.tasks.write_text(original_tasks, encoding="utf-8")
        cases.append((self.run_arguments("--max-tasks", "0"), "--max-tasks"))
        cases.append((self.run_arguments("--timeout", "0"), "--timeout"))
        cases.append((self.run_arguments("--max-again", "0"), "--max-again"))
        cases.append((self.run_arguments("--max-denied", "0"), "--max-denied"))
        cases.append((self.run_arguments("--tasks", str(self.repo / "missing.md")), "tasks"))
        for arguments, expected in cases:
            with self.subTest(expected=expected):
                code, stdout, stderr = self.invoke(arguments)
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("run:", stderr)
                self.assertIn(expected, stderr)
                self.assertFalse(self.state_dir.exists())
        self.write_config(limits={"max_again": 0, "max_denied": 3})
        code, _, stderr = self.invoke(self.run_arguments())
        self.assertEqual(code, 2)
        self.assertIn("limits.max_again", stderr)
        self.config.write_text("{broken", encoding="utf-8")
        code, _, _ = self.invoke(self.run_arguments())
        self.assertEqual(code, 2)
        self.config.write_text(original_config, encoding="utf-8")
        self.constitution.write_text("No mandatory rules.\n", encoding="utf-8")
        code, _, _ = self.invoke(self.run_arguments())
        self.assertEqual(code, 2)
        self.constitution.write_text(original_constitution, encoding="utf-8")
        self.tasks.write_text(original_tasks, encoding="utf-8")
        self.assertFalse(self.state_dir.exists())
    def test_run_validates_existing_state_and_rejected_without_overwriting(self):
        self.state_dir.mkdir()
        for name, content in (("state.json", "{broken"), ("rejected.json", "[{broken")):
            with self.subTest(name=name):
                path = self.state_dir / name
                path.write_text(content, encoding="utf-8")
                code, stdout, stderr = self.invoke(self.run_arguments())
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn(name, stderr)
                self.assertEqual(path.read_text(encoding="utf-8"), content)
                self.assertFalse((self.state_dir / "RUN_REPORT.md").exists())
                path.unlink()
    def test_run_without_unchecked_tasks_returns_zero_without_worktree(self):
        self.tasks.write_text("- [x] T001 Done\n", encoding="utf-8")
        with patch.object(cli, "create_worktree") as create, patch.object(cli, "run_opencode") as opencode:
            code, stdout, stderr = self.invoke(self.run_arguments())
        self.assertEqual(code, 0, stderr)
        self.assertIn("No unchecked tasks selected.", stdout)
        self.assertEqual((create.call_count, opencode.call_count), (0, 0))
        state = load_state(self.state_dir / "state.json")
        self.assertEqual((state["status"], state["exit_code"], state["tasks"]), ("completed", 0, {}))
        self.assertFalse(Path(state["worktree_path"]).exists())
        report = (self.state_dir / "RUN_REPORT.md").read_text(encoding="utf-8")
        for expected in ("**Status:** completed", "No tasks selected."):
            self.assertIn(expected, report)
    def test_main_rejects_unknown_invocation(self):
        with self.assertRaises(SystemExit) as caught:
            self.invoke(["unknown"])
        self.assertEqual(caught.exception.code, 2)


class TaskFlowTests(unittest.TestCase):
    """Integration tests for task transitions with OpenCode and gates mocked."""

    FULL_CONSTITUTION = "Example: this rationale must never reach a role prompt.\n"
    def setUp(self):
        CliTests.setUp(self)
        self.tasks.write_text("- [ ] T001 Implement first task\n- [x] T002 Already complete\n", encoding="utf-8")
        run_git(self.repo, "add", "tasks.md")
        run_git(self.repo, "commit", "--quiet", "-m", "Use one pending flow task")
        self.initial_commits += 1
        self.constitution.write_text(
            "# Constitution\n\n## Rules (NON-NEGOTIABLE)\n- MUST stay in scope.\n- MUST preserve limits.\n\n"
            + self.FULL_CONSTITUTION, encoding="utf-8"
        )
        self.state = None
        self.worktree = None
        self.prompts = []
        self.addCleanup(self.remove_worktree)
    def write_config(self, **updates): CliTests.write_config(self, **updates)
    def invoke(self, arguments, cwd=None): return CliTests.invoke(self, arguments, cwd)
    def run_arguments(self, *extra): return CliTests.run_arguments(self, *extra)
    def remove_worktree(self):
        if self.worktree is not None and self.repo.exists():
            run_git(self.repo, "worktree", "remove", "--force", str(self.worktree), check=False)

    @staticmethod
    def response(text, **updates):
        values = dict(stdout=text, stderr="", returncode=0, duration=0.01)
        values.update(updates)
        return ProcessResult(**values)

    @staticmethod
    def router(**updates):
        decision = {
            "executor": "executor", "reviewer": "reviewer",
            "gate": [[os.environ.get("PYTHON", "python"), "-c", "pass"]],
            "scope_files": ["src/**", "tests/**"], "max_again": 2, "max_denied": 2,
        }
        decision.update(updates)
        return json.dumps(decision)

    @staticmethod
    def review(verdict="approved", reason="looks good", fix_prompt=""):
        return json.dumps({"verdict": verdict, "fix_prompt": fix_prompt, "reason": reason})
    def opencode_response(self, binary, model, prompt, cwd, timeout, env=None):
        self.prompts.append((model, prompt, Path(cwd), timeout))
        if "router" in model:
            return self.response(self.router())
        if "executor" in model:
            target = Path(cwd) / "src"
            target.mkdir(exist_ok=True)
            (target / "implementation.py").write_text(f"VALUE = {len(self.prompts)}\n", encoding="utf-8")
            return self.response("implemented")
        return self.response(self.review())
    def start_flow(self, *extra, gate=None, opencode=None, arguments=None, cwd=None):
        self.opencode = opencode or self.opencode_response
        self.gates = gate or (lambda *args, **kwargs: GateResult(True, None, "gates: pass\n"))
        with (
            patch.object(cli, "run_opencode", side_effect=self.opencode) as runner,
            patch.object(cli, "run_gates", side_effect=self.gates) as gates,
        ):
            code, stdout, stderr = self.invoke(arguments or self.run_arguments(*extra), cwd=cwd)
        state_path = self.state_dir / "state.json"
        self.state = load_state(state_path) if state_path.exists() else None
        self.worktree = Path(self.state["worktree_path"]) if self.state else None
        return code, stdout, stderr, runner, gates
    def commit_count(self):
        return int(run_git(self.worktree, "rev-list", "--count", "HEAD").stdout)
    def assert_no_task_commit(self):
        self.assertEqual(self.commit_count(), self.initial_commits)
        self.assertIn("- [ ] T001", (self.worktree / "tasks.md").read_text(encoding="utf-8"))
    def assert_compact_prompts(self):
        self.assertTrue(self.prompts)
        for _, prompt, _, _ in self.prompts:
            self.assertIn("NON-NEGOTIABLE", prompt)
            self.assertIn("MUST stay in scope", prompt)
            self.assertNotIn(self.FULL_CONSTITUTION.strip(), prompt)
    def isolated_case(self):
        case = TaskFlowTests(methodName=self._testMethodName)
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case
    def task(self, status, again=0, denied=0):
        task = self.state["tasks"]["T001"]
        self.assertEqual((task["status"], task["again_count"], task["denied_count"]), (status, again, denied))
        return task
    def load_flow_state(self):
        self.state = load_state(self.state_dir / "state.json")
        self.worktree = Path(self.state["worktree_path"])
    def rejection(self, reason):
        entry = load_rejected(self.state_dir / "rejected.json")[0]
        self.assertEqual((entry["reason"], bool(entry["gate_log"]), bool(entry["last_prompt"])), (reason, True, True))
        return entry
    def test_t024_approved_commits_task_and_tasks_mark_then_processes_next(self):
        code, _, stderr, runner, gates = self.start_flow()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(runner.call_count, 3)
        gates.assert_called_once()
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("completed", 0))
        task = self.task("approved")
        self.assertEqual(task["last_commit"], run_git(self.worktree, "rev-parse", "HEAD").stdout.strip())
        self.assertEqual(task["history"][-1]["verdict"], "approved")
        self.assertEqual(self.commit_count(), self.initial_commits + 1)
        self.assertIn("- [x] T001", (self.worktree / "tasks.md").read_text(encoding="utf-8"))
        self.assertIn("- [x] T002", (self.worktree / "tasks.md").read_text(encoding="utf-8"))
        committed = run_git(self.worktree, "show", "--pretty=", "--name-only", "HEAD").stdout
        self.assertIn("src/implementation.py", committed)
        self.assertIn("tasks.md", committed)
        for forbidden in ("state.json", "rejected.json", "RUN_REPORT.md", ".speckit-orchestrator"):
            self.assertNotIn(forbidden, committed)
        self.assertTrue((self.state_dir / "RUN_REPORT.md").is_file())
        self.assertNotIn("T002", self.state["tasks"])
        self.assert_compact_prompts()
    def test_t024_real_argv_gate_approves_and_commits(self):
        with patch.object(cli, "run_opencode", side_effect=self.opencode_response):
            code, _, stderr = self.invoke(self.run_arguments())
        self.load_flow_state()
        self.assertEqual(code, 0, stderr)
        self.task("approved")
        self.assertEqual(self.commit_count(), self.initial_commits + 1)
    def test_t024_invalid_router_is_retried_three_times_without_executor(self):
        def invalid_router(binary, model, prompt, cwd, timeout, env=None):
            self.prompts.append((model, prompt, Path(cwd), timeout))
            invalid = {**json.loads(self.router()), "gate": "python -c pass"}
            return self.response(json.dumps(invalid))
        code, _, _, runner, _ = self.start_flow(opencode=invalid_router)
        self.assertEqual((code, runner.call_count), (3, 3))
        self.assertTrue(all("router" in model for model, _, _, _ in self.prompts))
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("failed", 3))
        self.assertIn("router_invalid_json", self.state["error"])
        self.task("failed")
        self.assert_no_task_commit()
        self.assertFalse((self.state_dir / "rejected.json").exists())
        self.assert_compact_prompts()
    def test_t024_t028_cli_limit_overrides_bound_router_in_run_and_retry(self):
        for retry in (False, True):
            for lower in (True, False):
                with self.subTest(retry=retry, lower=lower):
                    case = self.isolated_case()
                    if retry:
                        case.state_dir.mkdir()
                        append_rejected(case.state_dir / "rejected.json", case.rejected_entry())
                    decision = case.router(max_again=2 if lower else 3)
                    def opencode(binary, model, prompt, cwd, timeout, env=None):
                        result = case.opencode_response(binary, model, prompt, cwd, timeout, env)
                        return case.response(decision) if "router" in model else result
                    factory = case.retry_arguments if retry else case.run_arguments
                    code, _, _, _, _ = case.start_flow(
                        opencode=opencode, arguments=factory("--max-again", "1" if lower else "4")
                    )
                    if lower:
                        self.assertEqual(code, 3)
                        self.assertIn("router_invalid_json", case.state["error"])
                        self.assertTrue((case.state_dir / "RUN_REPORT.md").is_file())
                        case.task("failed")
                        case.assert_no_task_commit()
                    else:
                        self.assertEqual(code, 0, case.state["error"])
                        self.assertEqual(case.task("approved")["max_again"], 3)
    def test_t025_again_reuses_worktree_and_fix_prompt_then_approves(self):
        reviews = iter([self.review("again", "needs correction", "Fix implementation precisely"), self.review()])
        def flow(binary, model, prompt, cwd, timeout, env=None):
            result = self.opencode_response(binary, model, prompt, cwd, timeout, env)
            if "reviewer" in model:
                result = self.response(next(reviews))
            return result
        code, _, stderr, _, _ = self.start_flow(opencode=flow)
        self.assertEqual(code, 0, self.state["error"])
        task = self.task("approved", again=1)
        self.assertEqual(task["history"][-2]["event"], "again")
        executor_prompts = [p for m, p, _, _ in self.prompts if "executor" in m]
        self.assertEqual(len(executor_prompts), 2)
        self.assertIn("Fix implementation precisely", executor_prompts[1])
        self.assertEqual(len({cwd for _, _, cwd, _ in self.prompts}), 1)
        self.assertEqual(self.commit_count(), self.initial_commits + 1)
        self.assert_compact_prompts()
    def test_t025_again_at_boundary_becomes_denied_and_rolls_back(self):
        self.write_config(limits={"max_again": 1, "max_denied": 1})
        def repeated_again(binary, model, prompt, cwd, timeout, env=None):
            result = self.opencode_response(binary, model, prompt, cwd, timeout, env)
            if "reviewer" in model:
                result = self.response(self.review("again", "repeat", "fix it"))
            if "router" in model:
                result = self.response(self.router(max_again=1, max_denied=1))
            return result
        code, _, _, runner, _ = self.start_flow(opencode=repeated_again)
        self.assertEqual((code, runner.call_count), (1, 5))
        task = self.task("final_rejected", again=1, denied=1)
        self.assertEqual(task["history"][-2]["event"], "max_again_exhausted")
        self.assert_no_task_commit()
        rejected = load_rejected(self.state_dir / "rejected.json")
        self.assertEqual(len(rejected), 1)
        self.assertEqual((rejected[0]["reason"], rejected[0]["verdict"]), ("max_again_exhausted", "denied"))
        self.assertIn("diff --git", rejected[0]["diff"])
        self.assertTrue(rejected[0]["gate_log"] and rejected[0]["last_prompt"])
        self.assert_compact_prompts()
    def test_t026_denied_reaches_max_denied_without_returning_router(self):
        self.write_config(limits={"max_again": 2, "max_denied": 1})
        def denied(binary, model, prompt, cwd, timeout, env=None):
            result = self.opencode_response(binary, model, prompt, cwd, timeout, env)
            if "router" in model:
                result = self.response(self.router(max_denied=1))
            if "reviewer" in model:
                result = self.response(self.review("denied", "unsafe result"))
            return result
        code, _, _, runner, _ = self.start_flow(opencode=denied)
        self.assertEqual((code, runner.call_count), (1, 3))
        self.task("final_rejected", denied=1)
        self.assert_no_task_commit()
        entry = self.rejection("unsafe result")
        self.assertIn("src/implementation.py", entry["diff"])
    def test_t026_denied_below_limit_returns_reason_to_router_and_recovers(self):
        outcomes = iter([self.review("denied", "wrong approach"), self.review()])
        routers = []
        def flow(binary, model, prompt, cwd, timeout, env=None):
            result = self.opencode_response(binary, model, prompt, cwd, timeout, env)
            if "router" in model:
                routers.append(prompt)
            if "reviewer" in model:
                result = self.response(next(outcomes))
            return result
        code, _, stderr, runner, _ = self.start_flow(opencode=flow)
        self.assertEqual((code, runner.call_count), (1, 6), stderr)
        self.assertEqual(len(routers), 2)
        self.assertIn("wrong approach", routers[1])
        self.task("approved", denied=1)
        self.assertEqual(self.commit_count(), self.initial_commits + 1)
        self.assertEqual(len(load_rejected(self.state_dir / "rejected.json")), 1)
    def test_t026_each_gate_rejection_rolls_back_and_records_evidence(self):
        token = "ghp_" + "A" * 20
        reasons = ["scope_violation", "gate_failed", "gate_timeout", "unapproved_dependency", "audio_domain_violation", "secret_detected"]
        for reason in reasons:
            with self.subTest(reason=reason):
                case = self.isolated_case()
                case.write_config(limits={"max_again": 2, "max_denied": 1})
                gate = lambda *args, _reason=reason, **kwargs: GateResult(
                    False, _reason, f"{_reason}: gate evidence {token}\n"
                )
                def opencode(binary, model, prompt, cwd, timeout, env=None):
                    result = case.opencode_response(binary, model, prompt, cwd, timeout, env)
                    if "router" in model:
                        result = case.response(case.router(max_denied=1))
                    if "executor" in model and reason == "secret_detected":
                        (Path(cwd) / "src/implementation.py").write_text(f'api_key = "{token}"\n', encoding="utf-8")
                    return result
                code, _, _, _, _ = case.start_flow(gate=gate, opencode=opencode)
                self.assertEqual(code, 1, case.state["error"])
                self.assertEqual(case.state["status"], "completed")
                self.assertEqual(case.state["tasks"]["T001"]["status"], "final_rejected")
                case.assert_no_task_commit()
                entry = case.rejection(reason)
                self.assertIn("gate evidence", entry["gate_log"])
                if reason == "secret_detected":
                    self.assertNotIn(token, (case.state_dir / "rejected.json").read_text(encoding="utf-8"))
    def test_t026_invalid_review_is_not_retried(self):
        invalid_reviews = [
            '{"status": "approved", "fix_prompt": "", "reason": "wrong field"}',
            '{"fix_prompt": "", "reason": "missing verdict"}', "not json",
        ]
        for invalid in invalid_reviews:
            with self.subTest(invalid=invalid):
                case = self.isolated_case()
                case.write_config(limits={"max_again": 2, "max_denied": 1})
                reviewers = []
                def flow(binary, model, prompt, cwd, timeout, env=None):
                    result = case.opencode_response(binary, model, prompt, cwd, timeout, env)
                    if "router" in model:
                        result = case.response(case.router(max_denied=1))
                    if "reviewer" in model:
                        reviewers.append(prompt)
                        result = case.response(invalid)
                    return result
                code, _, _, _, _ = case.start_flow(opencode=flow)
                self.assertEqual(code, 1, case.state["error"])
                self.assertEqual(len(reviewers), 1)
                case.rejection("invalid_review")
                self.assertEqual(case.state["tasks"]["T001"]["denied_count"], 1)
                case.assert_no_task_commit()
    def test_t027_stop_before_task_writes_stopped_report_and_preserves_stop(self):
        (self.repo / "STOP").write_text("stop\n", encoding="utf-8")
        code, _, _, runner, _ = self.start_flow()
        self.assertEqual(code, 0)
        runner.assert_not_called()
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("stopped", 0))
        self.task("stopped")
        self.assertTrue((self.repo / "STOP").exists())
        self.assert_no_task_commit()
        self.assertIn("stopped", (self.state_dir / "RUN_REPORT.md").read_text(encoding="utf-8").lower())
    def test_t027_stop_checkpoints_cover_subdirectory_and_prevent_commit(self):
        subdirectory = self.repo / "nested"
        subdirectory.mkdir()
        def stop_at_reviewer(binary, model, prompt, cwd, timeout, env=None):
            result = self.opencode_response(binary, model, prompt, cwd, timeout, env)
            if "reviewer" in model:
                (self.repo / "STOP").write_text("stop\n", encoding="utf-8")
            return result
        code, _, _, runner, _ = self.start_flow(
            opencode=stop_at_reviewer, arguments=[*self.run_arguments(), "--max-tasks", "1"], cwd=subdirectory
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.state["status"], "stopped")
        self.assertEqual(self.state["stop_file"], str((self.repo / "STOP").resolve()))
        self.assertEqual(runner.call_count, 3)
        self.task("stopped")
        self.assert_no_task_commit()
        self.assertTrue((self.repo / "STOP").exists())
    def test_t027_infrastructure_failures_after_three_attempts_return_three(self):
        failures = [
            self.response("", stderr="429 rate limit", returncode=429, error="rate_limited"),
            self.response("", returncode=-1, timed_out=True, error="timeout"),
            self.response("", stderr="crash", returncode=7, error="opencode_crash"),
        ]
        for failure in failures:
            with self.subTest(error=failure.error):
                case = self.isolated_case()
                code, _, _, runner, _ = case.start_flow(opencode=lambda *args, **kwargs: failure)
                self.assertEqual((code, runner.call_count), (3, 1))
                self.assertEqual((case.state["status"], case.state["exit_code"]), ("failed", 3))
                self.assertIn(failure.error, case.state["error"])
                case.task("failed")
                self.assertFalse((case.state_dir / "rejected.json").exists())
                case.assert_no_task_commit()
    def test_t027_commit_failure_is_infrastructure_error_and_rolls_back(self):
        with (
            patch.object(cli, "run_opencode", side_effect=self.opencode_response),
            patch.object(cli, "commit_task", side_effect=RuntimeError("commit failed")),
        ):
            code, _, _ = self.invoke(self.run_arguments())
        self.load_flow_state()
        self.assertEqual(code, 3)
        self.assertIn("commit_error", self.state["error"])
        self.assertFalse((self.state_dir / "rejected.json").exists())
        self.assert_no_task_commit()
    def test_t027_internal_exception_rolls_back_and_returns_four(self):
        code, _, _, _, _ = self.start_flow(gate=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("internal boom")))
        self.assertEqual(code, 4)
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("failed", 4))
        self.assertIn("internal boom", self.state["error"])
        self.assertIn("Traceback", self.state["error"])
        self.assertFalse((self.state_dir / "rejected.json").exists())
        self.assert_no_task_commit()
        self.assertTrue((self.state_dir / "RUN_REPORT.md").is_file())
        case = self.isolated_case()
        case.write_config(limits={"max_again": 2, "max_denied": 1})
        def opencode(binary, model, prompt, cwd, timeout, env=None):
            result = case.opencode_response(binary, model, prompt, cwd, timeout, env)
            if "router" in model:
                return case.response(case.router(max_denied=1))
            if "reviewer" in model:
                return case.response(case.review("denied", "reject"))
            return result
        with patch.object(cli, "append_rejected", side_effect=RuntimeError("evidence write failed")):
            code, _, _, _, _ = case.start_flow(opencode=opencode)
        self.assertEqual(code, 4)
        case.assert_no_task_commit()
        self.assertFalse((case.worktree / "src/implementation.py").exists())
    def rejected_entry(self, task_id="T001"):
        return {
            "task_id": task_id, "verdict": "denied", "reason": "gate_failed",
            "again_count": 1, "denied_count": 1, "timestamp": "2026-12-30T12:00:00Z",
            "diff": "diff --git a/src/x.py b/src/x.py\n", "gate_log": "failed gate",
            "last_prompt": "last prompt",
        }
    def retry_arguments(self, *extra):
        return [
            "retry-rejected", "--tasks", str(self.tasks), "--config", str(self.config),
            "--constitution", str(self.constitution), *extra,
        ]
    def test_t028_retry_rejected_runs_unique_pending_ids_with_fresh_state(self):
        self.state_dir.mkdir()
        append_rejected(self.state_dir / "rejected.json", self.rejected_entry())
        append_rejected(self.state_dir / "rejected.json", self.rejected_entry())
        append_rejected(self.state_dir / "rejected.json", self.rejected_entry("T003"))
        previous = (self.state_dir / "rejected.json").read_bytes()
        self.tasks.write_text(self.tasks.read_text(encoding="utf-8") + "- [ ] T003 Implement second task\n", encoding="utf-8")
        run_git(self.repo, "add", "tasks.md")
        run_git(self.repo, "commit", "--quiet", "-m", "Add retry task")
        code, _, stderr, runner, _ = self.start_flow(arguments=self.retry_arguments("--max-denied", "4"))
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.state["mode"], "retry-rejected")
        self.assertEqual(set(self.state["tasks"]), {"T001", "T003"})
        for task in self.state["tasks"].values():
            self.assertEqual((task["status"], task["again_count"], task["denied_count"]), ("approved", 0, 0))
        self.assertEqual(self.state["run_options"]["max_denied"], 4)
        self.assertEqual(runner.call_count, 6)
        self.assertEqual((self.state_dir / "rejected.json").read_bytes(), previous)
        self.assertTrue((self.state_dir / "RUN_REPORT.md").is_file())
    def test_t028_retry_dry_run_and_invalid_explicit_ids_have_no_side_effects(self):
        self.state_dir.mkdir()
        append_rejected(self.state_dir / "rejected.json", self.rejected_entry())
        before = {path.name: path.read_bytes() for path in self.state_dir.iterdir()}
        code, stdout, stderr, runner, _ = self.start_flow(arguments=self.retry_arguments("--dry-run"))
        self.assertEqual(code, 0, stderr)
        self.assertIn("T001", stdout)
        runner.assert_not_called()
        self.assertFalse((self.state_dir / "state.json").exists())
        self.assertFalse((self.state_dir / "RUN_REPORT.md").exists())
        self.assertEqual((self.state_dir / "rejected.json").read_bytes(), before["rejected.json"])
        for arguments in (self.retry_arguments("--task", "MISSING"), self.retry_arguments("--task", "T002")):
            code, _, _ = self.invoke(arguments)
            self.assertEqual(code, 2)
            self.assertFalse((self.state_dir / "state.json").exists())
            self.assertEqual((self.state_dir / "rejected.json").read_bytes(), before["rejected.json"])
    def test_t028_retry_missing_queue_is_empty_and_validates_corrupt_queue(self):
        code, stdout, stderr, runner, _ = self.start_flow(arguments=self.retry_arguments())
        self.assertEqual(code, 0, stderr)
        self.assertIn("No unchecked tasks selected", stdout)
        runner.assert_not_called()
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("completed", 0))
        self.assertEqual(self.state["tasks"], {})
        self.assertFalse(Path(self.state["worktree_path"]).exists())
        report = (self.state_dir / "RUN_REPORT.md").read_text(encoding="utf-8")
        self.assertIn("**Status:** completed", report)
        self.assertIn("No tasks selected.", report)
        path = self.state_dir / "rejected.json"
        path.write_text("[{broken", encoding="utf-8")
        code, _, _ = self.invoke(self.retry_arguments())
        self.assertEqual(code, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), "[{broken")


if __name__ == "__main__":
    unittest.main()
