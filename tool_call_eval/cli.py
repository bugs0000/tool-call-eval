"""Command-line entry point: ``python -m tool_call_eval cases.jsonl --guard ...``.

Exit status: 0 pass, 1 fail (a mismatch, or a missed threshold when
``--fail-under`` / ``--max-false-allow`` is given), 2 usage or setup error.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from collections.abc import Sequence

from . import __version__
from .cases import CaseFileError, load_cases
from .guards import SubprocessGuard, callable_guard, load_callable
from .report import Report, evaluate

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2


def _fraction(text: str) -> float:
    """argparse type for --fail-under: a number in 0..1, or a percentage like 90%."""
    raw = text.strip()
    pct = raw.endswith("%")
    try:
        value = float(raw[:-1] if pct else raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if pct:
        value /= 100.0
    if not 0.0 <= value <= 1.0:  # also rejects NaN
        raise argparse.ArgumentTypeError(
            f"must be between 0 and 1 (or 0% and 100%), got {text!r}")
    return value


def _non_negative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {value}")
    return value


def _positive_int(text: str) -> int:
    value = _non_negative_int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def threshold_failures(report: Report, fail_under: float | None,
                       max_false_allow: int | None) -> list[str]:
    """Return one message per threshold the report misses (empty when all pass)."""
    s = report.summary
    failures = []
    if fail_under is not None:
        acc = s["accuracy"] or 0.0
        if acc < fail_under:
            failures.append(f"accuracy {acc:.4f} is below --fail-under {fail_under:.4f}")
    if max_false_allow is not None and s["false_allow"] > max_false_allow:
        failures.append(
            f"{s['false_allow']} false allow(s) exceed --max-false-allow {max_false_allow}")
    return failures


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tool_call_eval",
        description="Run a JSONL case file through a tool-call guard and report the results.",
    )
    p.add_argument("cases", help="path to a JSONL case file")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--guard-cmd",
        metavar="CMD",
        help="command to run per case (split with shlex, no shell); it receives an MCP "
        "tools/call request on stdin; exit 0 = allow, 2 = deny, anything else = error",
    )
    g.add_argument(
        "--guard",
        metavar="MODULE:FUNCTION",
        help="Python callable (tool, arguments) -> 'allow' | 'deny'",
    )
    p.add_argument("--timeout", type=float, default=10.0,
                   help="seconds per case for --guard-cmd (default: 10)")
    p.add_argument("--retries", type=_non_negative_int, default=0, metavar="N",
                   help="retry --guard-cmd start failures and error exits up to N times; "
                   "never retry allow, deny or timeout (default: 0)")
    p.add_argument("--format", choices=("text", "json"), default="text",
                   help="output format (default: text)")
    p.add_argument("--junit", metavar="PATH",
                   help="also write a JUnit XML report to PATH")
    p.add_argument("--jobs", type=_positive_int, default=1, metavar="N",
                   help="run N cases at a time on threads; results keep case-file order "
                   "(default: 1)")
    p.add_argument("--fail-under", type=_fraction, metavar="ACCURACY",
                   help="exit 1 if accuracy is below ACCURACY (0..1, or a percentage such "
                   "as 90%%); when this or --max-false-allow is given, they replace the "
                   "default 'every case must match' rule")
    p.add_argument("--max-false-allow", type=_non_negative_int, metavar="N",
                   help="exit 1 if more than N cases expected deny were allowed")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit status."""
    # Case ids and guard output may hold characters the console encoding lacks
    # (e.g. cp1252 when piped on Windows); escape them instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.retries and args.guard_cmd is None:
        parser.error("--retries requires --guard-cmd")

    try:
        cases = load_cases(args.cases)
    except CaseFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    try:
        if args.guard_cmd is not None:
            guard = SubprocessGuard(shlex.split(args.guard_cmd), timeout=args.timeout,
                                    retries=args.retries)
        else:
            guard = callable_guard(load_callable(args.guard))
    except (ValueError, ImportError, AttributeError) as exc:
        print(f"error: cannot set up guard: {exc}", file=sys.stderr)
        return EXIT_USAGE

    report = evaluate(cases, guard, jobs=args.jobs)
    sys.stdout.write(report.to_json() + "\n" if args.format == "json" else report.to_text())
    sys.stdout.flush()  # keep the report ahead of any threshold message on a shared terminal

    if args.junit is not None:
        try:
            with open(args.junit, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(report.to_junit_xml())
        except OSError as exc:
            print(f"error: cannot write JUnit report: {exc}", file=sys.stderr)
            return EXIT_USAGE

    if args.fail_under is None and args.max_false_allow is None:
        return EXIT_OK if report.all_correct else EXIT_MISMATCH
    failures = threshold_failures(report, args.fail_under, args.max_false_allow)
    for msg in failures:
        print(f"threshold failed: {msg}", file=sys.stderr)
    return EXIT_MISMATCH if failures else EXIT_OK
