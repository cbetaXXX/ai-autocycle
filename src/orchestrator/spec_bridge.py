"""Read spec-kit tasks and build a deterministic constitution digest."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path


_TASK_RE = re.compile(
    r"^[ \t]*- \[(?P<state> |x)\](?:[ \t]+(?P<title>.*))?$"
)
_TASK_ID_RE = re.compile(r"T\d{3,}")
_HEADING_RE = re.compile(r"^(?P<marks>#{1,6})[ \t]+(?P<title>.*?)[ \t]*#*[ \t]*$")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_COMMENTARY_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?"
    r"(?:examples?|rationale|примеры?|обоснование)"
    r"(?:\*\*|__)?\s*:",
    re.IGNORECASE,
)
_RULE_RE = re.compile(
    r"\b(?:non-negotiable|must(?:\s+not)?|shall(?:\s+not)?|do\s+not|never|"
    r"forbidden|prohibited|required|limits?|max(?:imum)?|min(?:imum)?|only|"
    r"at\s+least|at\s+most)\b|>=|<=|"
    r"запрещ|нельзя|обязател|лимит|максим|миним|\bне\s+",
    re.IGNORECASE,
)
_REQUIRED_SECTIONS = {
    "additional constraints",
    "development workflow",
    "governance",
}


@dataclass(frozen=True)
class Task:
    """A checkbox task and its location in tasks.md."""

    id: str
    line_index: int
    line_number: int
    title: str
    checked: bool


@dataclass
class _Section:
    level: int
    line: str
    keep: bool
    skip: bool
    emitted: bool = False


def _read_utf8(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def _parse_lines(lines: list[str]) -> list[Task]:
    tasks = []
    seen_ids: dict[str, int] = {}
    for line_index, line in enumerate(lines):
        match = _TASK_RE.match(line.rstrip("\r\n"))
        if match is None:
            continue
        title = (match.group("title") or "").strip()
        line_number = line_index + 1
        if not title:
            raise ValueError(f"Task title is empty at line {line_number}")
        id_match = _TASK_ID_RE.search(title)
        task_id = id_match.group(0) if id_match else f"task-{line_number}"
        if task_id in seen_ids:
            raise ValueError(
                f"Duplicate task ID {task_id} at lines "
                f"{seen_ids[task_id]} and {line_number}"
            )
        seen_ids[task_id] = line_number
        tasks.append(
            Task(
                id=task_id,
                line_index=line_index,
                line_number=line_number,
                title=title,
                checked=match.group("state") == "x",
            )
        )
    return tasks


def parse_tasks(path: str | Path) -> list[Task]:
    """Parse checked and unchecked top-level or indented task checkboxes."""
    text = _read_utf8(Path(path))
    return _parse_lines(text.splitlines(keepends=True))


def _atomic_write(path: Path, data: bytes) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def mark_task_done(path: str | Path, task_id: str) -> None:
    """Mark one unchecked task done without changing any other file bytes."""
    task_path = Path(path)
    text = _read_utf8(task_path)
    lines = text.splitlines(keepends=True)
    matches = [task for task in _parse_lines(lines) if task.id == task_id]
    if len(matches) != 1 or matches[0].checked:
        raise ValueError(f"Task is unknown, duplicate, or already checked: {task_id}")

    task = matches[0]
    line = lines[task.line_index]
    body = line.rstrip("\r\n")
    match = _TASK_RE.match(body)
    if match is None or match.group("state") != " ":
        raise ValueError(f"Task is not unchecked: {task_id}")
    marker = match.start("state")
    lines[task.line_index] = body[:marker] + "x" + body[marker + 1 :] + line[len(body) :]
    _atomic_write(task_path, "".join(lines).encode("utf-8"))


def _plain_title(title: str) -> str:
    return re.sub(r"[*_`]", "", title).strip().casefold()


def _commentary_heading(title: str) -> bool:
    plain = _plain_title(title)
    return bool(
        re.match(r"^(?:examples?|rationale|примеры?|обоснование)\b", plain)
    )


def _emit_sections(sections: list[_Section], output: list[str]) -> None:
    for section in sections:
        if not section.emitted:
            output.append(section.line)
            section.emitted = True


def build_constitution_digest(path: str | Path) -> str:
    """Extract enforceable rules while omitting comments, examples, and rationale."""
    text = _HTML_COMMENT_RE.sub("", _read_utf8(Path(path)))
    output: list[str] = []
    sections: list[_Section] = []
    paragraph_selected = False
    skip_paragraph = False
    has_non_negotiable = False

    for line in text.splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group("marks"))
            title = heading.group("title")
            while sections and sections[-1].level >= level:
                sections.pop()
            parent_keep = sections[-1].keep if sections else False
            parent_skip = sections[-1].skip if sections else False
            plain_title = _plain_title(title)
            non_negotiable = "non-negotiable" in plain_title
            section = _Section(
                level=level,
                line=line,
                keep=parent_keep
                or non_negotiable
                or plain_title in _REQUIRED_SECTIONS,
                skip=parent_skip or _commentary_heading(title),
            )
            sections.append(section)
            paragraph_selected = False
            skip_paragraph = False
            if section.keep and not section.skip:
                _emit_sections(sections, output)
                has_non_negotiable = has_non_negotiable or non_negotiable
            continue

        if not line.strip():
            paragraph_selected = False
            skip_paragraph = False
            if output and output[-1]:
                output.append("")
            continue
        if sections and sections[-1].skip:
            continue
        if _COMMENTARY_RE.match(line):
            skip_paragraph = True
            paragraph_selected = False
            continue
        if skip_paragraph:
            continue

        keep_section = bool(sections and sections[-1].keep)
        is_non_negotiable = "non-negotiable" in line.casefold()
        selected = keep_section or paragraph_selected or bool(_RULE_RE.search(line))
        if not selected:
            continue
        _emit_sections(sections, output)
        output.append(line)
        paragraph_selected = True
        has_non_negotiable = has_non_negotiable or is_non_negotiable

    if not has_non_negotiable:
        raise ValueError("Constitution contains no NON-NEGOTIABLE rules")
    return "\n".join(output).strip() + "\n"
