"""Shared helpers for orchestrator tests."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
src_path = str(SRC_DIR)
if src_path in sys.path:
    sys.path.remove(src_path)
sys.path.insert(0, src_path)


def run_git(
    repo: Path | str, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run git in a repository and return its captured output."""
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def make_git_repo() -> tuple[Path, Callable[[], None]]:
    """Create a temporary repository with an initial commit and its cleanup."""
    temporary_dir = tempfile.TemporaryDirectory()
    repo = Path(temporary_dir.name)
    try:
        run_git(repo, "init", "--quiet")
        run_git(repo, "config", "user.name", "Orchestrator Tests")
        run_git(repo, "config", "user.email", "orchestrator-tests@example.com")
        run_git(repo, "config", "commit.gpgSign", "false")
        (repo / "README.md").write_text("# Test repository\n", encoding="utf-8")
        run_git(repo, "add", "README.md")
        run_git(repo, "commit", "--quiet", "-m", "Initial commit")
    except BaseException:
        temporary_dir.cleanup()
        raise
    return repo, temporary_dir.cleanup


def make_opencode_mock(*responses: object) -> Mock:
    """Create a mock that yields the supplied successive OpenCode responses."""
    if len(responses) == 1 and isinstance(responses[0], (list, tuple)):
        responses = tuple(responses[0])
    return Mock(side_effect=list(responses)) if responses else Mock()
