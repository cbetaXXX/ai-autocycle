"""Deterministic dependency extraction for supported manifest families."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from .schemas import Config


def _manifest_kind(path: str) -> str | None:
    name = PurePosixPath(path).name
    if name == "pyproject.toml":
        return "pyproject"
    if name.startswith("requirements"):
        return "requirements"
    if name in {"Cargo.toml", "Cargo.lock", "package.json", "go.mod", "go.sum"}:
        return {"Cargo.toml": "cargo", "Cargo.lock": "cargo_lock", "package.json": "npm", "go.mod": "go_mod", "go.sum": "go_sum"}[name]
    if name in {"package-lock.json", "npm-shrinkwrap.json"}:
        return "npm_lock"
    if name in {"pnpm-lock.yaml", "yarn.lock", "libs.versions.toml"}:
        return {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "libs.versions.toml": "version_catalog"}[name]
    if name.endswith(".csproj") or name == "Directory.Packages.props":
        return "dotnet"
    if name in {"build.gradle", "build.gradle.kts"}:
        return "gradle"
    return None


def _manifest_entries(diff: str) -> list[tuple[str, list[tuple[bool, str]]]]:
    manifests: dict[tuple[str, str], list[tuple[bool, str]]] = {}
    current: tuple[str, str] | None = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            current = None
        elif line.startswith("+++ "):
            value = line[4:].strip().strip('"')
            path = value[2:] if value.startswith("b/") else value
            kind = _manifest_kind(path)
            current = (path, kind) if kind else None
            if current:
                manifests.setdefault(current, [])
        elif current and line.startswith("+") and not line.startswith("+++"):
            manifests[current].append((True, line[1:]))
        elif current and line.startswith(" "):
            manifests[current].append((False, line[1:]))
    return [(kind, entries) for (_, kind), entries in manifests.items()]


def _comment(text: str) -> bool:
    return text.strip().startswith(("#", "//", "<!--"))


def _quoted(text: str) -> list[str]:
    return re.findall(r"['\"]([^'\"]+)['\"]", text)


def _toml_array_closed(text: str) -> bool:
    unquoted = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "", text)
    return "]" in unquoted.split("#", 1)[0]


def _python_name(value: str) -> str | None:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", value)
    return match.group(1) if match else None


def _extract_python(kind: str, entries: list[tuple[bool, str]]) -> set[str]:
    packages = set()
    section = ""
    in_dependencies = False
    for added, text in entries:
        stripped = text.strip()
        header = re.match(r"^\[(.+)\]$", stripped)
        if header:
            section = header.group(1)
            in_dependencies = False
            continue
        if section == "project":
            if re.match(r"dependencies\s*=", stripped):
                in_dependencies = True
            if not added and _toml_array_closed(stripped):
                in_dependencies = False
        if not added or _comment(text):
            continue
        if kind == "requirements":
            name = _python_name(stripped)
            if name and not stripped.startswith("-"):
                packages.add(name)
            continue
        poetry = section.startswith("tool.poetry") and section.endswith("dependencies")
        array_section = section in {"project.optional-dependencies", "dependency-groups"}
        if section == "project":
            if in_dependencies:
                for value in _quoted(stripped):
                    name = _python_name(value)
                    if name:
                        packages.add(name)
            if _toml_array_closed(stripped):
                in_dependencies = False
        elif poetry:
            match = re.match(r"([A-Za-z0-9._-]+)\s*=", stripped)
            if match and match.group(1) != "python":
                packages.add(match.group(1))
        elif array_section:
            for value in _quoted(stripped):
                name = _python_name(value)
                if name:
                    packages.add(name)
    return packages


def _extract_cargo(kind: str, entries: list[tuple[bool, str]]) -> set[str]:
    packages = set()
    section = ""
    for added, text in entries:
        stripped = text.strip()
        header = re.match(r"^\[(.+)\]$", stripped)
        if header:
            section = header.group(1).strip("[]")
            continue
        if not added or _comment(text):
            continue
        if kind == "cargo_lock" and section == "package":
            match = re.match(r"name\s*=\s*['\"]([^'\"]+)", stripped)
            if match:
                packages.add(match.group(1))
        elif kind == "cargo" and set(section.split(".")) & {
            "dependencies", "dev-dependencies", "build-dependencies"
        }:
            match = re.match(r"([A-Za-z0-9._-]+)\s*=", stripped)
            if match:
                packages.add(match.group(1))
    return packages


def _extract_npm(kind: str, entries: list[tuple[bool, str]]) -> set[str]:
    packages = set()
    in_dependencies = False
    sections = {"dependencies", "devDependencies", "optionalDependencies", "peerDependencies"}
    for added, text in entries:
        stripped = text.strip()
        if not added or _comment(text):
            if any(re.search(rf"['\"]{name}['\"]\s*:\s*\{{", stripped) for name in sections):
                in_dependencies = True
            if "}" in stripped:
                in_dependencies = False
            continue
        if kind == "npm":
            if any(re.search(rf"['\"]{name}['\"]\s*:\s*\{{", stripped) for name in sections):
                in_dependencies = True
            if in_dependencies:
                for name in re.findall(r"['\"]([^'\"]+)['\"]\s*:\s*['\"][^'\"]*['\"]", stripped):
                    if name not in sections:
                        packages.add(name)
            if "}" in stripped:
                in_dependencies = False
        elif kind == "npm_lock":
            for match in re.finditer(r"node_modules/((?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+)", stripped):
                packages.add(match.group(1))
        elif kind == "pnpm":
            match = re.match(
                r"/?((?:@[^/\s]+/)?[^/\s:@]+)@[^:\s]+:", stripped.strip("\"'")
            )
            if match:
                packages.add(match.group(1))
        elif kind == "yarn" and not text[:1].isspace() and "@" in stripped:
            for token in stripped.rstrip(":").split(","):
                token = token.strip().strip("\"'")
                version = token.find("@", 1) if token.startswith("@") else token.find("@")
                if version > 0:
                    packages.add(token[:version])
    return packages


def _extract_dotnet_gradle(kind: str, entries: list[tuple[bool, str]]) -> set[str]:
    packages = set()
    if kind == "dotnet":
        for added, text in entries:
            if added:
                packages.update(
                    re.findall(r"<Package(?:Reference|Version)\b[^>]*\bInclude\s*=\s*['\"]([^'\"]+)", text)
                )
        return packages
    if kind == "gradle":
        for added, text in entries:
            if added and re.search(r"\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly|classpath|kapt|ksp)\b", text):
                for value in _quoted(text):
                    parts = value.split(":")
                    if len(parts) >= 2:
                        packages.add(":".join(parts[:2]))
        return packages

    values: dict[str, dict[str, str]] = {}
    changed = set()
    alias = None
    for added, text in entries:
        start = re.match(r"\s*([A-Za-z0-9._-]+)\s*=\s*\{", text)
        if start:
            alias = start.group(1)
            values.setdefault(alias, {})
        if alias:
            for field, value in re.findall(r"(module|group|name)\s*=\s*['\"]([^'\"]+)['\"]", text):
                values[alias][field] = value
                if added:
                    changed.add(alias)
            if "}" in text:
                alias = None
    for name in changed:
        item = values[name]
        if "module" in item:
            packages.add(item["module"])
        elif "group" in item and "name" in item:
            packages.add(f"{item['group']}:{item['name']}")
    return packages


def _extract_go(kind: str, entries: list[tuple[bool, str]]) -> set[str]:
    packages = set()
    in_require = False
    for added, text in entries:
        stripped = text.strip()
        if stripped == "require (":
            in_require = True
            continue
        if stripped == ")":
            in_require = False
            continue
        if not added or _comment(text):
            continue
        if kind == "go_sum":
            fields = stripped.split()
            if len(fields) >= 2:
                packages.add(fields[0])
        elif in_require:
            fields = stripped.split()
            if fields:
                packages.add(fields[0])
        else:
            match = re.match(r"require\s+([^\s]+)", stripped)
            if match:
                packages.add(match.group(1))
    return packages


def _extract_packages(kind: str, entries: list[tuple[bool, str]]) -> set[str]:
    if kind in {"pyproject", "requirements"}:
        return _extract_python(kind, entries)
    if kind in {"cargo", "cargo_lock"}:
        return _extract_cargo(kind, entries)
    if kind in {"npm", "npm_lock", "pnpm", "yarn"}:
        return _extract_npm(kind, entries)
    if kind in {"dotnet", "gradle", "version_catalog"}:
        return _extract_dotnet_gradle(kind, entries)
    return _extract_go(kind, entries)


def _normalization_family(kind: str) -> str:
    if kind in {"pyproject", "requirements"}:
        return "python"
    if kind in {"npm", "npm_lock", "pnpm", "yarn"}:
        return "npm"
    return "other"


def _normalize_package(value: str, family: str) -> str:
    normalized = value.strip().lower()
    return re.sub(r"[-_.]+", "-", normalized) if family == "python" else normalized


def _task_tokens(task_text: str) -> set[str]:
    tokens = set(
        re.findall(
            r"(?<![A-Za-z0-9._/@-])[@A-Za-z0-9][A-Za-z0-9._/-]*", task_text
        )
    )
    tokens.update(
        re.findall(
            r"(?<![A-Za-z0-9._-])([A-Za-z0-9._-]+:[A-Za-z0-9._-]+)", task_text
        )
    )
    return {token.rstrip("._-/") for token in tokens if token.rstrip("._-/")}


def dependency_violation(diff: str, config: Config, task_text: str) -> str | None:
    """Return stable violation evidence, or None when every package is allowed."""
    tokens = _task_tokens(task_text)
    added = set()
    unapproved = set()
    for kind, entries in _manifest_entries(diff):
        family = _normalization_family(kind)
        packages = {_normalize_package(name, family) for name in _extract_packages(kind, entries)}
        allowed = {
            _normalize_package(name, family)
            for name in [*config.dependencies.approved, *tokens]
        }
        added.update(packages)
        unapproved.update(packages - allowed)
    if unapproved:
        return f"added={sorted(added)}; unapproved={sorted(unapproved)}"
    return None

