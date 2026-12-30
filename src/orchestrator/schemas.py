"""Strict, dependency-free validation for orchestrator JSON contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from .schema_primitives import (
    SchemaError,
    _absolute_path,
    _boolean,
    _enum,
    _integer,
    _join,
    _keys,
    _nullable_string,
    _object,
    _relative_path,
    _string,
    _string_list,
    _timestamp,
    parse_json_object,
)


@dataclass(frozen=True)
class ModelsConfig:
    router: str


@dataclass(frozen=True)
class LimitsConfig:
    max_again: int
    max_denied: int


@dataclass(frozen=True)
class DependenciesConfig:
    approved: list[str]


@dataclass(frozen=True)
class AudioDomainConfig:
    enabled: bool
    markers: list[str]


@dataclass(frozen=True)
class GatesConfig:
    audio_domain: AudioDomainConfig


@dataclass(frozen=True)
class WorktreeConfig:
    base_ref: str
    path: str | None
    branch: str | None


@dataclass(frozen=True)
class Config:
    models: ModelsConfig
    routes: dict[str, str]
    limits: LimitsConfig
    dependencies: DependenciesConfig
    gates: GatesConfig
    timeout_seconds: int
    opencode_bin: str
    worktree: WorktreeConfig
    state_dir: str


@dataclass(frozen=True)
class RouterDecision:
    executor: str
    reviewer: str
    gate: list[list[str]]
    scope_files: list[str]
    max_again: int
    max_denied: int


@dataclass(frozen=True)
class ReviewerDecision:
    verdict: str
    fix_prompt: str
    reason: str



def validate_config(data: Any) -> Config:
    """Validate config.json and apply documented defaults."""
    root = _keys(
        data,
        "",
        required={"models", "routes", "limits"},
        optional={
            "dependencies",
            "gates",
            "timeout_seconds",
            "opencode_bin",
            "worktree",
            "state_dir",
        },
    )
    models = _keys(root["models"], "models", required={"router"})
    router_model = _string(models["router"], "models.router")

    raw_routes = _object(root["routes"], "routes")
    if not raw_routes:
        raise SchemaError("routes", "must not be empty")
    routes = {}
    for name, model in raw_routes.items():
        name_path = _join("routes", name) if type(name) is str else "routes"
        _string(name, name_path)
        routes[name] = _string(model, name_path)

    limits = _keys(
        root["limits"], "limits", required={"max_again", "max_denied"}
    )
    max_again = _integer(limits["max_again"], "limits.max_again", minimum=1)
    max_denied = _integer(limits["max_denied"], "limits.max_denied", minimum=1)

    dependencies = _keys(
        root.get("dependencies", {}), "dependencies", optional={"approved"}
    )
    approved = _string_list(
        dependencies.get("approved", []), "dependencies.approved"
    )

    gates = _keys(root.get("gates", {}), "gates", optional={"audio_domain"})
    audio = _keys(
        gates.get("audio_domain", {}),
        "gates.audio_domain",
        optional={"enabled", "markers"},
    )
    audio_enabled = _boolean(
        audio.get("enabled", False), "gates.audio_domain.enabled"
    )
    markers = _string_list(
        audio.get("markers", []), "gates.audio_domain.markers"
    )
    if audio_enabled and not markers:
        raise SchemaError(
            "gates.audio_domain.markers", "must not be empty when the gate is enabled"
        )

    timeout = _integer(
        root.get("timeout_seconds", 1800), "timeout_seconds", minimum=1
    )
    opencode_bin = _string(root.get("opencode_bin", "opencode"), "opencode_bin")

    worktree = _keys(
        root.get("worktree", {}),
        "worktree",
        optional={"base_ref", "path", "branch"},
    )
    base_ref = _string(worktree.get("base_ref", "HEAD"), "worktree.base_ref")
    worktree_path = _nullable_string(worktree.get("path"), "worktree.path")
    branch = _nullable_string(worktree.get("branch"), "worktree.branch")
    if worktree_path is not None:
        _relative_path(worktree_path, "worktree.path")
    state_dir = _string(
        root.get("state_dir", ".speckit-orchestrator"), "state_dir"
    )
    _relative_path(state_dir, "state_dir")

    return Config(
        models=ModelsConfig(router_model),
        routes=routes,
        limits=LimitsConfig(max_again, max_denied),
        dependencies=DependenciesConfig(approved),
        gates=GatesConfig(AudioDomainConfig(audio_enabled, markers)),
        timeout_seconds=timeout,
        opencode_bin=opencode_bin,
        worktree=WorktreeConfig(base_ref, worktree_path, branch),
        state_dir=state_dir,
    )



def _scope_path(value: str, path: str) -> str:
    if "\x00" in value or "\\" in value:
        raise SchemaError(path, "must be a safe POSIX path without backslashes")
    if (
        PurePosixPath(value).is_absolute()
        or PureWindowsPath(value).drive
        or ".." in PurePosixPath(value).parts
    ):
        raise SchemaError(path, "must be relative and contain no '..' segment")
    return value


def _previous_limit(effective_limits: Any, field: str) -> int | None:
    if effective_limits is None:
        return None
    if isinstance(effective_limits, Mapping):
        return effective_limits.get(field)
    return getattr(effective_limits, field, None)


def validate_router(
    data: Any, config: Config, effective_limits: Any = None
) -> RouterDecision:
    """Validate a router response against routes and effective task limits."""
    if type(config) is dict:
        config = validate_config(config)
    if not isinstance(config, Config):
        raise SchemaError("config", "expected a validated Config")
    root = _keys(
        data,
        "",
        required={
            "executor",
            "reviewer",
            "gate",
            "scope_files",
            "max_again",
            "max_denied",
        },
    )
    executor = _string(root["executor"], "executor")
    reviewer = _string(root["reviewer"], "reviewer")
    if executor not in config.routes:
        raise SchemaError("executor", "route does not exist in config.routes")
    if reviewer not in config.routes:
        raise SchemaError("reviewer", "route does not exist in config.routes")

    raw_gate = root["gate"]
    if type(raw_gate) is not list or not raw_gate:
        raise SchemaError("gate", "must be a non-empty array of argv arrays")
    gate = [
        _string_list(argv, f"gate[{index}]", allow_empty=False)
        for index, argv in enumerate(raw_gate)
    ]

    scope_files = _string_list(
        root["scope_files"], "scope_files", allow_empty=False
    )
    for index, value in enumerate(scope_files):
        _scope_path(value, f"scope_files[{index}]")

    limits = {}
    for field in ("max_again", "max_denied"):
        maximum = getattr(config.limits, field)
        previous = _previous_limit(effective_limits, field)
        if previous is not None:
            maximum = min(maximum, previous)
        limits[field] = _integer(
            root[field], field, minimum=1, maximum=maximum
        )

    return RouterDecision(
        executor=executor,
        reviewer=reviewer,
        gate=gate,
        scope_files=scope_files,
        max_again=limits["max_again"],
        max_denied=limits["max_denied"],
    )



def validate_reviewer(data: Any) -> ReviewerDecision:
    """Validate the strict three-field reviewer contract."""
    root = _keys(data, "", required={"verdict", "fix_prompt", "reason"})
    verdict = _enum(root["verdict"], "verdict", {"approved", "again", "denied"})
    fix_prompt = _string(root["fix_prompt"], "fix_prompt", allow_empty=True)
    reason = _string(root["reason"], "reason")
    if verdict == "again" and not fix_prompt.strip():
        raise SchemaError("fix_prompt", "must not be empty for verdict 'again'")
    if verdict != "again" and fix_prompt != "":
        raise SchemaError("fix_prompt", "must be empty unless verdict is 'again'")
    return ReviewerDecision(verdict, fix_prompt, reason)


_STATE_REQUIRED = {
    "schema_version", "run_id", "mode", "status", "started_at", "updated_at",
    "finished_at", "repo_root", "worktree_path", "branch", "tasks_path",
    "config_path", "constitution_path", "stop_file", "run_options",
    "current_task_id", "exit_code", "error", "tasks",
}
_TASK_REQUIRED = {
    "task_id", "line_number", "title", "status", "again_count", "denied_count",
    "max_again", "max_denied", "baseline_commit", "last_commit", "history",
}
_HISTORY_REQUIRED = {"timestamp", "event", "verdict", "reason"}
_REJECTED_REQUIRED = {
    "task_id", "verdict", "reason", "again_count", "denied_count", "timestamp",
    "diff", "gate_log", "last_prompt",
}


def _validate_history(value: Any, path: str) -> None:
    if type(value) is not list:
        raise SchemaError(path, "expected an array")
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        history = _keys(item, item_path, required=_HISTORY_REQUIRED)
        _timestamp(history["timestamp"], f"{item_path}.timestamp")
        _enum(
            history["event"],
            f"{item_path}.event",
            {
                "router_selected", "again", "denied", "gate_failed", "invalid_review",
                "max_again_exhausted", "max_denied_reached", "approved", "infra_error",
                "stopped", "retry_reset",
            },
        )
        verdict = history["verdict"]
        if verdict is not None:
            _enum(verdict, f"{item_path}.verdict", {"approved", "again", "denied"})
        _string(history["reason"], f"{item_path}.reason")


def _validate_task(
    value: Any, path: str, task_key: str, global_limits: dict[str, int]
) -> None:
    task = _keys(value, path, required=_TASK_REQUIRED)
    if _string(task["task_id"], f"{path}.task_id") != task_key:
        raise SchemaError(f"{path}.task_id", "must match its tasks dictionary key")
    _integer(task["line_number"], f"{path}.line_number", minimum=1)
    _string(task["title"], f"{path}.title")
    _enum(
        task["status"],
        f"{path}.status",
        {"pending", "running", "approved", "denied", "final_rejected", "failed", "stopped"},
    )
    _integer(task["again_count"], f"{path}.again_count", minimum=0)
    _integer(task["denied_count"], f"{path}.denied_count", minimum=0)
    for field in ("max_again", "max_denied"):
        if task[field] is not None:
            _integer(
                task[field], f"{path}.{field}", minimum=1, maximum=global_limits[field]
            )
    for field in ("baseline_commit", "last_commit"):
        _nullable_string(task[field], f"{path}.{field}")
    _validate_history(task["history"], f"{path}.history")


def validate_state(data: Any) -> dict[str, Any]:
    """Validate every field of state.json without modifying it."""
    root = _keys(data, "", required=_STATE_REQUIRED)
    version = _integer(root["schema_version"], "schema_version")
    if version != 1:
        raise SchemaError("schema_version", "must be 1")
    _string(root["run_id"], "run_id")
    _enum(root["mode"], "mode", {"run", "retry-rejected"})
    _enum(root["status"], "status", {"running", "completed", "stopped", "failed"})
    _timestamp(root["started_at"], "started_at")
    _timestamp(root["updated_at"], "updated_at")
    if root["finished_at"] is not None:
        _timestamp(root["finished_at"], "finished_at")
    for field in (
        "repo_root",
        "worktree_path",
        "tasks_path",
        "config_path",
        "constitution_path",
        "stop_file",
    ):
        _absolute_path(root[field], field)
    _string(root["branch"], "branch")

    options = _keys(
        root["run_options"],
        "run_options",
        required={"max_tasks", "timeout_seconds", "max_again", "max_denied"},
    )
    if options["max_tasks"] is not None:
        _integer(options["max_tasks"], "run_options.max_tasks", minimum=1)
    _integer(options["timeout_seconds"], "run_options.timeout_seconds", minimum=1)
    global_limits = {}
    for field in ("max_again", "max_denied"):
        global_limits[field] = _integer(
            options[field], f"run_options.{field}", minimum=1
        )
    _nullable_string(root["current_task_id"], "current_task_id")
    if root["exit_code"] is not None:
        _integer(root["exit_code"], "exit_code")
    if root["error"] is not None:
        _string(root["error"], "error", allow_empty=True)

    tasks = _object(root["tasks"], "tasks")
    for task_key, value in tasks.items():
        if type(task_key) is not str or not task_key.strip():
            raise SchemaError("tasks", "task keys must be non-empty strings")
        _validate_task(value, f"tasks.{task_key}", task_key, global_limits)
    return root


def validate_rejected(data: Any) -> list[dict[str, Any]]:
    """Validate the complete rejected.json queue."""
    if type(data) is not list:
        raise SchemaError("$", "expected an array of rejected entries")
    for index, item in enumerate(data):
        path = f"[{index}]"
        entry = _keys(item, path, required=_REJECTED_REQUIRED)
        _string(entry["task_id"], f"{path}.task_id")
        if _string(entry["verdict"], f"{path}.verdict") != "denied":
            raise SchemaError(f"{path}.verdict", "must be 'denied'")
        _string(entry["reason"], f"{path}.reason")
        _integer(entry["again_count"], f"{path}.again_count", minimum=0)
        _integer(entry["denied_count"], f"{path}.denied_count", minimum=1)
        _timestamp(entry["timestamp"], f"{path}.timestamp")
        for field in ("diff", "gate_log", "last_prompt"):
            _string(entry[field], f"{path}.{field}", allow_empty=True)
    return data
