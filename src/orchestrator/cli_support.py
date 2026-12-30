"""Argument, path, status, and initial-state helpers for the CLI."""

from __future__ import annotations

import argparse
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .state_store import load_state


class InputError(ValueError):
    """A command-line, repository, or persisted-input validation error."""



_EVIDENCE_TOKEN = re.compile(
    r"\b(?:AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-[A-Za-z0-9]{16,}|token-[A-Za-z0-9_-]{12,})\b"
)
_EVIDENCE_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:api[_-]?key|secret(?:[_-]?(?:access[_-]?)?key|[_-]?token)?|"
    r"access[_-]?token|auth[_-]?token|password|passwd|private[_-]?key|token)"
    r"\b\s*[:=]\s*['\"]?)([^\s'\"]+)"
)
_EVIDENCE_PRIVATE_KEY = re.compile(
    r"-----BEGIN [^\r\n]*PRIVATE KEY-----.*?(?:-----END [^\r\n]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)


def _redact_evidence(value: Any) -> str:
    """Keep diagnostic evidence without persisting credential-like values."""
    text = _EVIDENCE_PRIVATE_KEY.sub("[REDACTED PRIVATE KEY]", str(value))
    text = _EVIDENCE_TOKEN.sub("[REDACTED]", text)
    return _EVIDENCE_ASSIGNMENT.sub(r"\1[REDACTED]", text)


def _positive_integer(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected an integer") from error
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def _add_run_arguments(parser: argparse.ArgumentParser, *, retry: bool = False) -> None:
    parser.add_argument("--tasks", default="tasks.md")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--constitution", default=".specify/memory/constitution.md")
    parser.add_argument("--state-dir", help="defaults to config.state_dir")
    if retry:
        parser.add_argument("--task", action="append", help="task ID; may be repeated")
    parser.add_argument("--max-tasks", type=_positive_integer)
    parser.add_argument("--timeout", type=_positive_integer)
    parser.add_argument("--max-again", type=_positive_integer)
    parser.add_argument("--max-denied", type=_positive_integer)
    parser.add_argument("--dry-run", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    """Build the complete command-line contract without executing a command."""
    parser = argparse.ArgumentParser(prog="speckit-orchestrator")
    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_run_arguments(subparsers.add_parser("run", help="start a batch run"))
    status = subparsers.add_parser("status", help="read current run state")
    status.add_argument("--state-dir", default=".speckit-orchestrator")
    status.add_argument("--json", action="store_true", dest="json_output")
    _add_run_arguments(
        subparsers.add_parser("retry-rejected", help="retry rejected tasks"), retry=True
    )
    return parser


def _repository_root(cwd: Path) -> Path:
    from .runner_opencode import run_process

    result = run_process(["git", "rev-parse", "--show-toplevel"], cwd, 30)
    if result.timed_out or result.returncode != 0:
        detail = result.stderr.strip() or "not a git repository"
        raise InputError(f"unable to determine repository root: {detail}")
    return Path(result.stdout.strip()).resolve()


def _input_path(value: str, repo_root: Path, cwd: Path, label: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        path = candidate.resolve()
    else:
        repository_candidate = (repo_root / candidate).resolve()
        local_candidate = (cwd / candidate).resolve()
        if repository_candidate.exists() or not local_candidate.exists():
            path = repository_candidate
        else:
            path = local_candidate
    if not path.is_file():
        raise InputError(f"{label} file does not exist: {path}")
    return path


def _state_directory(value: str | None, configured: str, repo_root: Path, cwd: Path) -> Path:
    raw = value or configured
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate.resolve()
    repository_candidate = repo_root / candidate
    local_candidate = cwd / candidate
    if repository_candidate.exists() or not local_candidate.exists():
        return repository_candidate.resolve()
    return local_candidate.resolve()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _print_status(state: dict[str, Any], json_output: bool) -> None:
    if json_output:
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return
    print(f"Run ID: {state['run_id']}")
    print(f"Mode: {state['mode']}")
    print(f"Status: {state['status']}")
    print(f"Current task: {state['current_task_id'] or '-'}")
    print("Tasks:")
    if state["tasks"]:
        for task in state["tasks"].values():
            print(
                f"  {task['task_id']}: {task['status']}, "
                f"again={task['again_count']}, denied={task['denied_count']}"
            )
    else:
        print("  None")
    print(f"Exit code: {state['exit_code']}")
    print(f"Error / stop reason: {state['error'] or '-'}")
    print(f"Worktree: {state['worktree_path']}")
    print(f"Branch: {state['branch']}")
    print(f"Tasks: {state['tasks_path']}")
    print(f"Config: {state['config_path']}")
    print(f"Constitution: {state['constitution_path']}")
    print(f"STOP: {state['stop_file']}")


def _status(arguments: argparse.Namespace, cwd: Path) -> int:
    repo_root = _repository_root(cwd)
    directory = _state_directory(
        arguments.state_dir, ".speckit-orchestrator", repo_root, cwd
    )
    path = directory / "state.json"
    try:
        state = load_state(path)
    except (OSError, ValueError) as error:
        raise InputError(f"cannot read or validate {path}: {error}") from error
    _print_status(state, arguments.json_output)
    return 0


def _initial_task(task: Any) -> dict[str, Any]:
    return {
        "task_id": task.id,
        "line_number": task.line_number,
        "title": task.title,
        "status": "pending",
        "again_count": 0,
        "denied_count": 0,
        "max_again": None,
        "max_denied": None,
        "baseline_commit": None,
        "last_commit": None,
        "history": [],
    }


def _initialize_state(
    arguments: argparse.Namespace,
    repo_root: Path,
    worktree: Path,
    branch: str,
    tasks_path: Path,
    config_path: Path,
    constitution_path: Path,
    selected: list[Any],
    config: Any,
    *,
    mode: str = "run",
) -> dict[str, Any]:
    timestamp = _now()
    return {
        "schema_version": 1,
        "run_id": f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}",
        "mode": mode,
        "status": "running",
        "started_at": timestamp,
        "updated_at": timestamp,
        "finished_at": None,
        "repo_root": str(repo_root),
        "worktree_path": str(worktree),
        "branch": branch,
        "tasks_path": str(tasks_path.resolve()),
        "config_path": str(config_path.resolve()),
        "constitution_path": str(constitution_path.resolve()),
        "stop_file": str((repo_root / "STOP").resolve()),
        "run_options": {
            "max_tasks": arguments.max_tasks,
            "timeout_seconds": arguments.timeout or config.timeout_seconds,
            "max_again": arguments.max_again or config.limits.max_again,
            "max_denied": arguments.max_denied or config.limits.max_denied,
        },
        "current_task_id": selected[0].id if selected else None,
        "exit_code": None,
        "error": None,
        "tasks": {task.id: _initial_task(task) for task in selected},
    }
