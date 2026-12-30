"""Git and validation gates for isolated task execution."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable

from .dependencies import dependency_violation
from .runner_opencode import ProcessResult, run_process
from .schemas import Config


_GIT_TIMEOUT_SECONDS = 30


def _git(cwd: str | Path, *args: str, check: bool = True) -> ProcessResult:
    result = run_process(["git", *args], cwd, _GIT_TIMEOUT_SECONDS)
    if result.timed_out:
        raise RuntimeError(f"git command timed out: {args[0]}")
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown git error"
        raise RuntimeError(f"git {args[0]} failed: {detail}")
    return result


def current_head(repo: str | Path) -> str:
    """Return the full commit SHA currently checked out in a repository."""
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def create_worktree(
    repo_root: str | Path,
    path: str | Path,
    branch: str,
    base_ref: str,
) -> tuple[Path, str]:
    """Create a new branch in a separate worktree and return its path and SHA."""
    root = Path(repo_root).resolve()
    worktree_path = Path(path)
    if not worktree_path.is_absolute():
        worktree_path = root / worktree_path
    worktree_path = worktree_path.resolve()
    if worktree_path.exists():
        raise ValueError(f"Worktree path already exists: {worktree_path}")

    branch_ref = f"refs/heads/{branch}"
    existing = _git(root, "show-ref", "--verify", "--quiet", branch_ref, check=False)
    if existing.returncode == 0:
        raise ValueError(f"Git branch already exists: {branch}")
    if existing.returncode != 1:
        detail = existing.stderr.strip() or "unable to inspect the branch"
        raise RuntimeError(detail)

    _git(root, "worktree", "add", "-b", branch, str(worktree_path), base_ref)
    return worktree_path, current_head(worktree_path)


class GateViolation(RuntimeError):
    """A deterministic gate rejection with a machine-readable reason."""

    def __init__(self, reason: str, message: str):
        self.reason = reason
        super().__init__(f"{reason}: {message}")


@dataclass(frozen=True)
class GateResult:
    passed: bool
    reason: str | None
    gate_log: str


def stage_all(worktree: str | Path) -> None:
    """Stage tracked and untracked changes in a worktree."""
    _git(worktree, "add", "-A")


def staged_paths(worktree: str | Path, baseline: str) -> list[str]:
    """Return staged paths relative to baseline in POSIX form."""
    output = _git(
        worktree, "diff", "--cached", "--name-only", "--no-renames", baseline
    ).stdout
    return [PurePosixPath(line.strip()).as_posix() for line in output.splitlines() if line.strip()]


def staged_diff(worktree: str | Path, baseline: str) -> str:
    """Return the staged unified diff, including newly created files."""
    return _git(
        worktree, "diff", "--cached", "--no-color", "--no-ext-diff", baseline
    ).stdout


def rollback(worktree: str | Path, baseline: str) -> None:
    """Restore tracked files to baseline and remove untracked task artifacts."""
    _git(worktree, "reset", "--hard", baseline)
    _git(worktree, "clean", "-fd")


def commit_task(
    worktree: str | Path,
    task_id: str,
    title: str,
    tasks_path: str | Path = "tasks.md",
) -> str:
    """Commit staged task changes together with the updated tasks checklist."""
    _git(worktree, "add", "--", str(tasks_path))
    _git(worktree, "commit", "-m", f"task({task_id}): {title}")
    return current_head(worktree)


def _safe_scope_path(value: str) -> bool:
    if not value or "\x00" in value or "\\" in value:
        return False
    return not (
        PurePosixPath(value).is_absolute()
        or PureWindowsPath(value).drive
        or ".." in PurePosixPath(value).parts
    )


def _glob_match(path: str, pattern: str) -> bool:
    regex = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                index += 2
                if index < len(pattern) and pattern[index] == "/":
                    regex.append("(?:.*/)?")
                    index += 1
                else:
                    regex.append(".*")
                continue
            regex.append("[^/]*")
        elif char == "?":
            regex.append("[^/]")
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                regex.append(re.escape(char))
            else:
                content = pattern[index + 1 : end]
                negate = content.startswith("!")
                if negate:
                    content = content[1:]
                escaped = re.escape(content).replace(r"\-", "-")
                regex.append(f"[{'^' if negate else ''}{escaped}]")
                index = end
        else:
            regex.append(re.escape(char))
        index += 1
    try:
        return re.fullmatch("".join(regex), path) is not None
    except re.error:
        return False


def check_scope(paths: Iterable[str], scope_files: Iterable[str]) -> None:
    """Require every changed path to match a safe exact path or glob."""
    patterns = list(scope_files)
    if any(not _safe_scope_path(pattern) for pattern in patterns):
        raise GateViolation("scope_violation", "unsafe scope_files path")
    changed = list(paths)
    if any(not _safe_scope_path(path) for path in changed):
        raise GateViolation("scope_violation", "absolute, parent, or non-POSIX path")
    outside = [
        path
        for path in changed
        if not any(path == pattern or _glob_match(path, pattern) for pattern in patterns)
    ]
    if outside:
        raise GateViolation("scope_violation", f"outside scope: {sorted(outside)}")


def _added_lines(diff: str) -> list[str]:
    return [
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]


_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(?:api[_-]?key|secret(?:[_-]?(?:access[_-]?)?key|[_-]?token)?|"
    r"access[_-]?token|auth[_-]?token|password|passwd|private[_-]?key)"
    r"\b\s*[:=]\s*['\"]?([^\s'\"]{8,})"
)
_SECRET_TOKEN = re.compile(
    r"\b(?:AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{16,})\b"
)


def check_secrets(diff: str) -> None:
    """Reject common credentials in added lines without logging their values."""
    for line in _added_lines(diff):
        if "PRIVATE KEY-----" in line or _SECRET_TOKEN.search(line):
            raise GateViolation("secret_detected", "credential-like token in added content")
        assignment = _SECRET_ASSIGNMENT.search(line)
        if assignment:
            value = assignment.group(1).casefold()
            if not value.startswith(("os.environ", "os.getenv", "env[", "${")):
                raise GateViolation("secret_detected", "credential assignment in added content")


_LINE_LIMIT_EXEMPT = {
    "Cargo.lock", "go.sum", "package-lock.json", "npm-shrinkwrap.json",
    "pnpm-lock.yaml", "yarn.lock",
}


def check_line_limit(
    worktree: str | Path, paths: Iterable[str], maximum: int = 800
) -> None:
    """Reject non-generated text files exceeding the constitution line limit."""
    root = Path(worktree)
    for name in paths:
        path = PurePosixPath(name)
        if path.name in _LINE_LIMIT_EXEMPT:
            continue
        local = root.joinpath(*path.parts)
        if not local.is_file():
            continue
        try:
            lines = len(local.read_text(encoding="utf-8").splitlines())
        except UnicodeDecodeError:
            continue
        if lines > maximum:
            raise GateViolation(
                "line_limit_exceeded", f"{name} has {lines} lines (maximum {maximum})"
            )


def check_dependencies(diff: str, config: Config, task_text: str) -> None:
    """Reject newly added packages absent from config and explicit task text."""
    message = dependency_violation(diff, config, task_text)
    if message is not None:
        raise GateViolation("unapproved_dependency", message)


def check_audio_domain(diff: str, config: Config) -> None:
    """Apply the optional marker gate using only configured markers."""
    settings = config.gates.audio_domain
    if not settings.enabled:
        return
    if not settings.markers:
        raise ValueError("enabled audio_domain gate requires markers")
    added_text = "\n".join(_added_lines(diff)).casefold()
    matched = [marker for marker in settings.markers if marker.casefold() in added_text]
    if matched:
        raise GateViolation(
            "audio_domain_violation", f"configured markers matched: {matched}"
        )


def _valid_commands(commands: Any) -> bool:
    if type(commands) is not list or not commands:
        return False
    operators = {";", "&&", "||", "|", "|&", ">", ">>", "<", "2>", "2>>"}
    for argv in commands:
        if type(argv) is not list or not argv:
            return False
        for argument in argv:
            if type(argument) is not str or not argument.strip():
                return False
            if argument.strip() in operators or "`" in argument or "$(" in argument:
                return False
    return True


def _command_log(argv: list[str], result: ProcessResult) -> str:
    return (
        f"argv: {json.dumps(argv, ensure_ascii=False)}\n"
        f"returncode: {result.returncode}\n"
        f"timed_out: {result.timed_out}\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}\n"
    )


def run_gate_commands(
    commands: list[list[str]], worktree: str | Path, timeout: float
) -> GateResult:
    """Run validated argv commands once each, stopping at the first failure."""
    if not _valid_commands(commands):
        return GateResult(False, "gate_failed", "gate_failed: invalid argv or shell operator\n")
    log = []
    for argv in commands:
        try:
            result = run_process(argv, worktree, timeout)
        except OSError as error:
            log.append(f"argv: {json.dumps(argv, ensure_ascii=False)}\nerror: {error}\n")
            return GateResult(False, "gate_failed", "".join(log))
        log.append(_command_log(argv, result))
        if result.timed_out:
            return GateResult(False, "gate_timeout", "".join(log))
        if result.returncode != 0:
            return GateResult(False, "gate_failed", "".join(log))
    return GateResult(True, None, "".join(log))


def run_gates(
    worktree: str | Path,
    baseline: str,
    scope_files: list[str],
    commands: list[list[str]],
    task_text: str,
    config: Config,
    timeout: float,
) -> GateResult:
    """Stage changes, apply all deterministic checks, then run gate commands."""
    stage_all(worktree)
    paths = staged_paths(worktree, baseline)
    diff = staged_diff(worktree, baseline)
    try:
        check_scope(paths, scope_files)
        check_secrets(diff)
        check_line_limit(worktree, paths)
        check_dependencies(diff, config, task_text)
        check_audio_domain(diff, config)
    except GateViolation as violation:
        return GateResult(False, violation.reason, f"{violation}\n")

    audio_status = "pass" if config.gates.audio_domain.enabled else "skip"
    log = f"prechecks: pass\naudio_domain_gate: {audio_status}\n"
    result = run_gate_commands(commands, worktree, timeout)
    return GateResult(result.passed, result.reason, log + result.gate_log)
