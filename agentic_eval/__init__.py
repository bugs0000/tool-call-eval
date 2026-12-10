"""Evaluation harness for agent tool-call guards."""

from .cases import Case, CaseFileError, load_cases, parse_cases
from .guards import GuardResult, SubprocessGuard, callable_guard, load_callable
from .report import CaseResult, Report, evaluate

__version__ = "0.2.0"

__all__ = [
    "Case",
    "CaseFileError",
    "CaseResult",
    "GuardResult",
    "Report",
    "SubprocessGuard",
    "__version__",
    "callable_guard",
    "evaluate",
    "load_callable",
    "load_cases",
    "parse_cases",
]
