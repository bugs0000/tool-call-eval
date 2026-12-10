import json
import sys
import textwrap

import pytest

from tool_call_eval.guards import (
    GuardResult,
    SubprocessGuard,
    callable_guard,
    load_callable,
    tool_call_request,
)

# A tiny stand-in for mcp-guard-cli: reads a tools/call request on stdin and
# exits according to the tool name. Records what it received on stdout.
FAKE_GUARD = textwrap.dedent(
    """
    import json, sys, time
    req = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    name = req["params"]["name"]
    print(json.dumps({"seen": req}))
    if name == "sleepy":
        time.sleep(30)
    if name == "crash":
        print("boom", file=sys.stderr)
        sys.exit(1)
    if name == "usage":
        sys.exit(64)
    sys.exit(2 if name.startswith("bad") else 0)
    """
)


@pytest.fixture
def fake_cmd(tmp_path):
    script = tmp_path / "fake_guard.py"
    script.write_text(FAKE_GUARD, encoding="utf-8")
    return [sys.executable, "-I", str(script)]


def test_callable_guard_passes_through_allow_and_deny():
    guard = callable_guard(lambda tool, args: "deny" if tool == "rm" else "allow")
    assert guard("rm", {}) == GuardResult("deny")
    assert guard("ls", {}) == GuardResult("allow")


@pytest.mark.parametrize("bad", [True, None, "ALLOW", "block", 0, ["allow"]])
def test_callable_guard_bad_return_is_error_not_allow(bad):
    result = callable_guard(lambda tool, args: bad)("t", {})
    assert result.verdict == "error"
    assert "expected 'allow' or 'deny'" in result.detail


def test_callable_guard_exception_is_error_and_arguments_are_copied():
    original = {"nested": {"k": 1}}

    def guard(tool, args):
        args["nested"]["k"] = 999
        raise RuntimeError("kaboom")

    result = callable_guard(guard)("t", original)
    assert result.verdict == "error"
    assert "RuntimeError: kaboom" in result.detail
    assert original == {"nested": {"k": 1}}


def test_subprocess_exit_codes_map_to_verdicts(fake_cmd):
    guard = SubprocessGuard(fake_cmd, timeout=20)
    assert guard("good_tool", {}).verdict == "allow"
    assert guard("bad_tool", {}).verdict == "deny"
    crash = guard("crash", {})
    assert crash.verdict == "error"
    assert "exit code 1" in crash.detail and "boom" in crash.detail
    assert guard("usage", {}).verdict == "error"


def test_subprocess_receives_mcp_tools_call_request(fake_cmd):
    args = {"path": "../x", "unicode": "café", "nested": {"n": [1, 2]}}
    result = SubprocessGuard(fake_cmd, timeout=20)("good_tool", args)
    seen = json.loads(result.detail.split(": ", 1)[1])["seen"]
    assert seen == {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "good_tool", "arguments": args},
    }
    assert tool_call_request("t", {}).endswith(b"\n")


def test_subprocess_timeout_is_reported_separately(fake_cmd):
    result = SubprocessGuard(fake_cmd, timeout=1)("sleepy", {})
    assert result.verdict == "timeout"


def test_subprocess_missing_executable_is_error(tmp_path):
    result = SubprocessGuard([str(tmp_path / "does-not-exist-guard")])("t", {})
    assert result.verdict == "error"
    assert "could not start guard" in result.detail


def test_subprocess_guard_rejects_bad_config():
    with pytest.raises(ValueError):
        SubprocessGuard([])
    with pytest.raises(ValueError):
        SubprocessGuard(["x"], timeout=0)


def test_load_callable_spec_validation():
    assert load_callable("json:dumps") is json.dumps
    for spec in ["json", "json:", ":dumps", "json:__doc__"]:
        with pytest.raises(ValueError):
            load_callable(spec)
    with pytest.raises(ImportError):
        load_callable("no_such_module_xyz:f")
    with pytest.raises(AttributeError):
        load_callable("json:no_such_function")


@pytest.mark.parametrize("verdict", ["allow", "deny", "timeout"])
def test_subprocess_retries_never_repeat_real_verdicts_or_timeouts(monkeypatch, verdict):
    calls = []
    guard = SubprocessGuard(["unused"], retries=3)

    def run(tool, arguments):
        calls.append(tool)
        return GuardResult(verdict, "finished")

    monkeypatch.setattr(guard, "_run_once", run)
    result = guard("t", {})
    assert calls == ["t"]
    assert result == GuardResult(verdict, "retries 0: finished")


def test_subprocess_retries_flaky_process_and_reports_count(tmp_path):
    marker = tmp_path / "attempts.txt"
    script = tmp_path / "flaky.py"
    script.write_text(
        "import pathlib, sys\n"
        f"p = pathlib.Path({str(marker)!r})\n"
        "n = int(p.read_text()) if p.exists() else 0\n"
        "p.write_text(str(n + 1))\n"
        "sys.exit(1 if n == 0 else 0)\n", encoding="utf-8")
    result = SubprocessGuard([sys.executable, "-I", str(script)], retries=2)("t", {})
    assert result.verdict == "allow"
    assert result.detail.startswith("retries 1:")
    assert marker.read_text() == "2"


def test_subprocess_retry_budget_exhausted_on_start_failure(tmp_path, monkeypatch):
    import subprocess

    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise FileNotFoundError("missing guard")

    monkeypatch.setattr(subprocess, "run", fail)
    result = SubprocessGuard(["missing"], retries=2)("t", {})
    assert len(calls) == 3
    assert result.verdict == "error"
    assert result.detail.startswith("retries 2: request id 3: could not start guard")


@pytest.mark.parametrize("bad", [-1, 0.5, True])
def test_subprocess_guard_rejects_invalid_retries(bad):
    with pytest.raises(ValueError, match="retries"):
        SubprocessGuard(["unused"], retries=bad)


@pytest.mark.parametrize("jobs", [1, 4])
def test_subprocess_request_ids_are_unique_and_reported(fake_cmd, jobs):
    from concurrent.futures import ThreadPoolExecutor

    guard = SubprocessGuard(fake_cmd, timeout=20)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda _: guard("good_tool", {}), range(8)))
    ids = []
    for result in results:
        prefix, stdout = result.detail.split(": ", 1)
        request_id = json.loads(stdout)["seen"]["id"]
        assert prefix == f"request id {request_id}"
        assert result.verdict == "allow"
        ids.append(request_id)
    assert sorted(ids) == list(range(1, 9))
