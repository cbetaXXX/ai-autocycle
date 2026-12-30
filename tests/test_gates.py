"""Integration tests for git worktree helpers."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import helpers

import orchestrator.gates as gates
from orchestrator.gates import (
    GateResult,
    GateViolation,
    check_audio_domain,
    check_dependencies,
    check_line_limit,
    check_scope,
    check_secrets,
    commit_task,
    create_worktree,
    current_head,
    rollback,
    run_gate_commands,
    run_gates,
    stage_all,
    staged_diff,
    staged_paths,
)
from orchestrator.runner_opencode import ProcessResult
from orchestrator.schemas import validate_config


def make_config(approved=(), enabled=False, markers=()):
    return validate_config(
        {
            "models": {"router": "router-model"},
            "routes": {"executor": "executor-model", "reviewer": "reviewer-model"},
            "limits": {"max_again": 2, "max_denied": 2},
            "dependencies": {"approved": list(approved)},
            "gates": {
                "audio_domain": {"enabled": enabled, "markers": list(markers)}
            },
        }
    )


def manifest_diff(path, lines):
    body = "\n".join(f"+{line}" for line in lines)
    return (
        f"diff --git a/{path} b/{path}\n"
        f"--- a/{path}\n"
        f"+++ b/{path}\n"
        "@@ -0,0 +1 @@\n"
        f"{body}\n"
    )


def process_result(returncode=0, stdout="", stderr="", timed_out=False):
    return ProcessResult(
        stdout=stdout,
        stderr=stderr,
        returncode=returncode,
        duration=0.1,
        timed_out=timed_out,
    )


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self.repo, cleanup_repo = helpers.make_git_repo()
        self.addCleanup(cleanup_repo)
        self.worktree_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.worktree_root.cleanup)
        self.worktree_path = Path(self.worktree_root.name) / "task-worktree"

    def test_create_worktree_returns_absolute_path_and_baseline_sha(self):
        original_head = current_head(self.repo)
        original_branch = helpers.run_git(self.repo, "branch", "--show-current").stdout.strip()

        worktree, sha = create_worktree(
            self.repo, self.worktree_path, "feature/T014", "HEAD"
        )

        self.assertEqual(worktree, self.worktree_path.resolve())
        self.assertTrue(worktree.is_absolute())
        self.assertEqual(sha, original_head)
        self.assertEqual(current_head(worktree), original_head)
        self.assertEqual(
            helpers.run_git(worktree, "branch", "--show-current").stdout.strip(),
            "feature/T014",
        )
        self.assertEqual(current_head(self.repo), original_head)
        self.assertEqual(
            helpers.run_git(self.repo, "branch", "--show-current").stdout.strip(),
            original_branch,
        )

    def test_current_head_returns_full_commit_sha(self):
        self.assertRegex(current_head(self.repo), r"^[0-9a-f]{40}$")

    def test_existing_path_fails_without_creating_branch(self):
        self.worktree_path.mkdir()
        original_head = current_head(self.repo)

        with self.assertRaises(ValueError):
            create_worktree(self.repo, self.worktree_path, "feature/new", "HEAD")

        branch = helpers.run_git(
            self.repo,
            "show-ref",
            "--verify",
            "--quiet",
            "refs/heads/feature/new",
            check=False,
        )
        self.assertNotEqual(branch.returncode, 0)
        self.assertEqual(current_head(self.repo), original_head)

    def test_existing_branch_fails_without_creating_path_or_checking_out(self):
        helpers.run_git(self.repo, "branch", "feature/existing")
        original_head = current_head(self.repo)
        original_branch = helpers.run_git(self.repo, "branch", "--show-current").stdout.strip()

        with self.assertRaises(ValueError):
            create_worktree(self.repo, self.worktree_path, "feature/existing", "HEAD")

        self.assertFalse(self.worktree_path.exists())
        self.assertEqual(current_head(self.repo), original_head)
        self.assertEqual(
            helpers.run_git(self.repo, "branch", "--show-current").stdout.strip(),
            original_branch,
        )


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.repo, cleanup = helpers.make_git_repo()
        self.addCleanup(cleanup)
        for name in ("modify.txt", "delete.txt"):
            (self.repo / name).write_text("original\n", encoding="utf-8")
        helpers.run_git(self.repo, "add", ".")
        helpers.run_git(self.repo, "commit", "--quiet", "-m", "Add fixtures")
        self.baseline = current_head(self.repo)

    def test_stage_all_paths_and_diff_cover_all_change_types(self):
        (self.repo / "modify.txt").write_text("changed\n", encoding="utf-8")
        (self.repo / "delete.txt").unlink()
        (self.repo / "src").mkdir()
        (self.repo / "src" / "new.py").write_text("NEW = True\n", encoding="utf-8")
        (self.repo / "untracked.txt").write_text("untracked\n", encoding="utf-8")

        stage_all(self.repo)
        paths = staged_paths(self.repo, self.baseline)
        diff = staged_diff(self.repo, self.baseline)

        self.assertEqual(
            set(paths), {"delete.txt", "modify.txt", "src/new.py", "untracked.txt"}
        )
        self.assertTrue(all("\\" not in path for path in paths))
        self.assertIn("deleted file", diff)
        self.assertIn("new file mode", diff)
        self.assertIn("+NEW = True", diff)
        self.assertIn("+untracked", diff)
        self.assertIn("-original", diff)
        self.assertIn("+changed", diff)


class StaticGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_dir.cleanup)
        self.root = Path(self.temporary_dir.name)

    def assert_reason(self, reason, callable_):
        with self.assertRaises(GateViolation) as caught:
            callable_()
        self.assertEqual(caught.exception.reason, reason)

    def test_scope_accepts_exact_paths_and_globs(self):
        check_scope(
            ["src/main.py", "tests/test_main.py", "assets/data.bin"],
            ["src/*.py", "tests/test_*.py", "assets/data.bin"],
        )
        check_scope(["src/main.py", "src/nested/main.py"], ["src/**/*.py"])
        self.assert_reason(
            "scope_violation",
            lambda: check_scope(["src/nested/main.py"], ["src/*.py"]),
        )

    def test_scope_rejects_outside_paths_and_unsafe_patterns(self):
        self.assert_reason(
            "scope_violation", lambda: check_scope(["other.py"], ["src/*.py"])
        )
        for path in ("../secret", "/absolute", "C:/absolute", r"..\secret"):
            with self.subTest(path=path):
                self.assert_reason(
                    "scope_violation", lambda path=path: check_scope([path], ["**/*"])
                )
        for pattern in ("../*.py", "/absolute/*.py", "C:/absolute/*.py"):
            with self.subTest(pattern=pattern):
                self.assert_reason(
                    "scope_violation", lambda pattern=pattern: check_scope([], [pattern])
                )

    def test_secret_scan_checks_only_added_lines(self):
        self.assert_reason(
            "secret_detected",
            lambda: check_secrets(
                "--- a/config.py\n+++ b/config.py\n+API_KEY = 'actual-secret-value'\n"
            ),
        )
        self.assert_reason(
            "secret_detected",
            lambda: check_secrets("+++ b/token.txt\n+ghp_abcdefghijklmnopqrstuvwxyz\n"),
        )
        for name in ("ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY"):
            with self.subTest(name=name):
                self.assert_reason(
                    "secret_detected",
                    lambda name=name: check_secrets(
                        f"+++ b/config.py\n+{name} = 'actual-secret-value'\n"
                    ),
                )
        check_secrets(
            "--- a/config.py\n+++ b/config.py\n-API_KEY = 'removed-secret-value'\n"
            "+API_URL = os.environ['API_URL']\n"
        )

    def test_line_limit_allows_800_and_rejects_801_lines(self):
        source = self.root / "source.py"
        source.write_text("\n" * 800, encoding="utf-8")
        check_line_limit(self.root, ["source.py"])
        source.write_text("\n" * 800 + "last\n", encoding="utf-8")
        self.assert_reason(
            "line_limit_exceeded", lambda: check_line_limit(self.root, ["source.py"])
        )

    def test_audio_gate_is_optional_case_insensitive_and_uses_added_lines(self):
        diff = "+++ b/file.txt\n+Contains FoRbIdDeN_MaRkEr here\n"
        enabled = make_config(enabled=True, markers=["forbidden_marker"])
        self.assert_reason(
            "audio_domain_violation", lambda: check_audio_domain(diff, enabled)
        )
        check_audio_domain(diff, make_config(enabled=False, markers=[]))
        check_audio_domain("+++ b/file.txt\n+ordinary content\n", enabled)
        check_audio_domain("--- a/file.txt\n-Contains forbidden_marker\n", enabled)


class DependencyTests(unittest.TestCase):
    def assert_reason(self, reason, callable_):
        with self.assertRaises(GateViolation) as caught:
            callable_()
        self.assertEqual(caught.exception.reason, reason)

    def test_every_manifest_family_fails_and_passes_deterministically(self):
        cases = (
            ("pyproject.toml", ["[project]", "dependencies = [", "'Demo_Pkg>=1'", "]"], "demo-pkg"),
            ("requirements-dev.txt", ["Other_Pkg==2.0"], "other-pkg"),
            ("Cargo.toml", ["[dependencies]", "Serde = { version = '1' }"], "serde"),
            ("Cargo.lock", ["[[package]]", "name = 'Serde'"], "serde"),
            ("package.json", ["'dependencies': {", "'React': '^1.0.0'", "}"], "react"),
            ("package-lock.json", ["'node_modules/@Scope/Package': {"], "@scope/package"),
            ("npm-shrinkwrap.json", ["'node_modules/Left_Pad': {"], "left_pad"),
            ("pnpm-lock.yaml", ["'/Some_Package@1.0.0:'"], "some_package"),
            ("yarn.lock", ["'@Scope/Package@^1.0.0':"], "@scope/package"),
            ("App.csproj", ["<PackageReference Include='Newtonsoft.Json' Version='1' />"], "newtonsoft.json"),
            ("Directory.Packages.props", ["<PackageVersion Include='Newtonsoft.Json' Version='1' />"], "newtonsoft.json"),
            ("build.gradle", ["implementation 'com.example:demo:1.0'"], "com.example:demo"),
            ("build.gradle.kts", ["testImplementation('org.example:sample:1.0')"], "org.example:sample"),
            ("libs.versions.toml", ["demo = { group = 'com.example', name = 'demo', version = '1' }"], "com.example:demo"),
            ("go.mod", ["require (", "example.com/Demo v1.0.0", ")"], "example.com/demo"),
            ("go.sum", ["example.com/Demo v1.0.0 h1:checksum"], "example.com/demo"),
        )
        for path, lines, package in cases:
            with self.subTest(path=path, result="denied"):
                diff = manifest_diff(path, lines)
                self.assert_reason(
                    "unapproved_dependency",
                    lambda diff=diff: check_dependencies(diff, make_config(), "Update manifests"),
                )
            with self.subTest(path=path, result="approved"):
                diff = manifest_diff(path, lines)
                check_dependencies(diff, make_config(approved=[package]), "Update manifests")

    def test_existing_multiline_pyproject_dependencies_track_diff_context(self):
        diff = (
            "diff --git a/pyproject.toml b/pyproject.toml\n"
            "--- a/pyproject.toml\n"
            "+++ b/pyproject.toml\n"
            "@@ -1,4 +1,5 @@\n"
            " [project]\n"
            " dependencies = [\n"
            "     'requests[socks]>=2',\n"
            "+    'Demo_Pkg>=1',\n"
            " ]\n"
        )
        self.assert_reason(
            "unapproved_dependency",
            lambda: check_dependencies(diff, make_config(), "Update HTTP client"),
        )
        check_dependencies(diff, make_config(), "Add Demo_Pkg explicitly")
        check_dependencies(diff, make_config(approved=["demo-pkg"]), "Update HTTP client")

    def test_task_text_can_explicitly_allow_normalized_packages(self):
        python = manifest_diff(
            "pyproject.toml", ["[project]", "dependencies = ['Demo_Pkg>=1']"]
        )
        check_dependencies(python, make_config(), "Add `Demo_Pkg` explicitly.")
        npm = manifest_diff(
            "package.json", ["'dependencies': {'@Scope/Package': '1'}"]
        )
        check_dependencies(npm, make_config(), "Add @Scope/Package explicitly")
        gradle = manifest_diff(
            "build.gradle", ["implementation 'com.example:demo:1.0'"]
        )
        check_dependencies(gradle, make_config(), "Add com.example:demo explicitly")

    def test_removed_and_comment_lines_do_not_add_packages(self):
        diff = (
            "diff --git a/requirements.txt b/requirements.txt\n"
            "--- a/requirements.txt\n+++ b/requirements.txt\n"
            "-removed-package==1\n+# comment-package==1\n"
        )
        check_dependencies(diff, make_config(), "No additions")

    def test_dependency_violation_log_lists_added_and_unapproved_names(self):
        diff = manifest_diff("requirements.txt", ["Unapproved_Pkg==1"])
        with self.assertRaises(GateViolation) as caught:
            check_dependencies(diff, make_config(), "No package approval")
        self.assertIn("unapproved-pkg", str(caught.exception))
        self.assertIn("added", str(caught.exception))
        self.assertIn("unapproved", str(caught.exception))


class GateCommandTests(unittest.TestCase):
    def test_commands_run_sequentially_and_log_results(self):
        results = [process_result(stdout="first"), process_result(stdout="second")]
        commands = [["tool", "one"], ["tool", "two"]]

        with patch.object(gates, "run_process", side_effect=results) as run:
            result = run_gate_commands(commands, "/worktree", 5)

        self.assertTrue(result.passed)
        self.assertIsNone(result.reason)
        self.assertEqual(
            run.call_args_list,
            [call(["tool", "one"], "/worktree", 5), call(["tool", "two"], "/worktree", 5)],
        )
        self.assertIn("returncode: 0", result.gate_log)
        self.assertIn("stdout:\nfirst", result.gate_log)
        self.assertIn("stdout:\nsecond", result.gate_log)
        self.assertIn("timed_out: False", result.gate_log)

    def test_first_failure_stops_remaining_commands(self):
        with patch.object(
            gates, "run_process", return_value=process_result(returncode=2, stderr="bad")
        ) as run:
            result = run_gate_commands([["tool", "one"], ["tool", "two"]], ".", 5)

        self.assertFalse(result.passed)
        self.assertEqual(result.reason, "gate_failed")
        self.assertEqual(run.call_count, 1)
        self.assertIn("stderr:\nbad", result.gate_log)

    def test_timeout_stops_without_retry_and_is_gate_timeout(self):
        with patch.object(
            gates, "run_process", return_value=process_result(returncode=-9, timed_out=True)
        ) as run:
            result = run_gate_commands([["tool", "one"], ["tool", "two"]], ".", 5)

        self.assertEqual(result.reason, "gate_timeout")
        self.assertEqual(run.call_count, 1)
        self.assertIn("timed_out: True", result.gate_log)

    def test_string_commands_and_shell_operators_are_rejected_without_execution(self):
        for commands in ("tool && other", [["tool"], []], [["tool", "&&", "other"]]):
            with self.subTest(commands=commands):
                with patch.object(gates, "run_process") as run:
                    result = run_gate_commands(commands, ".", 5)
                self.assertEqual(result.reason, "gate_failed")
                run.assert_not_called()


class RollbackAndCommitTests(unittest.TestCase):
    def setUp(self):
        self.repo, cleanup = helpers.make_git_repo()
        self.addCleanup(cleanup)
        (self.repo / "tracked.txt").write_text("original\n", encoding="utf-8")
        (self.repo / "tasks.md").write_text("- [ ] T018 Implement rollback\n", encoding="utf-8")
        helpers.run_git(self.repo, "add", ".")
        helpers.run_git(self.repo, "commit", "--quiet", "-m", "Add task fixtures")
        self.baseline = current_head(self.repo)

    def test_rollback_restores_tracked_changes_and_removes_new_files(self):
        (self.repo / "tracked.txt").write_text("changed\n", encoding="utf-8")
        (self.repo / "new.txt").write_text("new\n", encoding="utf-8")
        (self.repo / "nested").mkdir()
        (self.repo / "nested" / "untracked.txt").write_text("nested\n", encoding="utf-8")
        stage_all(self.repo)

        rollback(self.repo, self.baseline)

        self.assertEqual(current_head(self.repo), self.baseline)
        self.assertEqual((self.repo / "tracked.txt").read_text(encoding="utf-8"), "original\n")
        self.assertFalse((self.repo / "new.txt").exists())
        self.assertFalse((self.repo / "nested").exists())
        self.assertEqual(helpers.run_git(self.repo, "status", "--porcelain").stdout, "")

    def test_commit_task_commits_staged_changes_and_tasks_marker(self):
        tasks_path = self.repo / "tasks.md"
        tasks_path.write_text("- [x] T018 Implement rollback\n", encoding="utf-8")
        (self.repo / "tracked.txt").write_text("implemented\n", encoding="utf-8")
        (self.repo / "new.txt").write_text("new\n", encoding="utf-8")
        stage_all(self.repo)
        outside = self.repo.parent / "outside-state.json"
        outside.write_text("service data\n", encoding="utf-8")
        self.addCleanup(outside.unlink, missing_ok=True)

        sha = commit_task(self.repo, "T018", "Implement rollback")

        self.assertEqual(sha, current_head(self.repo))
        message = helpers.run_git(self.repo, "log", "-1", "--pretty=%s").stdout.strip()
        self.assertEqual(message, "task(T018): Implement rollback")
        committed = set(
            helpers.run_git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).stdout.splitlines()
        )
        self.assertEqual(committed, {"new.txt", "tasks.md", "tracked.txt"})
        self.assertNotIn("outside-state.json", committed)
        self.assertTrue(outside.exists())


class FullPipelineTests(unittest.TestCase):
    def setUp(self):
        self.repo, cleanup = helpers.make_git_repo()
        self.addCleanup(cleanup)
        self.baseline = current_head(self.repo)

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_unapproved_dependency_blocks_commands_and_approval_allows_them(self):
        self.write("requirements.txt", "New_Package==1\n")
        arguments = (
            self.repo,
            self.baseline,
            ["requirements.txt"],
            [["tool"]],
            "No explicit package approval",
        )
        with patch.object(gates, "run_gate_commands") as commands:
            denied = run_gates(*arguments, make_config(), 5)
        self.assertEqual(denied.reason, "unapproved_dependency")
        commands.assert_not_called()
        self.assertIn("new-package", denied.gate_log)

        with patch.object(
            gates, "run_gate_commands", return_value=GateResult(True, None, "commands\n")
        ) as commands:
            approved = run_gates(*arguments, make_config(approved=["new-package"]), 5)
        self.assertTrue(approved.passed)
        commands.assert_called_once_with([["tool"]], self.repo, 5)

    def test_audio_gate_fail_and_disabled_skip_in_pipeline(self):
        self.write("src/content.txt", "prefix FoRbIdDeN_MaRkEr suffix\n")
        arguments = (
            self.repo,
            self.baseline,
            ["src/*.txt"],
            [["tool"]],
            "Task text",
        )
        enabled = make_config(enabled=True, markers=["forbidden_marker"])
        with patch.object(gates, "run_gate_commands") as commands:
            denied = run_gates(*arguments, enabled, 5)
        self.assertEqual(denied.reason, "audio_domain_violation")
        commands.assert_not_called()

        disabled = make_config(enabled=False)
        with patch.object(
            gates, "run_gate_commands", return_value=GateResult(True, None, "commands\n")
        ) as commands:
            passed = run_gates(*arguments, disabled, 5)
        self.assertTrue(passed.passed)
        self.assertIn("audio_domain_gate: skip", passed.gate_log)
        commands.assert_called_once()


if __name__ == "__main__":
    unittest.main()
