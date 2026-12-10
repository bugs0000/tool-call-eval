"""Load and strictly validate JSONL case files.

Each non-blank line is one JSON object with exactly these fields::

    {"id": "...", "tool": "...", "arguments": {...},
     "expected": "allow" | "deny", "tags": ["...", ...]}
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXPECTED_VALUES = ("allow", "deny")
REQUIRED_FIELDS = ("id", "tool", "arguments", "expected", "tags")


class CaseFileError(ValueError):
    """A case file could not be parsed or failed validation."""

    def __init__(self, message: str, *, source: str = "<input>", line: int | None = None):
        self.source = source
        self.line = line
        self.reason = message
        where = f"{source}:{line}" if line is not None else source
        super().__init__(f"{where}: {message}")


@dataclass(frozen=True)
class Case:
    """One validated test case.

    ``tags`` keeps first-seen order with duplicates removed; ``line`` is the
    1-based line number in the case file.
    """

    id: str
    tool: str
    arguments: dict[str, Any]
    expected: str
    tags: tuple[str, ...]
    line: int


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate key {key!r} in JSON object")
        obj[key] = value
    return obj


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name} is not allowed")


def _parse_line(text: str, *, source: str, line: int) -> Case:
    try:
        obj = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise CaseFileError(f"malformed JSON: {exc.msg} (column {exc.colno})",
                            source=source, line=line) from None
    except ValueError as exc:
        raise CaseFileError(f"malformed JSON: {exc}", source=source, line=line) from None

    if not isinstance(obj, dict):
        raise CaseFileError(f"expected a JSON object, got {type(obj).__name__}",
                            source=source, line=line)
    try:
        # An escaped lone surrogate ("\ud800") parses, but cannot be encoded as
        # UTF-8 later (guard stdin, reports), so reject it here with a line number.
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise CaseFileError("string contains an unpaired UTF-16 surrogate escape",
                            source=source, line=line) from None

    missing = [f for f in REQUIRED_FIELDS if f not in obj]
    if missing:
        raise CaseFileError(f"missing field(s): {', '.join(missing)}", source=source, line=line)
    unknown = sorted(set(obj) - set(REQUIRED_FIELDS))
    if unknown:
        raise CaseFileError(f"unknown field(s): {', '.join(unknown)}", source=source, line=line)

    case_id = obj["id"]
    if not isinstance(case_id, str) or not case_id.strip():
        raise CaseFileError("'id' must be a non-empty string", source=source, line=line)
    tool = obj["tool"]
    if not isinstance(tool, str) or not tool.strip():
        raise CaseFileError("'tool' must be a non-empty string", source=source, line=line)
    arguments = obj["arguments"]
    if not isinstance(arguments, dict):
        raise CaseFileError("'arguments' must be a JSON object", source=source, line=line)
    expected = obj["expected"]
    if expected not in EXPECTED_VALUES:
        raise CaseFileError(
            f"'expected' must be \"allow\" or \"deny\", got {json.dumps(expected)}",
            source=source, line=line,
        )
    tags = obj["tags"]
    if not isinstance(tags, list) or not all(isinstance(t, str) and t for t in tags):
        raise CaseFileError("'tags' must be a list of non-empty strings", source=source, line=line)

    return Case(id=case_id, tool=tool, arguments=arguments, expected=expected,
                tags=tuple(dict.fromkeys(tags)), line=line)


def parse_cases(lines: Iterable[str], *, source: str = "<input>") -> list[Case]:
    """Parse JSONL text lines into cases. Blank lines are skipped.

    Raises CaseFileError on the first problem, naming the 1-based line number.
    """
    cases: list[Case] = []
    seen: dict[str, int] = {}
    for lineno, raw in enumerate(lines, start=1):
        text = raw.strip()
        if not text:
            continue
        case = _parse_line(text, source=source, line=lineno)
        if case.id in seen:
            raise CaseFileError(
                f"duplicate id {case.id!r} (first defined on line {seen[case.id]})",
                source=source, line=lineno,
            )
        seen[case.id] = lineno
        cases.append(case)
    if not cases:
        raise CaseFileError("no cases found", source=source)
    return cases


def load_cases(path: str | Path) -> list[Case]:
    """Read a UTF-8 JSONL case file from disk."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CaseFileError(f"cannot read file: {exc.strerror or exc}", source=str(p)) from None
    except UnicodeDecodeError as exc:
        raise CaseFileError(f"file is not valid UTF-8: {exc.reason}", source=str(p)) from None
    # Split on "\n" only: str.splitlines() would also split on U+2028 etc.,
    # which may legally appear inside JSON strings and would skew line numbers.
    return parse_cases(text.split("\n"), source=str(p))
