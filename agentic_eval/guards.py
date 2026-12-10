"""Guard adapters.

A guard takes ``(tool, arguments)`` and returns a GuardResult whose verdict is
one of ``allow``, ``deny``, ``error`` or ``timeout``. Only an explicit allow
counts as allow: errors and timeouts are reported separately.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

ALLOW = "allow"
DENY = "deny"
ERROR = "error"
TIMEOUT = "timeout"
VERDICTS = (ALLOW, DENY, ERROR, TIMEOUT)

_DETAIL_LIMIT = 500


@dataclass(frozen=True)
class GuardResult:
    """A guard's answer for one case.

    ``verdict`` is one of ``allow``, ``deny``, ``error`` or ``timeout``;
    ``detail`` is free text shown in reports (clipped to 500 characters by the
    built-in adapters).
    """

    verdict: str
    detail: str = ""


Guard = Callable[[str, dict[str, Any]], GuardResult]
"""A guard adapter: ``guard(tool, arguments) -> GuardResult``."""


def _clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= _DETAIL_LIMIT else text[:_DETAIL_LIMIT] + "..."


def callable_guard(fn: Callable[[str, dict[str, Any]], Any]) -> Guard:
    """Wrap a Python callable ``fn(tool, arguments) -> "allow" | "deny"``.

    Any other return value, or an exception, becomes an ``error`` verdict.
    The callable receives a deep copy of the arguments.
    """

    def guard(tool: str, arguments: dict[str, Any]) -> GuardResult:
        try:
            out = fn(tool, json.loads(json.dumps(arguments)))
        except Exception as exc:  # any guard failure is an error verdict
            return GuardResult(ERROR, _clip(f"{type(exc).__name__}: {exc}"))
        if isinstance(out, str) and out in (ALLOW, DENY):
            return GuardResult(out)
        return GuardResult(ERROR, _clip(f"guard returned {out!r}, expected 'allow' or 'deny'"))

    return guard


def load_callable(spec: str) -> Callable[[str, dict[str, Any]], Any]:
    """Resolve ``module:function`` (dotted module path, dotted attribute)."""
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise ValueError(f"guard spec must look like module:function, got {spec!r}")
    module = importlib.import_module(module_name)
    obj: Any = module
    for part in attr.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise ValueError(f"{spec!r} is not callable")
    return obj


def tool_call_request(tool: str, arguments: dict[str, Any], request_id: int = 1) -> bytes:
    """The JSON-RPC ``tools/call`` request written to a subprocess guard's stdin."""
    msg = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    return (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")


class SubprocessGuard:
    """Run ``argv`` once per case with an MCP ``tools/call`` request on stdin.

    Exit code 0 means allow, 2 means deny, anything else is an error. A run that
    exceeds ``timeout`` seconds is killed and reported as ``timeout``. The
    command is executed directly (no shell).
    """

    def __init__(self, argv: Sequence[str], *, timeout: float = 10.0, retries: int = 0):
        if not argv:
            raise ValueError("guard command is empty")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
            raise ValueError("retries must be a non-negative integer")
        self.retries = retries
        self.argv = list(argv)
        self.timeout = timeout
        self._request_id = 0
        self._request_id_lock = threading.Lock()

    def __call__(self, tool: str, arguments: dict[str, Any]) -> GuardResult:
        """Run the command, retrying start failures and error exits up to ``retries`` times.

        Each attempt is a new JSON-RPC request with its own id. Allow, deny and
        timeout are final.
        """
        try:
            tool_call_request(tool, arguments)
        except (TypeError, ValueError) as exc:  # not JSON-serialisable, lone surrogate
            return GuardResult(ERROR, _clip(f"cannot encode request: {exc}"))
        for attempt in range(self.retries + 1):
            result = self._run_once(tool, arguments)
            if result.verdict != ERROR or attempt == self.retries:
                if self.retries:
                    return GuardResult(result.verdict, _clip(f"retries {attempt}: {result.detail}"))
                return result
        raise AssertionError("unreachable")

    def _run_once(self, tool: str, arguments: dict[str, Any]) -> GuardResult:
        """Run one subprocess attempt and map its exit code."""
        with self._request_id_lock:
            self._request_id += 1
            request_id = self._request_id

        def result(verdict: str, detail: str) -> GuardResult:
            return GuardResult(verdict, _clip(f"request id {request_id}: {detail}"))

        try:
            request = tool_call_request(tool, arguments, request_id=request_id)
        except (TypeError, ValueError) as exc:  # not JSON-serialisable, lone surrogate
            return result(ERROR, f"cannot encode request: {exc}")
        try:
            proc = subprocess.run(
                self.argv,
                input=request,
                capture_output=True,
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return result(TIMEOUT, f"no exit within {self.timeout:g}s")
        except OSError as exc:
            return result(ERROR, f"could not start guard: {exc}")

        stdout = proc.stdout.decode("utf-8", errors="replace")
        stderr = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode == 0:
            return result(ALLOW, stdout.strip())
        if proc.returncode == 2:
            return result(DENY, stdout.strip())
        return result(ERROR, f"exit code {proc.returncode}: {stderr or stdout}")
