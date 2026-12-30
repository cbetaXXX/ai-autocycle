"""Tests for the dependency-free subprocess runner."""

import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, call, patch

import helpers  # noqa: F401

import orchestrator.runner_opencode as runner


def process_result(returncode=0, stdout="", stderr="", timed_out=False):
    return runner.ProcessResult(
        stdout=stdout,
        stderr=stderr,
        returncode=returncode,
        duration=0.1,
        timed_out=timed_out,
    )


class RunProcessTests(unittest.TestCase):
    def test_success_captures_output_code_duration_and_environment(self):
        process = Mock()
        process.communicate.return_value = ("stdout", "stderr")
        process.returncode = 0
        environment = {"TEST_VALUE": "present"}

        with (
            patch.object(runner.os, "name", "posix"),
            patch.object(runner.subprocess, "Popen", return_value=process) as popen,
            patch.object(runner.time, "monotonic", side_effect=[10.0, 10.25]),
        ):
            result = runner.run_process(
                ["tool", "argument"], "/worktree", 5, env=environment
            )

        self.assertIsInstance(result, runner.ProcessResult)
        self.assertEqual(result.stdout, "stdout")
        self.assertEqual(result.stderr, "stderr")
        self.assertEqual(result.returncode, 0)
        self.assertAlmostEqual(result.duration, 0.25)
        self.assertFalse(result.timed_out)
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0], ["tool", "argument"])
        self.assertEqual(popen.call_args.kwargs["cwd"], "/worktree")
        self.assertIs(popen.call_args.kwargs["env"], environment)
        self.assertFalse(popen.call_args.kwargs["shell"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertNotIn("stdin", popen.call_args.kwargs)
        process.communicate.assert_called_once_with(timeout=5)

    def test_text_input_is_redirected_through_temporary_file(self):
        process = Mock()
        process.communicate.return_value = ("stdout", "stderr")
        process.returncode = 0
        stdin_data = []

        def launch(argv, **kwargs):
            stdin_data.append(kwargs["stdin"].read())
            return process

        with (
            patch.object(runner.os, "name", "posix"),
            patch.object(runner.subprocess, "Popen", side_effect=launch) as popen,
            patch.object(runner.time, "monotonic", side_effect=[10.0, 10.25]),
        ):
            result = runner.run_process(
                ["tool"], "/worktree", 5, input_text="prompt from stdin"
            )

        self.assertEqual(result.stdout, "stdout")
        self.assertEqual(stdin_data, [b"prompt from stdin"])
        self.assertTrue(popen.call_args.kwargs["stdin"].closed)
        process.communicate.assert_called_once_with(timeout=5)

    def test_large_stdin_input_respects_timeout_when_child_does_not_read(self):
        started = time.monotonic()
        result = runner.run_process(
            [sys.executable, "-c", "import time; time.sleep(3)"],
            ".",
            0.1,
            input_text="x" * (2 * 1024 * 1024),
        )
        elapsed = time.monotonic() - started

        self.assertTrue(result.timed_out)
        self.assertLess(elapsed, 2.0)

    def test_nonzero_exit_is_returned_without_raising(self):
        process = Mock()
        process.communicate.return_value = ("", "failed")
        process.returncode = 7

        with (
            patch.object(runner.os, "name", "posix"),
            patch.object(runner.subprocess, "Popen", return_value=process),
            patch.object(runner.time, "monotonic", side_effect=[2.0, 3.0]),
        ):
            result = runner.run_process(["tool"], ".", 10)

        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stderr, "failed")
        self.assertFalse(result.timed_out)

    def test_posix_timeout_kills_process_group_and_returns_result(self):
        process = Mock()
        process.pid = 123
        process.returncode = -9
        process.communicate.side_effect = [
            subprocess.TimeoutExpired(["tool"], 1),
            ("partial output", "timed out"),
        ]

        with (
            patch.object(runner.os, "name", "posix"),
            patch.object(runner.subprocess, "Popen", return_value=process),
            patch.object(runner.os, "killpg", create=True) as killpg,
            patch.object(runner.time, "monotonic", side_effect=[4.0, 5.5]),
        ):
            result = runner.run_process(["tool"], ".", 1)

        expected_signal = getattr(runner.signal, "SIGKILL", runner.signal.SIGTERM)
        killpg.assert_called_once_with(123, expected_signal)
        self.assertEqual(process.communicate.call_count, 2)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, -9)
        self.assertEqual(result.stdout, "partial output")
        self.assertEqual(result.stderr, "timed out")
        self.assertAlmostEqual(result.duration, 1.5)

    def test_windows_timeout_uses_taskkill_for_the_process_tree(self):
        process = Mock()
        process.pid = 456
        process.returncode = 1
        process.communicate.side_effect = [
            subprocess.TimeoutExpired(["tool"], 1),
            ("", "timed out"),
        ]

        with (
            patch.object(runner.os, "name", "nt"),
            patch.object(runner.subprocess, "Popen", return_value=process) as popen,
            patch.object(runner.subprocess, "run", return_value=Mock(returncode=0)) as taskkill,
            patch.object(runner.time, "monotonic", side_effect=[8.0, 9.0]),
        ):
            result = runner.run_process(["tool"], ".", 1)

        taskkill.assert_called_once()
        self.assertEqual(
            taskkill.call_args.args[0], ["taskkill", "/PID", "456", "/T", "/F"]
        )
        self.assertFalse(taskkill.call_args.kwargs["shell"])
        self.assertIn("creationflags", popen.call_args.kwargs)
        self.assertNotIn("start_new_session", popen.call_args.kwargs)
        self.assertTrue(result.timed_out)


class RunOpenCodeTests(unittest.TestCase):
    def test_builds_argv_without_prompt_and_forwards_prompt_via_stdin(self):
        expected = process_result(stdout="response")
        environment = {"SECRET_TOKEN": "not-logged"}

        with (
            patch.object(runner, "run_process", return_value=expected) as run,
            patch.object(runner.time, "sleep") as sleep,
            patch("builtins.print") as print_,
        ):
            result = runner.run_opencode(
                "opencode", "model-id", "prompt", "/worktree", 30, env=environment
            )

        self.assertIs(result, expected)
        run.assert_called_once_with(
            [
                "opencode",
                "run",
                "--standalone",
                "--archived",
                "--auto",
                "--model",
                "model-id",
            ],
            "/worktree",
            30,
            env=environment,
            input_text="prompt",
        )
        self.assertNotIn("shell", run.call_args.kwargs)
        sleep.assert_not_called()
        print_.assert_not_called()

    def test_prompt_longer_than_windows_argument_limit_uses_stdin(self):
        prompt = "x" * 40000
        expected = process_result(stdout="response")

        with (
            patch.object(runner, "run_process", return_value=expected) as run,
            patch.object(runner.time, "sleep"),
        ):
            result = runner.run_opencode("opencode", "model", prompt, ".", 30)

        self.assertIs(result, expected)
        self.assertGreater(len(prompt), 32767)
        argv = run.call_args.args[0]
        self.assertFalse(any(argument == prompt for argument in argv))
        self.assertLess(sum(len(argument) for argument in argv), 32767)
        self.assertEqual(run.call_args.kwargs["input_text"], prompt)

    def test_rate_limit_succeeds_on_second_attempt_and_honors_retry_after(self):
        limited = process_result(
            returncode=1,
            stderr="HTTP 429\nRetry-After: 5\nToo Many Requests",
        )
        success = process_result(stdout="ok")

        with (
            patch.object(runner, "run_process", side_effect=[limited, success]) as run,
            patch.object(runner.time, "sleep") as sleep,
        ):
            result = runner.run_opencode("opencode", "model", "prompt", ".", 30)

        self.assertIs(result, success)
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(5)

    def test_crash_exhausts_three_attempts_with_exponential_backoff(self):
        crashes = [process_result(returncode=1, stderr="boom") for _ in range(3)]

        with (
            patch.object(runner, "run_process", side_effect=crashes) as run,
            patch.object(runner.time, "sleep") as sleep,
        ):
            result = runner.run_opencode("opencode", "model", "prompt", ".", 30)

        self.assertEqual(run.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(1), call(2)])
        self.assertEqual(result.error, "opencode_crash")
        self.assertEqual(result.returncode, 1)

    def test_timeout_is_classified_and_never_sleeps_after_last_attempt(self):
        timeouts = [process_result(returncode=-9, timed_out=True) for _ in range(3)]

        with (
            patch.object(runner, "run_process", side_effect=timeouts) as run,
            patch.object(runner.time, "sleep") as sleep,
        ):
            result = runner.run_opencode("opencode", "model", "prompt", ".", 1)

        self.assertEqual(run.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(1), call(2)])
        self.assertEqual(result.error, "timeout")
        self.assertTrue(result.timed_out)

    def test_rate_limit_exit_code_is_classified_after_three_attempts(self):
        limited = [process_result(returncode=429) for _ in range(3)]

        with (
            patch.object(runner, "run_process", side_effect=limited) as run,
            patch.object(runner.time, "sleep"),
        ):
            result = runner.run_opencode("opencode", "model", "prompt", ".", 30)

        self.assertEqual(run.call_count, 3)
        self.assertEqual(result.error, "rate_limited")

    def test_launch_exception_retries_without_leaking_an_exception(self):
        success = process_result(stdout="ok")

        with (
            patch.object(
                runner, "run_process", side_effect=[FileNotFoundError("missing"), success]
            ) as run,
            patch.object(runner.time, "sleep") as sleep,
        ):
            result = runner.run_opencode("opencode", "model", "prompt", ".", 30)

        self.assertIs(result, success)
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_persistent_launch_exception_returns_crash_result(self):
        with (
            patch.object(runner, "run_process", side_effect=OSError("cannot launch")) as run,
            patch.object(runner.time, "sleep"),
        ):
            result = runner.run_opencode("opencode", "model", "prompt", ".", 30)

        self.assertEqual(run.call_count, 3)
        self.assertEqual(result.error, "opencode_crash")
        self.assertEqual(result.returncode, -1)
        self.assertEqual(result.stdout, "")
        self.assertIn("cannot launch", result.stderr)


if __name__ == "__main__":
    unittest.main()
