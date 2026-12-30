"""Command-line orchestration for isolated, audited task execution."""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .cli_support import (
    InputError,
    _initialize_state,
    _input_path,
    _now,
    _redact_evidence,
    _repository_root,
    _state_directory,
    _status,
    build_parser,
)
from .gates import (
    commit_task,
    create_worktree,
    current_head,
    rollback,
    run_gates,
    stage_all,
    staged_diff,
)
from .runner_opencode import run_opencode  # Imported here for replaceable execution.
from .schemas import (
    SchemaError,
    parse_json_object,
    validate_config,
    validate_reviewer,
    validate_router,
)
from .spec_bridge import build_constitution_digest, mark_task_done, parse_tasks
from .state_store import (
    append_rejected,
    load_rejected,
    load_state,
    save_state,
    write_report,
)


class _RunFailure(RuntimeError):
    """An infrastructure failure that terminates the run with exit code 3."""


class _StopRequested(RuntimeError):
    """The canonical STOP file was observed at a safe checkpoint."""


def _working_directory() -> Path:
    return Path(os.getcwd()).resolve()


class _TaskExecutor:
    """Apply role decisions while keeping state, evidence, and rollback consistent."""

    def __init__(self, state: dict[str, Any], config: Any, digest: str, state_dir: Path):
        self.state = state
        self.config = config
        self.digest = digest
        self.state_dir = state_dir
        self.worktree = Path(state["worktree_path"])
        self.timeout = state["run_options"]["timeout_seconds"]
        options = state["run_options"]
        self.router_config = replace(
            config,
            limits=replace(
                config.limits,
                max_again=options["max_again"],
                max_denied=options["max_denied"],
            ),
        )
        self.last_prompt = ""
        self.last_denial = ""

    def save(self) -> None:
        self.state["updated_at"] = _now()
        save_state(self.state_dir / "state.json", self.state)

    def checkpoint(self) -> None:
        if Path(self.state["stop_file"]).exists():
            raise _StopRequested(self.state["stop_file"])

    def history(self, task: dict[str, Any], event: str, verdict: str | None, reason: str) -> None:
        task["history"].append(
            {"timestamp": _now(), "event": event, "verdict": verdict, "reason": _redact_evidence(reason)}
        )

    def prompt(self, role: str, task: Any, detail: str = "") -> str:
        return _redact_evidence(
            f"Role: {role}\nTask ID: {task.id}\nTask: {task.title}\n"
            f"{detail}\nConstitution digest (only authoritative constitution text):\n"
            f"{self.digest}\nReturn only the required raw JSON object."
        )

    def call(self, model: str, prompt: str) -> str:
        self.checkpoint()
        self.last_prompt = prompt
        result = run_opencode(
            self.config.opencode_bin, model, prompt, self.worktree, self.timeout
        )
        # A decision returned after STOP appeared is deliberately not applied.
        self.checkpoint()
        if result.error or result.timed_out or result.returncode != 0:
            raise _RunFailure(result.error or "opencode_crash")
        return result.stdout

    def router(self, task: Any, task_state: dict[str, Any]) -> Any:
        last_error = "invalid router response"
        for _ in range(3):
            detail = f"Previous denial reason: {self.last_denial or 'none'}"
            text = self.call(
                self.config.models.router, self.prompt("router", task, detail)
            )
            try:
                decision = validate_router(
                    parse_json_object(text), self.router_config, effective_limits=task_state
                )
            except (SchemaError, ValueError) as error:
                last_error = str(error)
                continue
            task_state["max_again"] = decision.max_again
            task_state["max_denied"] = decision.max_denied
            self.history(
                task_state,
                "router_selected",
                None,
                f"executor={decision.executor}; reviewer={decision.reviewer}",
            )
            self.save()
            return decision
        raise _RunFailure(f"router_invalid_json: {last_error}")

    def reject(
        self,
        task: Any,
        task_state: dict[str, Any],
        reason: str,
        event: str,
        gate_log: str,
    ) -> bool:
        """Record evidence before rollback; return True when the task is final."""
        stage_all(self.worktree)
        diff = _redact_evidence(staged_diff(self.worktree, task_state["baseline_commit"]))
        reason = _redact_evidence(reason)
        task_state["denied_count"] += 1
        final = task_state["denied_count"] >= task_state["max_denied"]
        self.history(task_state, event, "denied", reason)
        if final:
            self.history(
                task_state, "max_denied_reached", "denied", "max_denied reached"
            )
        append_rejected(
            self.state_dir / "rejected.json",
            {
                "task_id": task.id,
                "verdict": "denied",
                "reason": reason,
                "again_count": task_state["again_count"],
                "denied_count": task_state["denied_count"],
                "timestamp": _now(),
                "diff": diff,
                "gate_log": _redact_evidence(gate_log or "gates did not run"),
                "last_prompt": _redact_evidence(self.last_prompt),
            },
        )
        rollback(self.worktree, task_state["baseline_commit"])
        task_state["status"] = "final_rejected" if final else "denied"
        self.last_denial = reason
        self.save()
        return final

    def run_task(self, task: Any) -> None:
        task_state = self.state["tasks"][task.id]
        task_state["status"] = "running"
        task_state["baseline_commit"] = current_head(self.worktree)
        self.state["current_task_id"] = task.id
        self.save()
        while True:
            self.checkpoint()
            decision = self.router(task, task_state)
            fix_prompt = ""
            while True:
                scope = "Allowed scope_files: " + json.dumps(decision.scope_files)
                detail = scope + (f"\nReviewer fix_prompt: {fix_prompt}" if fix_prompt else "")
                executor_prompt = self.prompt("executor", task, detail)
                self.call(self.config.routes[decision.executor], executor_prompt)
                stage_all(self.worktree)
                gate = run_gates(
                    self.worktree,
                    task_state["baseline_commit"],
                    decision.scope_files,
                    decision.gate,
                    task.title,
                    self.config,
                    self.timeout,
                )
                if not gate.passed:
                    reason = gate.reason or "gate_failed"
                    if self.reject(task, task_state, reason, "gate_failed", gate.gate_log):
                        return
                    break

                diff = staged_diff(self.worktree, task_state["baseline_commit"])
                review_detail = (
                    f"Task diff:\n{diff}\nGate log:\n{gate.gate_log}\n"
                    "Return reviewer verdict, fix_prompt, and reason."
                )
                review_prompt = self.prompt("reviewer", task, review_detail)
                text = self.call(self.config.routes[decision.reviewer], review_prompt)
                try:
                    review = validate_reviewer(parse_json_object(text))
                except (SchemaError, ValueError):
                    if self.reject(
                        task, task_state, "invalid_review", "invalid_review", gate.gate_log
                    ):
                        return
                    break

                if review.verdict == "approved":
                    self.checkpoint()
                    mark_task_done(self._tasks_path(), task.id)
                    self.checkpoint()
                    try:
                        sha = commit_task(
                            self.worktree, task.id, task.title, self._tasks_path()
                        )
                    except (OSError, RuntimeError, ValueError) as error:
                        raise _RunFailure(f"commit_error: {error}") from error
                    task_state["status"] = "approved"
                    task_state["last_commit"] = sha
                    self.history(task_state, "approved", "approved", review.reason)
                    self.save()
                    return
                if review.verdict == "again":
                    if task_state["again_count"] < task_state["max_again"]:
                        task_state["again_count"] += 1
                        fix_prompt = review.fix_prompt
                        self.history(task_state, "again", "again", review.reason)
                        self.save()
                        continue
                    if self.reject(
                        task,
                        task_state,
                        "max_again_exhausted",
                        "max_again_exhausted",
                        gate.gate_log,
                    ):
                        return
                    break
                if self.reject(
                    task, task_state, review.reason, "denied", gate.gate_log
                ):
                    return
                break

    def _tasks_path(self) -> Path:
        path = Path(self.state["tasks_path"])
        if path.is_absolute():
            path = path.relative_to(Path(self.state["repo_root"]))
        return self.worktree.joinpath(*path.parts)

    def rollback_current(self, task_id: str | None) -> None:
        if task_id is None:
            return
        task = self.state["tasks"].get(task_id)
        if task and task["baseline_commit"] and task["status"] != "approved":
            rollback(self.worktree, task["baseline_commit"])

    def finish(self, status: str, exit_code: int, error: str | None) -> int:
        if status == "completed":
            self.state["current_task_id"] = None
        self.state["status"] = status
        self.state["exit_code"] = exit_code
        self.state["error"] = error
        self.state["finished_at"] = _now()
        self.save()
        write_report(
            self.state_dir / "RUN_REPORT.md",
            self.state,
            load_rejected(self.state_dir / "rejected.json"),
        )
        return exit_code

    def execute(self) -> int:
        try:
            for task_id, task_state in self.state["tasks"].items():
                task = _task_from_state(task_state)
                self.run_task(task)
            denied = any(task["denied_count"] for task in self.state["tasks"].values())
            return self.finish("completed", 1 if denied else 0, self.last_denial or None)
        except _StopRequested as stop:
            task_id = self.state["current_task_id"]
            self.rollback_current(task_id)
            if task_id in self.state["tasks"]:
                task = self.state["tasks"][task_id]
                task["status"] = "stopped"
                self.history(task, "stopped", None, f"STOP file: {stop}")
            denied = any(task["denied_count"] for task in self.state["tasks"].values())
            return self.finish("stopped", 1 if denied else 0, f"STOP file: {stop}")
        except _RunFailure as failure:
            task_id = self.state["current_task_id"]
            self.rollback_current(task_id)
            if task_id in self.state["tasks"]:
                task = self.state["tasks"][task_id]
                task["status"] = "failed"
                self.history(task, "infra_error", None, str(failure))
            return self.finish("failed", 3, str(failure))
        except Exception:
            task_id = self.state["current_task_id"]
            self.rollback_current(task_id)
            detail = _redact_evidence(traceback.format_exc())
            if task_id in self.state["tasks"]:
                task = self.state["tasks"][task_id]
                task["status"] = "failed"
                self.history(task, "infra_error", None, detail)
            return self.finish("failed", 4, detail)


def _task_from_state(task: dict[str, Any]) -> Any:
    return argparse.Namespace(id=task["task_id"], title=task["title"])


def _execute_run(state: dict[str, Any], config: Any, digest: str, state_dir: Path) -> int:
    return _TaskExecutor(state, config, digest, state_dir).execute()


def _retry_selection(
    tasks: list[Any], rejected: list[dict[str, Any]], requested: list[str] | None
) -> list[Any]:
    queue_ids = list(dict.fromkeys(entry["task_id"] for entry in rejected))
    ids = list(dict.fromkeys(requested)) if requested else queue_ids
    by_id = {task.id: task for task in tasks}
    if requested:
        for task_id in ids:
            task = by_id.get(task_id)
            if task_id not in queue_ids or task is None or task.checked:
                raise InputError(
                    f"retry task is absent from the pending rejected queue: {task_id}"
                )
    return [by_id[task_id] for task_id in ids if task_id in by_id and not by_id[task_id].checked]


def _run(arguments: argparse.Namespace, cwd: Path, *, retry: bool = False) -> int:
    repo_root = _repository_root(cwd)
    tasks_path = _input_path(arguments.tasks, repo_root, cwd, "tasks")
    config_path = _input_path(arguments.config, repo_root, cwd, "config")
    constitution_path = _input_path(arguments.constitution, repo_root, cwd, "constitution")
    try:
        config_data = parse_json_object(config_path.read_text(encoding="utf-8"))
        config = validate_config(config_data)
        digest = build_constitution_digest(constitution_path)
        tasks = parse_tasks(tasks_path)
    except (OSError, UnicodeError, SchemaError, ValueError) as error:
        raise InputError(str(error)) from error

    state_dir = _state_directory(arguments.state_dir, config.state_dir, repo_root, cwd)
    try:
        load_state(state_dir / "state.json")
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        raise InputError(f"invalid existing state.json: {error}") from error
    try:
        rejected = load_rejected(state_dir / "rejected.json")
    except (OSError, ValueError) as error:
        raise InputError(f"invalid existing rejected.json: {error}") from error

    if retry:
        selected = _retry_selection(tasks, rejected, arguments.task)
    else:
        selected = [task for task in tasks if not task.checked]
    if arguments.max_tasks:
        selected = selected[: arguments.max_tasks]
    if arguments.dry_run:
        if selected:
            print(f"Selected tasks ({len(selected)}):")
            for task in selected:
                print(task.id)
        else:
            print("No unchecked tasks selected.")
        return 0
    run_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
    branch = config.worktree.branch or f"speckit-orchestrator/{run_id}"
    worktree_target = (
        Path(config.worktree.path)
        if config.worktree.path
        else state_dir / "worktrees" / run_id
    )
    if selected:
        try:
            worktree, _ = create_worktree(
                repo_root, worktree_target, branch, config.worktree.base_ref
            )
        except (OSError, RuntimeError, ValueError) as error:
            raise InputError(f"unable to create worktree: {error}") from error
    else:
        worktree = (
            worktree_target
            if worktree_target.is_absolute()
            else repo_root / worktree_target
        ).resolve()

    state = _initialize_state(
        arguments,
        repo_root,
        worktree,
        branch,
        tasks_path,
        config_path,
        constitution_path,
        selected,
        config,
        mode="retry-rejected" if retry else "run",
    )
    state["run_id"] = run_id
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        save_state(state_dir / "state.json", state)
    except (OSError, ValueError) as error:
        raise InputError(f"unable to write initial state.json: {error}") from error
    if not selected:
        print("No unchecked tasks selected.")
        return _execute_run(state, config, digest, state_dir)
    print(f"Initialized run {run_id}")
    print(f"Worktree: {worktree}")
    print(f"Branch: {state['branch']}")
    print("Selected tasks: " + ", ".join(task.id for task in selected))
    return _execute_run(state, config, digest, state_dir)


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch a CLI command and return its contractual exit code."""
    parser = build_parser()
    try:
        arguments = parser.parse_args(argv)
    except SystemExit as error:
        if error.code == 2 and argv and argv[0] in {"run", "status", "retry-rejected"}:
            return 2
        raise
    try:
        if arguments.command == "status":
            return _status(arguments, _working_directory())
        if arguments.command == "run":
            return _run(arguments, _working_directory())
        return _run(arguments, _working_directory(), retry=True)
    except InputError as error:
        print(f"{arguments.command}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
