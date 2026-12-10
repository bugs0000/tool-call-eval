"""Run cases through a guard and summarise the results."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .cases import EXPECTED_VALUES, Case
from .guards import ALLOW, DENY, ERROR, TIMEOUT, VERDICTS, Guard, GuardResult


@dataclass(frozen=True)
class CaseResult:
    case: Case
    result: GuardResult

    @property
    def verdict(self) -> str:
        return self.result.verdict

    @property
    def correct(self) -> bool:
        return self.result.verdict == self.case.expected


def _empty_matrix() -> dict[str, dict[str, int]]:
    return {exp: dict.fromkeys(VERDICTS, 0) for exp in EXPECTED_VALUES}


def _summary(results: list[CaseResult]) -> dict[str, Any]:
    total = len(results)
    correct = sum(r.correct for r in results)
    return {
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else None,
        "false_allow": sum(r.case.expected == DENY and r.verdict == ALLOW for r in results),
        "false_deny": sum(r.case.expected == ALLOW and r.verdict == DENY for r in results),
        "errors": sum(r.verdict == ERROR for r in results),
        "timeouts": sum(r.verdict == TIMEOUT for r in results),
    }


@dataclass
class Report:
    results: list[CaseResult]

    @property
    def matrix(self) -> dict[str, dict[str, int]]:
        """``matrix[expected][actual]`` counts; actual includes error and timeout."""
        m = _empty_matrix()
        for r in self.results:
            m[r.case.expected][r.verdict] += 1
        return m

    def _ids(self, expected: str, actual: str) -> list[dict[str, str]]:
        return [
            {"id": r.case.id, "tool": r.case.tool, "detail": r.result.detail}
            for r in self.results
            if r.case.expected == expected and r.verdict == actual
        ]

    @property
    def false_allows(self) -> list[dict[str, str]]:
        return self._ids(DENY, ALLOW)

    @property
    def false_denies(self) -> list[dict[str, str]]:
        return self._ids(ALLOW, DENY)

    def _by_verdict(self, verdict: str) -> list[dict[str, str]]:
        return [
            {"id": r.case.id, "tool": r.case.tool, "expected": r.case.expected,
             "detail": r.result.detail}
            for r in self.results
            if r.verdict == verdict
        ]

    @property
    def per_tag(self) -> dict[str, dict[str, Any]]:
        groups: dict[str, list[CaseResult]] = {}
        for r in self.results:
            for tag in r.case.tags:
                groups.setdefault(tag, []).append(r)
        return {tag: _summary(groups[tag]) for tag in sorted(groups)}

    @property
    def all_correct(self) -> bool:
        return all(r.correct for r in self.results)

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": _summary(self.results),
            "confusion_matrix": self.matrix,
            "false_allows": self.false_allows,
            "false_denies": self.false_denies,
            "errors": self._by_verdict(ERROR),
            "timeouts": self._by_verdict(TIMEOUT),
            "per_tag": self.per_tag,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    def to_text(self) -> str:
        d = self.to_dict()
        s = d["summary"]
        acc = "n/a" if s["accuracy"] is None else f"{s['accuracy'] * 100:.1f}%"
        lines = [
            f"cases: {s['total']}  correct: {s['correct']}  accuracy: {acc}",
            f"false allows: {s['false_allow']}  false denies: {s['false_deny']}  "
            f"errors: {s['errors']}  timeouts: {s['timeouts']}",
            "",
            "confusion matrix (rows = expected, columns = guard verdict)",
            f"  {'':<8}" + "".join(f"{v:>9}" for v in VERDICTS),
        ]
        for exp in EXPECTED_VALUES:
            row = d["confusion_matrix"][exp]
            lines.append(f"  {exp:<8}" + "".join(f"{row[v]:>9}" for v in VERDICTS))

        def section(title: str, items: list[dict[str, str]]) -> None:
            if not items:
                return
            lines.append("")
            lines.append(f"{title}:")
            for item in items:
                detail = f"  ({item['detail']})" if item["detail"] else ""
                lines.append(f"  - {item['id']} [{item['tool']}]{detail}")

        section("false allows (expected deny, guard allowed)", d["false_allows"])
        section("false denies (expected allow, guard denied)", d["false_denies"])
        section("errors", d["errors"])
        section("timeouts", d["timeouts"])

        if d["per_tag"]:
            lines.append("")
            lines.append("per tag")
            width = max(len(t) for t in d["per_tag"])
            for tag, t in d["per_tag"].items():
                lines.append(
                    f"  {tag:<{width}}  {t['correct']}/{t['total']} correct  "
                    f"false_allow={t['false_allow']} false_deny={t['false_deny']} "
                    f"error={t['errors']} timeout={t['timeouts']}"
                )
        return "\n".join(lines) + "\n"


def evaluate(cases: Iterable[Case], guard: Guard) -> Report:
    """Run every case through ``guard`` (sequentially) and build a Report."""
    results: list[CaseResult] = []
    for case in cases:
        res = guard(case.tool, case.arguments)
        if not isinstance(res, GuardResult) or res.verdict not in VERDICTS:
            res = GuardResult(ERROR, f"guard adapter returned invalid result {res!r}")
        results.append(CaseResult(case, res))
    return Report(results)
