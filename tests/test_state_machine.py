"""Isolated unit tests for task transitions, limits, and failure handling."""

import json
import sys
import unittest
from contextlib import ExitStack
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  # installs the local src import path
from helpers import make_git_repo, run_git

import orchestrator.cli as cli
import orchestrator.runner_opencode as runner_module
from orchestrator.gates import GateResult
from orchestrator.runner_opencode import ProcessResult
from orchestrator.state_store import load_rejected, load_state


class StateMachineTests(unittest.TestCase):
    """Exercise the CLI state machine without network or real OpenCode calls."""

    FULL_CONSTITUTION = "Example: full constitution rationale must not reach prompts.\n"
    REJECTION_FIELDS = {
        "task_id", "verdict", "reason", "again_count", "denied_count",
        "timestamp", "diff", "gate_log", "last_prompt",
    }

    def setUp(self):
        self.repo, cleanup = make_git_repo()
        self.repo = self.repo.resolve()
        self.addCleanup(cleanup)
        self.tasks = self.repo / "tasks.md"
        self.config = self.repo / "config.json"
        self.constitution = self.repo / ".specify/memory/constitution.md"
        self.constitution.parent.mkdir(parents=True)
        self.constitution.write_text(
            "# Constitution\n\n## Rules (NON-NEGOTIABLE)\n"
            "- MUST stay in scope.\n- MUST preserve limits.\n\n"
            + self.FULL_CONSTITUTION,
            encoding="utf-8",
        )
        self.tasks.write_text("- [ ] T001 Implement first task\n", encoding="utf-8")
        self.write_config()
        run_git(self.repo, "add", "tasks.md", "config.json", ".specify")
        run_git(self.repo, "commit", "--quiet", "-m", "Add state machine fixtures")
        self.refresh_baseline()
        self.state_dir = self.repo / ".speckit-orchestrator"
        self.state = None
        self.worktree = None
        self.prompts = []
        self.router_limits = (2, 2)
        self.router_scope = ["src/**", "tests/**"]
        self.addCleanup(self.remove_worktree)

    def refresh_baseline(self):
        self.base_head = run_git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.base_count = int(run_git(self.repo, "rev-list", "--count", "HEAD").stdout)

    def remove_worktree(self):
        if self.worktree is not None and self.repo.exists():
            run_git(
                self.repo, "worktree", "remove", "--force", str(self.worktree), check=False
            )

    def write_config(self, **updates):
        config = {
            "models": {"router": "router-model"},
            "routes": {"executor": "executor-model", "reviewer": "reviewer-model"},
            "limits": {"max_again": 3, "max_denied": 3},
            "timeout_seconds": 30,
        }
        config.update(updates)
        self.config.write_text(json.dumps(config), encoding="utf-8")

    def reset_tasks(self, text):
        self.tasks.write_text(text, encoding="utf-8")
        run_git(self.repo, "add", "tasks.md")
        run_git(self.repo, "commit", "--quiet", "-m", "Reset state machine tasks")
        self.refresh_baseline()

    def isolated_case(self):
        case = type(self)(methodName=self._testMethodName)
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def run_arguments(self, *extra):
        return [
            "run", "--tasks", str(self.tasks), "--config", str(self.config),
            "--constitution", str(self.constitution), *extra,
        ]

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

    @staticmethod
    def response(text, **updates):
        values = dict(stdout=text, stderr="", returncode=0, duration=0.001)
        values.update(updates)
        return ProcessResult(**values)

    def router(self, max_again=None, max_denied=None, scope=None):
        again, denied = self.router_limits
        return json.dumps({
            "executor": "executor",
            "reviewer": "reviewer",
            "gate": [[sys.executable, "-c", "pass"]],
            "scope_files": scope or self.router_scope,
            "max_again": again if max_again is None else max_again,
            "max_denied": denied if max_denied is None else max_denied,
        })

    @staticmethod
    def review(verdict="approved", reason="looks good", fix_prompt=""):
        return json.dumps({"verdict": verdict, "fix_prompt": fix_prompt, "reason": reason})

    def default_opencode(self, binary, model, prompt, cwd, timeout, env=None):
        self.prompts.append((model, prompt, Path(cwd), timeout))
        if model == "router-model":
            return self.response(self.router())
        if model == "executor-model":
            target = Path(cwd) / "src"
            target.mkdir(exist_ok=True)
            count = sum(model_name == "executor-model" for model_name, *_ in self.prompts)
            (target / "implementation.py").write_text(f"VALUE = {count}\n", encoding="utf-8")
            return self.response("implemented")
        return self.response(self.review())

    def start(
        self, *extra, opencode=None, gate=None, arguments=None, cwd=None,
        real_gates=False, real_runner=False,
    ):
        self.opencode = opencode or self.default_opencode
        self.gate = gate or (lambda *args, **kwargs: GateResult(True, None, "gates: pass\n"))
        with ExitStack() as stack:
            self.runner = None if real_runner else stack.enter_context(
                patch.object(cli, "run_opencode", side_effect=self.opencode)
            )
            self.gates = None if real_gates else stack.enter_context(
                patch.object(cli, "run_gates", side_effect=self.gate)
            )
            self.create = stack.enter_context(
                patch.object(cli, "create_worktree", wraps=cli.create_worktree)
            )
            code, stdout, stderr = self.invoke(
                arguments or self.run_arguments(*extra), cwd=cwd
            )
        state_path = self.state_dir / "state.json"
        self.state = load_state(state_path) if state_path.exists() else None
        self.worktree = Path(self.state["worktree_path"]) if self.state else None
        return code, stdout, stderr

    def commit_count(self):
        return int(run_git(self.worktree, "rev-list", "--count", "HEAD").stdout)

    def task(self, task_id="T001"):
        return self.state["tasks"][task_id]

    def assert_no_task_commit(self, task_id="T001"):
        self.assertEqual(self.commit_count(), self.base_count)
        self.assertIn(
            f"- [ ] {task_id}", (self.worktree / "tasks.md").read_text(encoding="utf-8")
        )
        self.assertFalse((self.worktree / "src/implementation.py").exists())

    def assert_compact_prompts(self):
        self.assertTrue(self.prompts)
        for _, prompt, _, _ in self.prompts:
            self.assertIn("NON-NEGOTIABLE", prompt)
            self.assertIn("MUST stay in scope", prompt)
            self.assertNotIn(self.FULL_CONSTITUTION.strip(), prompt)

    def rejection(self, index=0):
        entry = load_rejected(self.state_dir / "rejected.json")[index]
        self.assertEqual(set(entry), self.REJECTION_FIELDS)
        self.assertEqual(entry["task_id"], "T001")
        self.assertEqual(entry["verdict"], "denied")
        self.assertTrue(entry["timestamp"])
        self.assertIn("diff --git", entry["diff"])
        self.assertTrue(entry["gate_log"])
        self.assertTrue(entry["last_prompt"])
        return entry

    def test_t029_approved_commits_once_marks_task_and_records_history(self):
        code, _, stderr = self.start()
        self.assertEqual(code, 0, stderr)
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("completed", 0))
        self.assertEqual(self.commit_count(), self.base_count + 1)
        task = self.task()
        self.assertEqual(
            (task["status"], task["again_count"], task["denied_count"]),
            ("approved", 0, 0),
        )
        self.assertEqual(task["last_commit"], run_git(self.worktree, "rev-parse", "HEAD").stdout.strip())
        self.assertEqual(task["history"][-1]["event"], "approved")
        self.assertEqual(task["history"][-1]["verdict"], "approved")
        self.assertIn("- [x] T001", (self.worktree / "tasks.md").read_text(encoding="utf-8"))
        committed = run_git(self.worktree, "show", "--pretty=", "--name-only", "HEAD").stdout
        self.assertIn("src/implementation.py", committed)
        self.assertIn("tasks.md", committed)
        self.assertEqual(self.create.call_count, 1)
        self.assert_compact_prompts()

    def test_t029_again_has_no_intermediate_commit_and_reuses_worktree(self):
        reviews = iter([
            self.review("again", "needs correction", "Fix implementation precisely"),
            self.review(),
        ])
        reviewer_heads = []

        def flow(binary, model, prompt, cwd, timeout, env=None):
            result = self.default_opencode(binary, model, prompt, cwd, timeout, env)
            if model == "reviewer-model":
                result = self.response(next(reviews))
                reviewer_heads.append(run_git(cwd, "rev-parse", "HEAD").stdout.strip())
            return result

        code, _, stderr = self.start(opencode=flow)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(reviewer_heads, [self.base_head, self.base_head])
        self.assertEqual(self.commit_count(), self.base_count + 1)
        task = self.task()
        self.assertEqual((task["status"], task["again_count"]), ("approved", 1))
        self.assertEqual([item["event"] for item in task["history"][-2:]], ["again", "approved"])
        executor_prompts = [p for m, p, _, _ in self.prompts if m == "executor-model"]
        self.assertEqual(len(executor_prompts), 2)
        self.assertNotIn("Fix implementation precisely", executor_prompts[0])
        self.assertIn("Fix implementation precisely", executor_prompts[1])
        self.assertEqual(len({cwd for _, _, cwd, _ in self.prompts}), 1)
        self.assertEqual(self.create.call_count, 1)
        self.assert_compact_prompts()

    def test_t030_denied_and_invalid_review_roll_back_with_complete_evidence(self):
        invalid = '{"status": "approved", "fix_prompt": "", "reason": "wrong field"}'
        for mode in ("denied", "invalid_review"):
            with self.subTest(mode=mode):
                case = self.isolated_case()
                case.router_limits = (2, 1)
                reviewer_calls = []

                def flow(binary, model, prompt, cwd, timeout, env=None, case=case, mode=mode):
                    result = case.default_opencode(binary, model, prompt, cwd, timeout, env)
                    if model == "reviewer-model":
                        reviewer_calls.append(prompt)
                        text = invalid if mode == "invalid_review" else case.review("denied", "unsafe result")
                        result = case.response(text)
                    return result

                code, _, stderr = case.start(opencode=flow)
                self.assertEqual(code, 1, stderr)
                self.assertEqual(case.state["status"], "completed")
                self.assertEqual(case.task()["status"], "final_rejected")
                self.assertEqual(case.task()["denied_count"], 1)
                self.assertEqual(len(reviewer_calls), 1)
                case.assert_no_task_commit()
                entry = case.rejection()
                self.assertEqual(entry["reason"], "invalid_review" if mode == "invalid_review" else "unsafe result")
                self.assertEqual(entry["denied_count"], 1)

    def test_t030_gate_failure_and_timeout_reject_once_without_reviewer(self):
        for reason in ("gate_failed", "gate_timeout"):
            with self.subTest(reason=reason):
                case = self.isolated_case()
                case.router_limits = (2, 1)
                gate = lambda *args, _reason=reason, **kwargs: GateResult(
                    False, _reason, f"{_reason}: captured gate evidence\n"
                )
                code, _, stderr = case.start(gate=gate)
                self.assertEqual(code, 1, stderr)
                self.assertEqual((case.state["status"], case.state["exit_code"]), ("completed", 1))
                self.assertEqual(case.task()["status"], "final_rejected")
                self.assertEqual(case.task()["denied_count"], 1)
                self.assertEqual(case.runner.call_count, 2)
                self.assertEqual(case.gates.call_count, 1)
                self.assertFalse(any(m == "reviewer-model" for m, *_ in case.prompts))
                case.assert_no_task_commit()
                entry = case.rejection()
                self.assertEqual(entry["reason"], reason)
                self.assertIn("captured gate evidence", entry["gate_log"])

    def test_t030_dependency_and_audio_gates_cover_fail_pass_and_skip(self):
        scenarios = (
            ("dependency_fail", "unapproved_dependency"),
            ("dependency_pass", None),
            ("audio_fail", "audio_domain_violation"),
            ("audio_pass", None),
            ("audio_skip", None),
        )
        for mode, expected_reason in scenarios:
            with self.subTest(mode=mode):
                case = self.isolated_case()
                if mode.startswith("dependency"):
                    case.write_config(dependencies={
                        "approved": ["demo-package"] if mode == "dependency_pass" else []
                    })
                    case.router_scope = ["src/**", "pyproject.toml"]
                else:
                    enabled = mode != "audio_skip"
                    marker = {
                        "audio_fail": "forbidden audio marker",
                        "audio_pass": "absent audio marker",
                        "audio_skip": "VALUE",
                    }[mode]
                    case.write_config(gates={"audio_domain": {"enabled": enabled, "markers": [marker]}})
                if expected_reason:
                    case.router_limits = (2, 1)

                def flow(binary, model, prompt, cwd, timeout, env=None, case=case, mode=mode):
                    result = case.default_opencode(binary, model, prompt, cwd, timeout, env)
                    if model == "executor-model":
                        if mode.startswith("dependency"):
                            (Path(cwd) / "pyproject.toml").write_text(
                                '[project]\ndependencies = ["demo-package"]\n', encoding="utf-8"
                            )
                        elif mode == "audio_fail":
                            with (Path(cwd) / "src/implementation.py").open("a", encoding="utf-8") as stream:
                                stream.write("# FORBIDDEN AUDIO MARKER\n")
                    return result

                code, _, stderr = case.start(opencode=flow, real_gates=True)
                if expected_reason:
                    self.assertEqual(code, 1, stderr)
                    self.assertEqual(case.task()["status"], "final_rejected")
                    self.assertEqual(case.task()["denied_count"], 1)
                    case.assert_no_task_commit()
                    self.assertEqual(case.rejection()["reason"], expected_reason)
                else:
                    self.assertEqual(code, 0, stderr)
                    self.assertEqual(case.task()["status"], "approved")
                    self.assertEqual(case.commit_count(), case.base_count + 1)
                    self.assertEqual(load_rejected(case.state_dir / "rejected.json"), [])
                    if mode.startswith("audio"):
                        review_prompt = next(p for m, p, *_ in case.prompts if m == "reviewer-model")
                        expected_log = "skip" if mode == "audio_skip" else "pass"
                        self.assertIn(f"audio_domain_gate: {expected_log}", review_prompt)

    def test_t031_run_options_fix_global_limits_and_reject_router_increase(self):
        for narrow in (True, False):
            with self.subTest(narrow=narrow):
                case = self.isolated_case()
                case.router_limits = (2, 2) if narrow else (4, 5)
                code, _, stderr = case.start("--max-again", "3", "--max-denied", "4")
                self.assertEqual(case.state["run_options"]["max_again"], 3)
                self.assertEqual(case.state["run_options"]["max_denied"], 4)
                if narrow:
                    self.assertEqual(code, 0, stderr)
                    self.assertEqual((case.task()["max_again"], case.task()["max_denied"]), (2, 2))
                else:
                    self.assertEqual(code, 3, stderr)
                    self.assertIn("router_invalid_json", case.state["error"])
                    self.assertEqual(case.runner.call_count, 3)
                    self.assertTrue(all(m == "router-model" for m, *_ in case.prompts))
                    self.assertIsNone(case.task()["max_again"])
                    self.assertIsNone(case.task()["max_denied"])
                    case.assert_no_task_commit()

    def test_t031_repeated_router_cannot_increase_effective_limits_or_reset_denied(self):
        routers = []

        def flow(binary, model, prompt, cwd, timeout, env=None):
            result = self.default_opencode(binary, model, prompt, cwd, timeout, env)
            if model == "router-model":
                routers.append(prompt)
                decision = self.router(1, 2) if len(routers) == 1 else self.router(2, 3)
                result = self.response(decision)
            elif model == "reviewer-model":
                result = self.response(self.review("denied", "first denial"))
            return result

        code, _, stderr = self.start(opencode=flow)
        self.assertEqual(code, 3, stderr)
        self.assertIn("router_invalid_json", self.state["error"])
        self.assertEqual(len(routers), 4)
        self.assertEqual(sum(m == "executor-model" for m, *_ in self.prompts), 1)
        task = self.task()
        self.assertEqual((task["max_again"], task["max_denied"]), (1, 2))
        self.assertEqual(task["denied_count"], 1)
        self.assertEqual(len(load_rejected(self.state_dir / "rejected.json")), 1)
        self.assertIn("first denial", routers[1])
        self.assert_no_task_commit()

    def test_t031_max_again_boundary_forces_final_denial_and_terminates(self):
        self.router_limits = (2, 1)

        def repeated_again(binary, model, prompt, cwd, timeout, env=None):
            result = self.default_opencode(binary, model, prompt, cwd, timeout, env)
            if model == "reviewer-model":
                result = self.response(self.review("again", "repeat", "fix it"))
            return result

        code, _, stderr = self.start(opencode=repeated_again)
        self.assertEqual(code, 1, stderr)
        self.assertEqual(self.runner.call_count, 7)
        task = self.task()
        self.assertEqual(
            (task["status"], task["again_count"], task["denied_count"]),
            ("final_rejected", 2, 1),
        )
        self.assertEqual(sum(item["event"] == "again" for item in task["history"]), 2)
        self.assertEqual(task["history"][-2]["event"], "max_again_exhausted")
        entry = self.rejection()
        self.assertEqual((entry["reason"], entry["again_count"]), ("max_again_exhausted", 2))
        self.assert_no_task_commit()

    def test_t031_max_denied_is_cumulative_and_final_task_never_returns_to_router(self):
        self.router_limits = (1, 2)

        def repeated_denied(binary, model, prompt, cwd, timeout, env=None):
            result = self.default_opencode(binary, model, prompt, cwd, timeout, env)
            if model == "reviewer-model":
                result = self.response(self.review("denied", "unsafe result"))
            return result

        code, _, stderr = self.start(opencode=repeated_denied)
        self.assertEqual(code, 1, stderr)
        self.assertEqual(self.runner.call_count, 6)
        self.assertEqual(sum(m == "router-model" for m, *_ in self.prompts), 2)
        task = self.task()
        self.assertEqual((task["status"], task["denied_count"]), ("final_rejected", 2))
        self.assertEqual((task["max_again"], task["max_denied"]), (1, 2))
        self.assertEqual(task["history"][-1]["event"], "max_denied_reached")
        entries = load_rejected(self.state_dir / "rejected.json")
        self.assertEqual([entry["denied_count"] for entry in entries], [1, 2])
        self.assert_no_task_commit()

    def test_t032_stop_before_task_is_clean_and_preserves_stop_and_report(self):
        (self.repo / "STOP").write_text("stop\n", encoding="utf-8")
        code, _, stderr = self.start()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.runner.call_count, 0)
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("stopped", 0))
        self.assertEqual(self.task()["status"], "stopped")
        self.assertTrue((self.repo / "STOP").exists())
        self.assertIn("stopped", (self.state_dir / "RUN_REPORT.md").read_text(encoding="utf-8").lower())
        self.assert_no_task_commit()

    def test_t032_stop_during_call_uses_repo_root_from_subdirectory_and_rolls_back(self):
        subdirectory = self.repo / "nested"
        subdirectory.mkdir()

        def stop_at_reviewer(binary, model, prompt, cwd, timeout, env=None):
            result = self.default_opencode(binary, model, prompt, cwd, timeout, env)
            if model == "reviewer-model":
                (self.repo / "STOP").write_text("stop\n", encoding="utf-8")
            return result

        code, _, stderr = self.start(opencode=stop_at_reviewer, cwd=subdirectory)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(self.state["status"], "stopped")
        self.assertEqual(self.state["stop_file"], str((self.repo / "STOP").resolve()))
        self.assertEqual(self.task()["status"], "stopped")
        self.assertTrue((self.repo / "STOP").exists())
        self.assert_no_task_commit()

    def test_t032_stop_after_commit_keeps_only_committed_task_checked(self):
        self.reset_tasks("- [ ] T001 Implement first task\n- [ ] T002 Implement second task\n")
        original_commit = cli.commit_task

        def commit_then_stop(*args, **kwargs):
            sha = original_commit(*args, **kwargs)
            if args[1] == "T001":
                (self.repo / "STOP").write_text("stop\n", encoding="utf-8")
            return sha

        with patch.object(cli, "commit_task", side_effect=commit_then_stop) as commit:
            code, _, stderr = self.start()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(commit.call_count, 1)
        self.assertEqual(self.runner.call_count, 3)
        self.assertEqual(self.task("T001")["status"], "approved")
        self.assertEqual(self.task("T002")["status"], "stopped")
        checklist = (self.worktree / "tasks.md").read_text(encoding="utf-8")
        self.assertIn("- [x] T001", checklist)
        self.assertIn("- [ ] T002", checklist)
        self.assertEqual(self.commit_count(), self.base_count + 1)
        self.assertTrue((self.repo / "STOP").exists())

    def test_t032_invalid_router_three_times_preserves_previous_commit(self):
        self.reset_tasks("- [ ] T001 Implement first task\n- [ ] T002 Implement second task\n")

        def invalid_second_router(binary, model, prompt, cwd, timeout, env=None):
            result = self.default_opencode(binary, model, prompt, cwd, timeout, env)
            if model == "router-model" and "Task ID: T002" in prompt:
                result = self.response("not json")
            return result

        code, _, stderr = self.start(opencode=invalid_second_router)
        self.assertEqual(code, 3, stderr)
        self.assertIn("router_invalid_json", self.state["error"])
        self.assertEqual(self.runner.call_count, 6)
        self.assertEqual(self.task("T001")["status"], "approved")
        self.assertEqual(self.task("T002")["status"], "failed")
        self.assertEqual(self.task("T002")["denied_count"], 0)
        self.assertEqual(self.commit_count(), self.base_count + 1)
        checklist = (self.worktree / "tasks.md").read_text(encoding="utf-8")
        self.assertIn("- [x] T001", checklist)
        self.assertIn("- [ ] T002", checklist)
        executor_tasks = [p for m, p, *_ in self.prompts if m == "executor-model"]
        self.assertEqual(len(executor_tasks), 1)
        self.assertIn("Task ID: T001", executor_tasks[0])
        self.assertFalse((self.state_dir / "rejected.json").exists())

    def test_t032_infrastructure_failures_retry_three_times_without_rejection(self):
        failures = (
            self.response("", stderr="429 rate limit", returncode=429),
            self.response("", returncode=-1, timed_out=True),
            self.response("", stderr="crash", returncode=7),
        )
        for failure, expected in zip(failures, ("rate_limited", "timeout", "opencode_crash")):
            with self.subTest(error=expected):
                case = self.isolated_case()
                with (
                    patch.object(cli, "_repository_root", return_value=case.repo),
                    patch.object(runner_module, "run_process", return_value=failure) as process,
                    patch.object(runner_module.time, "sleep") as sleep,
                ):
                    code, _, stderr = case.start(real_runner=True)
                self.assertEqual(code, 3, stderr)
                self.assertEqual(process.call_count, 3)
                self.assertEqual(sleep.call_count, 2)
                self.assertTrue(all(call.args[0][6] == "router-model" for call in process.call_args_list))
                self.assertEqual((case.state["status"], case.state["exit_code"]), ("failed", 3))
                self.assertIn(expected, case.state["error"])
                self.assertEqual(case.task()["denied_count"], 0)
                self.assertFalse((case.state_dir / "rejected.json").exists())
                case.assert_no_task_commit()

    def test_t032_internal_exception_rolls_back_reports_and_returns_four(self):
        def broken_gate(*args, **kwargs):
            raise RuntimeError("internal state machine boom")

        code, _, stderr = self.start(gate=broken_gate)
        self.assertEqual(code, 4, stderr)
        self.assertEqual((self.state["status"], self.state["exit_code"]), ("failed", 4))
        self.assertEqual(self.task()["status"], "failed")
        self.assertEqual(self.task()["denied_count"], 0)
        self.assertIn("internal state machine boom", self.state["error"])
        self.assertIn("Traceback", self.state["error"])
        self.assertIn("internal state machine boom", (self.state_dir / "RUN_REPORT.md").read_text(encoding="utf-8"))
        self.assertFalse((self.state_dir / "rejected.json").exists())
        self.assert_no_task_commit()

    def test_t032_input_error_returns_two_before_any_execution(self):
        code, _, stderr = self.start(arguments=self.run_arguments(
            "--tasks", str(self.repo / "missing.md"), "--dry-run"
        ))
        self.assertEqual(code, 2)
        self.assertIn("run:", stderr)
        self.assertEqual(self.create.call_count, 0)
        self.assertEqual(self.runner.call_count, 0)
        self.assertIsNone(self.state)
        self.assertFalse(self.state_dir.exists())

    def test_t032_invalid_task_ids_and_titles_return_two_without_side_effects(self):
        cases = (
            ("- [ ] T001 First\n- [ ] T001 Duplicate\n", "Duplicate task ID"),
            ("- [ ]   \n", "title is empty"),
        )
        for content, expected_error in cases:
            with self.subTest(expected_error=expected_error):
                case = self.isolated_case()
                case.tasks.write_text(content, encoding="utf-8")
                worktrees = run_git(case.repo, "worktree", "list", "--porcelain").stdout
                code, stdout, stderr = case.start()
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn(expected_error, stderr)
                case.create.assert_not_called()
                case.runner.assert_not_called()
                self.assertIsNone(case.state)
                self.assertFalse(case.state_dir.exists())
                self.assertEqual(case.tasks.read_text(encoding="utf-8"), content)
                self.assertEqual(
                    run_git(case.repo, "worktree", "list", "--porcelain").stdout,
                    worktrees,
                )


if __name__ == "__main__":
    unittest.main()
