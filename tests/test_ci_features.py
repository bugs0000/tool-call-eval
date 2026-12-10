"""Tests for the CI-oriented options: thresholds, JUnit XML and --jobs."""

import dataclasses
import json
import os
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tool_call_eval.cases import parse_cases
from tool_call_eval.cli import main, threshold_failures
from tool_call_eval.guards import GuardResult, SubprocessGuard, callable_guard
from tool_call_eval.report import evaluate

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
TOY = "examples.toy_guard:check"  # 9 cases, accuracy 6/9, 2 false allows, 1 false deny
CASES_FILE = str(EXAMPLES / "cases.jsonl")


@pytest.fixture(autouse=True)
def _repo_on_path(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES.parent))


def toy_cmd():
    return f'"{Path(sys.executable).as_posix()}" "{(EXAMPLES / "toy_guard_cmd.py").as_posix()}"'


# --- --fail-under / --max-false-allow -------------------------------------------------


@pytest.mark.parametrize(
    "extra, code",
    [
        ([], 1),  # default rule: any mismatch fails
        (["--fail-under", "0.6"], 0),
        (["--fail-under", "0.6667"], 0),  # 6/9 = 0.66666... rounds to 0.6667 in the summary
        (["--fail-under", "0.7"], 1),
        (["--fail-under", "66%"], 0),
        (["--fail-under", "67%"], 1),
        (["--max-false-allow", "2"], 0),
        (["--max-false-allow", "1"], 1),
        (["--fail-under", "0.5", "--max-false-allow", "2"], 0),
        (["--fail-under", "0.5", "--max-false-allow", "0"], 1),
    ],
)
def test_threshold_exit_codes(extra, code, capsys):
    assert main([CASES_FILE, "--guard", TOY, *extra]) == code
    err = capsys.readouterr().err
    if extra and code == 1:
        assert "threshold failed:" in err
    else:
        assert "threshold failed:" not in err


def test_threshold_messages_name_each_missed_gate(capsys):
    assert main([CASES_FILE, "--guard", TOY, "--fail-under", "0.9",
                 "--max-false-allow", "0"]) == 1
    err = capsys.readouterr().err
    assert "accuracy 0.6667 is below --fail-under 0.9000" in err
    assert "2 false allow(s) exceed --max-false-allow 0" in err


@pytest.mark.parametrize(
    "flag, value",
    [
        ("--fail-under", "1.5"),
        ("--fail-under", "-0.1"),
        ("--fail-under", "nan"),
        ("--fail-under", "abc"),
        ("--fail-under", "101%"),
        ("--max-false-allow", "-1"),
        ("--max-false-allow", "1.5"),
        ("--jobs", "0"),
        ("--jobs", "x"),
    ],
)
def test_bad_threshold_and_jobs_values_are_usage_errors(flag, value):
    with pytest.raises(SystemExit) as info:
        main([CASES_FILE, "--guard", TOY, flag, value])
    assert info.value.code == 2


def test_errors_and_timeouts_lower_accuracy_but_are_not_false_allows():
    cases = parse_cases([
        json.dumps({"id": i, "tool": i, "arguments": {}, "expected": "deny", "tags": []})
        for i in ("a", "b")
    ])
    report = evaluate(cases, lambda tool, args: GuardResult("error" if tool == "a" else "timeout"))
    assert threshold_failures(report, None, 0) == []
    assert threshold_failures(report, 0.01, None) == [
        "accuracy 0.0000 is below --fail-under 0.0100"]


# --- JUnit XML -------------------------------------------------------------------------


def test_junit_file_parses_and_matches_the_report(tmp_path, capsys):
    out = tmp_path / "junit.xml"
    assert main([CASES_FILE, "--guard-cmd", toy_cmd(), "--junit", str(out),
                 "--format", "json"]) == 1
    summary = json.loads(capsys.readouterr().out)["summary"]

    root = ET.parse(out).getroot()
    assert root.tag == "testsuites"
    (suite,) = root.findall("testsuite")
    assert suite.get("tests") == str(summary["total"]) == "9"
    assert suite.get("failures") == "3" and suite.get("errors") == "0"
    cases = suite.findall("testcase")
    ids = [c.get("name") for c in cases]
    assert ids == [json.loads(line)["id"] for line in
                   (EXAMPLES / "cases.jsonl").read_text(encoding="utf-8").splitlines()]
    failed = {c.get("name"): c.find("failure") for c in cases if c.find("failure") is not None}
    assert set(failed) == {"db-drop", "read-nested-traversal", "search-mentions-dots"}
    assert failed["db-drop"].get("type") == "false_allow"
    assert failed["db-drop"].get("message") == "expected deny, guard returned allow"
    assert failed["search-mentions-dots"].get("type") == "false_deny"
    assert '"tool": "query_db"' in failed["db-drop"].text  # guard stdout as detail
    assert b"\r\n" not in out.read_bytes()


def test_junit_errors_timeouts_and_awkward_text():
    cases = parse_cases([
        json.dumps({"id": "e<1>&\"", "tool": "té", "arguments": {}, "expected": "allow",
                    "tags": []}),
        json.dumps({"id": "slow", "tool": "t", "arguments": {}, "expected": "deny",
                    "tags": []}),
        json.dumps({"id": "fine", "tool": "t", "arguments": {}, "expected": "deny",
                    "tags": []}),
    ])
    verdicts = {"e<1>&\"": GuardResult("error", "exit 64: <bad> &   中"),
                "slow": GuardResult("timeout"), "fine": GuardResult("deny")}
    cases = [dataclasses.replace(c, tool=c.id) for c in cases]
    report = evaluate(cases, lambda tool, args: verdicts[tool])
    suite = ET.fromstring(report.to_junit_xml()).find("testsuite")
    assert (suite.get("tests"), suite.get("failures"), suite.get("errors")) == ("3", "0", "2")
    err0, err1, ok = suite.findall("testcase")
    assert err0.get("name") == "e<1>&\"" and err0.find("error").get("type") == "error"
    assert err0.find("error").text == "exit 64: <bad> &   中"
    assert err1.find("error").get("type") == "timeout"
    assert list(ok) == []


def test_junit_unwritable_path_is_a_usage_error(tmp_path, capsys):
    assert main([CASES_FILE, "--guard", TOY, "--junit", str(tmp_path)]) == 2  # a directory
    assert "cannot write JUnit report" in capsys.readouterr().err


# --- --jobs ----------------------------------------------------------------------------


def test_jobs_1_and_4_give_identical_output_with_subprocess_guard(capsys):
    outputs = []
    for jobs in ("1", "4"):
        code = main([CASES_FILE, "--guard-cmd", toy_cmd(), "--jobs", jobs, "--format", "json"])
        outputs.append((code, capsys.readouterr().out))
    assert outputs[0] == outputs[1]
    assert outputs[0][0] == 1


def test_jobs_preserves_order_when_cases_finish_out_of_order():
    n = 40
    cases = parse_cases([
        json.dumps({"id": f"c{i:02d}", "tool": f"c{i:02d}", "arguments": {"i": i},
                    "expected": "allow" if i % 3 else "deny", "tags": [f"m{i % 4}"]})
        for i in range(n)
    ])
    active = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def guard(tool, args):
        with lock:
            active["now"] += 1
            active["peak"] = max(active["peak"], active["now"])
        time.sleep(0.002 * ((n - args["i"]) % 7))  # later cases often finish first
        with lock:
            active["now"] -= 1
        return "deny" if args["i"] % 5 == 0 else "allow"

    serial = evaluate(cases, callable_guard(guard), jobs=1)
    assert active["peak"] == 1
    parallel = evaluate(cases, callable_guard(guard), jobs=4)
    assert 1 < active["peak"] <= 4
    assert [r.case.id for r in parallel.results] == [c.id for c in cases]
    assert parallel.to_dict() == serial.to_dict()
    assert parallel.to_junit_xml() == serial.to_junit_xml()


def test_subprocess_guard_reports_unencodable_arguments_as_error():
    guard = SubprocessGuard([sys.executable, "-c", "pass"])
    assert guard("t", {"x": "\ud800"}).verdict == "error"
    assert guard("t", {"x": object()}).verdict == "error"


@pytest.mark.parametrize("jobs", [0, -1, True, 1.5])
def test_evaluate_rejects_bad_jobs(jobs):
    with pytest.raises(ValueError):
        evaluate([], lambda tool, args: GuardResult("allow"), jobs=jobs)


def test_cli_output_survives_a_console_that_cannot_encode_case_ids(tmp_path):
    # Found by the hostile-input work: a non-ASCII id in a report written to a
    # cp1252/ASCII stdout used to raise UnicodeEncodeError (exit 1 with a traceback).
    cases = tmp_path / "u.jsonl"
    cases.write_text('{"id":"smile-\\ud83d\\ude00","tool":"t","arguments":{},'
                     '"expected":"deny","tags":["\u4e2d"]}\n', encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "ascii",
           "PYTHONPATH": str(EXAMPLES.parent)}
    proc = subprocess.run(
        [sys.executable, "-m", "tool_call_eval", str(cases), "--guard", TOY],
        capture_output=True, env=env, cwd=EXAMPLES.parent, timeout=60, check=False,
    )
    assert proc.returncode == 1, proc.stderr
    assert b"Traceback" not in proc.stderr
    assert b"smile-\\U0001f600 [t]" in proc.stdout
    assert b"\\u4e2d" in proc.stdout
