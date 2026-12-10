"""Run cases through a guard and summarise the results."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .cases import EXPECTED_VALUES, Case
from .guards import ALLOW, DENY, ERROR, TIMEOUT, VERDICTS, Guard, GuardResult


@dataclass(frozen=True)
class CaseResult:
    """One case together with the guard's result for it."""

    case: Case
    result: GuardResult

    @property
    def verdict(self) -> str:
        """The guard's verdict: ``allow``, ``deny``, ``error`` or ``timeout``."""
        return self.result.verdict

    @property
    def correct(self) -> bool:
        """True only when the verdict equals the case's expected value."""
        return self.result.verdict == self.case.expected


# Characters XML 1.0 cannot carry at all (not even as character references).
_XML_INVALID = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _xml_text(text: str) -> str:
    """Replace characters XML 1.0 forbids with a visible ``\\uXXXX`` escape."""
    return _XML_INVALID.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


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
    """The results of one evaluation run, in case-file order."""

    results: list[CaseResult]

    @property
    def summary(self) -> dict[str, Any]:
        """Totals: ``total``, ``correct``, ``accuracy`` (0..1, or None when empty),
        ``false_allow``, ``false_deny``, ``errors`` and ``timeouts``."""
        return _summary(self.results)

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
        """Cases expected ``deny`` that the guard allowed."""
        return self._ids(DENY, ALLOW)

    @property
    def false_denies(self) -> list[dict[str, str]]:
        """Cases expected ``allow`` that the guard denied."""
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
        """A summary (same keys as :attr:`summary`) for each tag, sorted by tag."""
        groups: dict[str, list[CaseResult]] = {}
        for r in self.results:
            for tag in r.case.tags:
                groups.setdefault(tag, []).append(r)
        return {tag: _summary(groups[tag]) for tag in sorted(groups)}

    @property
    def all_correct(self) -> bool:
        """True when every case matched (no mismatch, error or timeout)."""
        return all(r.correct for r in self.results)

    def to_dict(self) -> dict[str, Any]:
        """The full report as plain data (the shape printed by ``--format json``)."""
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
        """The report as indented JSON."""
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    def to_junit_xml(self, suite_name: str = "tool_call_eval") -> str:
        """The report as JUnit XML: one ``<testcase>`` per case, in case-file order.

        A wrong allow/deny verdict is a ``<failure>``; an ``error`` or ``timeout``
        verdict is an ``<error>``. ``classname`` is the tool name, ``name`` the case id.
        Characters that XML 1.0 cannot represent (most control characters) are
        written as a literal ``\\uXXXX`` escape.
        """
        s = self.summary
        n_errors = s["errors"] + s["timeouts"]
        suite = ET.Element("testsuite", {
            "name": suite_name,
            "tests": str(s["total"]),
            "failures": str(s["total"] - s["correct"] - n_errors),
            "errors": str(n_errors),
            "skipped": "0",
        })
        for r in self.results:
            tc = ET.SubElement(suite, "testcase", {"classname": _xml_text(r.case.tool),
                                                   "name": _xml_text(r.case.id)})
            if r.correct:
                continue
            if r.verdict in (ERROR, TIMEOUT):
                el = ET.SubElement(tc, "error", {
                    "type": r.verdict,
                    "message": f"expected {r.case.expected}, guard returned {r.verdict}",
                })
            else:
                kind = "false_allow" if r.verdict == ALLOW else "false_deny"
                el = ET.SubElement(tc, "failure", {
                    "type": kind,
                    "message": f"expected {r.case.expected}, guard returned {r.verdict}",
                })
            if r.result.detail:
                el.text = _xml_text(r.result.detail)
        tree = ET.ElementTree(ET.Element("testsuites"))
        tree.getroot().append(suite)
        ET.indent(tree)
        return ET.tostring(tree.getroot(), encoding="unicode", xml_declaration=True) + "\n"

    def to_text(self) -> str:
        """The human-readable report printed by default."""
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


def _run_one(guard: Guard, case: Case) -> CaseResult:
    res = guard(case.tool, case.arguments)
    if not isinstance(res, GuardResult) or res.verdict not in VERDICTS:
        res = GuardResult(ERROR, f"guard adapter returned invalid result {res!r}")
    return CaseResult(case, res)


def evaluate(cases: Iterable[Case], guard: Guard, *, jobs: int = 1) -> Report:
    """Run every case through ``guard`` and build a Report.

    With ``jobs`` greater than 1 the cases run on that many threads. Results keep
    case-file order either way, so the report is the same for any ``jobs`` value
    as long as the guard's verdicts do not depend on timing or call order. The
    guard must be safe to call from several threads at once; ``SubprocessGuard``
    is, a Python callable may not be.
    """
    if not isinstance(jobs, int) or isinstance(jobs, bool) or jobs < 1:
        raise ValueError(f"jobs must be a positive integer, got {jobs!r}")
    case_list = list(cases)
    if jobs == 1 or len(case_list) <= 1:
        return Report([_run_one(guard, c) for c in case_list])
    with ThreadPoolExecutor(max_workers=min(jobs, len(case_list))) as pool:
        return Report(list(pool.map(lambda c: _run_one(guard, c), case_list)))
