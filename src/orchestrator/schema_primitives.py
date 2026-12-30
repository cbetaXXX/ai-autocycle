"""Shared strict JSON primitives used by orchestrator contract validators."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any


class SchemaError(ValueError):
    """A validation error associated with a precise field path."""

    def __init__(self, path: str, message: str):
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")



def _join(parent: str, key: str) -> str:
    return f"{parent}.{key}" if parent else key


def _object(value: Any, path: str) -> dict[str, Any]:
    if type(value) is not dict:
        raise SchemaError(path or "$", "expected an object")
    return value


def _keys(
    value: Any,
    path: str,
    *,
    required: set[str] | frozenset[str] = frozenset(),
    optional: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    data = _object(value, path)
    for key in data:
        if type(key) is not str:
            raise SchemaError(path or "$", "object keys must be strings")
    allowed = required | optional
    for key in sorted(set(data) - allowed):
        raise SchemaError(_join(path, key), "unexpected field")
    for key in sorted(required - set(data)):
        raise SchemaError(_join(path, key), "missing required field")
    return data


def _string(value: Any, path: str, *, allow_empty: bool = False) -> str:
    if type(value) is not str:
        raise SchemaError(path, "expected a string")
    if not allow_empty and not value.strip():
        raise SchemaError(path, "must not be empty")
    return value


def _integer(
    value: Any,
    path: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if type(value) is not int:
        raise SchemaError(path, "expected an integer (not bool)")
    if minimum is not None and value < minimum:
        raise SchemaError(path, f"must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise SchemaError(path, f"must be <= {maximum}")
    return value


def _boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        raise SchemaError(path, "expected a boolean")
    return value


def _string_list(value: Any, path: str, *, allow_empty: bool = True) -> list[str]:
    if type(value) is not list:
        raise SchemaError(path, "expected an array of strings")
    if not allow_empty and not value:
        raise SchemaError(path, "must not be empty")
    for index, item in enumerate(value):
        _string(item, f"{path}[{index}]")
    return list(value)


def _nullable_string(value: Any, path: str) -> str | None:
    return None if value is None else _string(value, path)


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite number is forbidden: {value}")


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a raw JSON object, rejecting wrappers and non-finite numbers."""
    if type(text) is not str:
        raise SchemaError("$", "expected JSON text")
    try:
        value = json.loads(text, parse_constant=_reject_constant)
    except ValueError as error:
        raise SchemaError("$", f"invalid raw JSON object: {error}") from error
    return _object(value, "$")


def _relative_path(value: str, path: str) -> str:
    if PurePosixPath(value).is_absolute() or PureWindowsPath(value).root:
        raise SchemaError(path, "must be a relative path")
    return value



def _enum(value: Any, path: str, allowed: set[str]) -> str:
    result = _string(value, path)
    if result not in allowed:
        raise SchemaError(path, f"expected one of: {', '.join(sorted(allowed))}")
    return result


def _timestamp(value: Any, path: str) -> str:
    result = _string(value, path)
    normalized = result[:-1] + "+00:00" if result.endswith("Z") else result
    try:
        parsed = datetime.fromisoformat(normalized)
        offset = parsed.utcoffset()
    except ValueError as error:
        raise SchemaError(path, "expected an ISO 8601 UTC timestamp") from error
    if offset is None or offset != timedelta(0):
        raise SchemaError(path, "expected an ISO 8601 UTC timestamp")
    return result


def _absolute_path(value: Any, path: str) -> str:
    result = _string(value, path)
    if not (PurePosixPath(result).is_absolute() or PureWindowsPath(result).root):
        raise SchemaError(path, "must be an absolute path")
    return result
