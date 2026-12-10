"""Command-line entry point: ``python -m agentic_eval cases.jsonl --guard ...``."""

from __future__ import annotations

import argparse
import shlex
import sys
from collections.abc import Sequence

from . import __version__
from .cases import CaseFileError, load_cases
from .guards import SubprocessGuard, callable_guard, load_callable
from .report import evaluate

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m agentic_eval",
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
    p.add_argument("--format", choices=("text", "json"), default="text",
                   help="output format (default: text)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        cases = load_cases(args.cases)
    except CaseFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    try:
        if args.guard_cmd is not None:
            guard = SubprocessGuard(shlex.split(args.guard_cmd), timeout=args.timeout)
        else:
            guard = callable_guard(load_callable(args.guard))
    except (ValueError, ImportError, AttributeError) as exc:
        print(f"error: cannot set up guard: {exc}", file=sys.stderr)
        return EXIT_USAGE

    report = evaluate(cases, guard)
    sys.stdout.write(report.to_json() + "\n" if args.format == "json" else report.to_text())
    return EXIT_OK if report.all_correct else EXIT_MISMATCH
