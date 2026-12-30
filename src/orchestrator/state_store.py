"""Atomic persistence and strict validation for run state and rejected tasks."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from .schemas import parse_json_object, validate_rejected, validate_state


def _atomic_write_json(path: Path, data: Any) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def save_state(path: str | Path, state: Any) -> None:
    """Validate and atomically replace state.json."""
    validate_state(state)
    _atomic_write_json(Path(path), state)


def _is_absolute(value: str) -> bool:
    return bool(PurePosixPath(value).is_absolute() or PureWindowsPath(value).root)


def _normalize_legacy_paths(data: Any) -> Any:
    """Resolve schema-v1 relative input paths without rewriting the source."""
    if type(data) is not dict:
        return data
    repo_root = data.get("repo_root")
    if type(repo_root) is not str or not _is_absolute(repo_root):
        return data
    normalized = dict(data)
    for field in ("tasks_path", "config_path", "constitution_path"):
        value = data.get(field)
        if type(value) is str and value.strip() and not _is_absolute(value):
            normalized[field] = str((Path(repo_root) / value).resolve())
    return normalized


def load_state(path: str | Path) -> dict[str, Any]:
    """Load and validate state.json without modifying the source file."""
    state_path = Path(path)
    data = parse_json_object(state_path.read_text(encoding="utf-8"))
    return validate_state(_normalize_legacy_paths(data))


def load_rejected(path: str | Path) -> list[dict[str, Any]]:
    """Load the append-only rejected queue, treating a missing file as empty."""
    rejected_path = Path(path)
    try:
        text = rejected_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    try:
        data = json.loads(
            text,
            parse_constant=lambda value: (_ for _ in ()).throw(
                ValueError(f"non-finite number is forbidden: {value}")
            ),
        )
    except ValueError as error:
        raise ValueError(f"Invalid rejected.json: {error}") from error
    return validate_rejected(data)


def append_rejected(path: str | Path, entry: Any) -> None:
    """Validate one entry and atomically append it to the existing queue."""
    validate_rejected([entry])
    entries = [*load_rejected(path), entry]
    validate_rejected(entries)
    _atomic_write_json(Path(path), entries)


def _atomic_write_text(path: Path, text: str) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


_SENSITIVE = re.compile(
    r"(?i)(?:api[_-]?key|secret|access[_-]?token|auth[_-]?token|password|"
    r"passwd|private[_-]?key|token)\s*[:=]\s*[^\s,;]+"
)
_SECRET_TOKEN = re.compile(
    r"\b(?:AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{16,}|"
    r"token-[A-Za-z0-9_-]{12,})\b"
)


def _safe_text(value: Any) -> str:
    """Render report metadata without echoing credential-like values."""
    text = _SENSITIVE.sub("[REDACTED]", str(value))
    text = _SECRET_TOKEN.sub("[REDACTED]", text)
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _report_time(value: Any) -> datetime | None:
    if value is None:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(normalized)


def _last_reason(task: dict[str, Any]) -> str:
    history = task["history"]
    return _safe_text(history[-1]["reason"]) if history else "-"


def _render_report(
    state: dict[str, Any], rejected: list[dict[str, Any]], report_path: Path
) -> str:
    tasks = list(state["tasks"].values())
    approved = sum(task["status"] == "approved" for task in tasks)
    rejected_count = sum(task["denied_count"] > 0 for task in tasks)
    final_rejected = sum(task["status"] == "final_rejected" for task in tasks)
    failed = sum(task["status"] == "failed" for task in tasks)
    pending = sum(task["status"] == "pending" for task in tasks)
    processed = len(tasks) - pending
    started = _report_time(state["started_at"])
    finished = _report_time(state["finished_at"])
    duration = "-"
    if started is not None and finished is not None:
        duration = f"{(finished - started).total_seconds():g} seconds"

    lines = [
        "# Run Report",
        "",
        f"**Run ID:** {_safe_text(state['run_id'])}",
        f"**Mode:** {_safe_text(state['mode'])}",
        f"**Status:** {_safe_text(state['status'])}",
        f"**Started:** {_safe_text(state['started_at'])}",
        f"**Finished:** {_safe_text(state['finished_at'])}",
        f"**Duration:** {duration}",
        f"**Exit code:** {_safe_text(state['exit_code'])}",
        "",
        "## Summary",
        "",
        "| Processed | Approved | Rejected | Final rejected | Failed | Remaining |",
        "|---|---:|---:|---:|---:|---:|",
        f"| {processed} | {approved} | {rejected_count} | {final_rejected} | {failed} | {pending} |",
        "",
        "## Tasks",
        "",
        "| ID | Status | Again | Denied | Commit | Last reason |",
        "|---|---|---:|---:|---|---|",
    ]
    if tasks:
        for task in tasks:
            lines.append(
                f"| {_safe_text(task['task_id'])} | {_safe_text(task['status'])} "
                f"| {task['again_count']} | {task['denied_count']} "
                f"| {_safe_text(task['last_commit'] or '-')} | {_last_reason(task)} |"
            )
    else:
        lines.append("| - | - | 0 | 0 | - | No tasks selected. |")

    lines.extend(["", "## Rejections", ""])
    if rejected:
        lines.append("Entries are stored in `rejected.json`:")
        lines.append("")
        for entry in rejected:
            lines.append(
                f"- `{_safe_text(entry['task_id'])}` — "
                f"{_safe_text(entry['timestamp'])} — "
                f"`{_safe_text(entry['reason'])}`"
            )
    else:
        lines.append("No rejection entries.")

    reason = state["error"]
    if reason is None and state["status"] == "stopped":
        reason = f"Stopped by {_safe_text(state['stop_file'])}"
    lines.extend(
        [
            "",
            "## Error / stop reason",
            "",
            _safe_text(reason) if reason is not None else "None.",
            "",
            "## Paths",
            "",
            f"- **Repository:** `{_safe_text(state['repo_root'])}`",
            f"- **Worktree:** `{_safe_text(state['worktree_path'])}`",
            f"- **Branch:** `{_safe_text(state['branch'])}`",
            f"- **State directory:** `{_safe_text(report_path.parent)}`",
            f"- **Tasks:** `{_safe_text(state['tasks_path'])}`",
            f"- **Config:** `{_safe_text(state['config_path'])}`",
            f"- **Constitution:** `{_safe_text(state['constitution_path'])}`",
            f"- **Stop file:** `{_safe_text(state['stop_file'])}`",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(
    path: str | Path, state: Any, rejected: Any
) -> Path:
    """Validate and atomically write the human-readable run report."""
    validated_state = validate_state(state)
    validated_rejected = validate_rejected(rejected)
    report_path = Path(path)
    text = _render_report(validated_state, validated_rejected, report_path)
    _atomic_write_text(report_path, text)
    return report_path
