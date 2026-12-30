"""Low-level subprocess execution with timeouts and process-tree cleanup."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import time
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class ProcessResult:
    """Captured result of one completed or timed-out process."""

    stdout: str
    stderr: str
    returncode: int
    duration: float
    timed_out: bool = False
    error: str | None = None


def _kill_process_tree(process: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            shell=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        os.killpg(process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except ProcessLookupError:
        pass


def run_process(
    argv: list[str],
    cwd: str | Path,
    timeout: float,
    env: Mapping[str, str] | None = None,
    *,
    input_text: str | None = None,
) -> ProcessResult:
    """Run argv without a shell, with optional stdin, and clean up on timeout."""
    started = time.monotonic()
    options = {
        "cwd": cwd,
        "env": env,
        "shell": False,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
    }
    # A regular file avoids Windows pipe writes escaping communicate's timeout.
    input_context = (
        tempfile.TemporaryFile() if input_text is not None else nullcontext()
    )
    with input_context as stdin:
        if input_text is not None:
            stdin.write(input_text.encode("utf-8"))
            stdin.seek(0)
            options["stdin"] = stdin
        if os.name == "nt":
            options["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            options["start_new_session"] = True
        process = subprocess.Popen(argv, **options)

        timed_out = False
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_process_tree(process)
            stdout, stderr = process.communicate()

        return ProcessResult(
            stdout=stdout,
            stderr=stderr,
            returncode=process.returncode,
            duration=time.monotonic() - started,
            timed_out=timed_out,
        )


def _failure_reason(result: ProcessResult) -> str | None:
    if result.timed_out:
        return "timeout"
    output = f"{result.stdout}\n{result.stderr}"
    if result.returncode == 429 or re.search(
        r"\b429\b|rate[ _-]?limit|too many requests", output, re.IGNORECASE
    ):
        return "rate_limited"
    if result.returncode != 0:
        return "opencode_crash"
    return result.error


def _retry_after(result: ProcessResult) -> int | None:
    match = re.search(
        r"retry-after\s*:\s*(\d+)",
        f"{result.stdout}\n{result.stderr}",
        re.IGNORECASE,
    )
    return int(match.group(1)) if match else None


def run_opencode(
    binary: str,
    model: str,
    prompt: str,
    cwd: str | Path,
    timeout: float,
    env: Mapping[str, str] | None = None,
) -> ProcessResult:
    """Send the prompt via stdin with at most three classified attempts."""
    argv = [
        binary,
        "run",
        "--standalone",
        "--archived",
        "--auto",
        "--model",
        model,
    ]
    for attempt in range(3):
        try:
            result = run_process(argv, cwd, timeout, env=env, input_text=prompt)
        except subprocess.TimeoutExpired as error:
            result = ProcessResult(
                stdout="",
                stderr=str(error),
                returncode=-1,
                duration=0.0,
                timed_out=True,
                error="timeout",
            )
        except (OSError, subprocess.SubprocessError) as error:
            result = ProcessResult(
                stdout="",
                stderr=str(error),
                returncode=-1,
                duration=0.0,
                error="opencode_crash",
            )

        reason = _failure_reason(result)
        if reason is None:
            return result
        result = replace(result, error=reason)
        if attempt == 2:
            return result
        delay = 2**attempt
        retry_after = _retry_after(result)
        if retry_after is not None:
            delay = max(delay, retry_after)
        time.sleep(delay)

    raise RuntimeError("unreachable OpenCode retry state")
