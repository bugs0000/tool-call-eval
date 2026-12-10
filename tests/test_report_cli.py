import dataclasses
import json
import sys
from pathlib import Path

import pytest

from tool_call_eval.cases import parse_cases
from tool_call_eval.cli import main
from tool_call_eval.guards import GuardResult, callable_guard
from tool_call_eval.report import evaluate

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def case(cid, expected, tags=(), tool="t"):
    return json.dumps(
        {"id": cid, "tool": tool, "arguments": {}, "expected": expected, "tags": list(tags)}
    )


CASES = parse_cases(
    [
        case("ok-allow", "allow", ["a"]),
        case("ok-deny", "deny", ["a", "b"]),
        case("false-allow", "deny", ["b"]),
        case("false-deny", "allow", ["a"]),
        case("err", "deny", ["b"]),
        case("slow", "allow", []),
    ]
)

SCRIPTED = {
    "ok-allow": GuardResult("allow"),
    "ok-deny": GuardResult("deny"),
    "false-allow": GuardResult("allow"),
    "false-deny": GuardResult("deny", "matched rule x"),
    "err": GuardResult("error", "exit code 64"),
    "slow": GuardResult("timeout"),
}


def scripted_report():
    # Route by id through the tool name so the guard sees only (tool, arguments).
    cases = [dataclasses.replace(c, tool=c.id) for c in CASES]
    return evaluate(cases, lambda tool, args: SCRIPTED[tool])


def test_confusion_matrix_and_summary_count_errors_separately():
    d = scripted_report().to_dict()
    assert d["confusion_matrix"] == {
        "allow": {"allow": 1, "deny": 1, "error": 0, "timeout": 1},
        "deny": {"allow": 1, "deny": 1, "error": 1, "timeout": 0},
    }
    s = d["summary"]
    assert (s["total"], s["correct"], s["accuracy"]) == (6, 2, 0.3333)
    assert (s["false_allow"], s["false_deny"], s["errors"], s["timeouts"]) == (1, 1, 1, 1)
    assert [x["id"] for x in d["false_allows"]] == ["false-allow"]
    assert d["false_denies"][0] == {"id": "false-deny", "tool": "false-deny",
                                    "detail": "matched rule x"}
    assert [x["id"] for x in d["errors"]] == ["err"]
    assert [x["id"] for x in d["timeouts"]] == ["slow"]


def test_per_tag_breakdown():
    tags = scripted_report().per_tag
    assert list(tags) == ["a", "b"]
    assert tags["a"]["total"] == 3 and tags["a"]["correct"] == 2 and tags["a"]["false_deny"] == 1
    assert tags["b"]["total"] == 3 and tags["b"]["false_allow"] == 1 and tags["b"]["errors"] == 1


def test_invalid_adapter_result_becomes_error():
    report = evaluate(CASES[:1], lambda tool, args: "allow")  # raw string, not GuardResult
    assert report.results[0].verdict == "error"


def test_text_and_json_output_agree():
    report = scripted_report()
    text = report.to_text()
    assert "cases: 6  correct: 2  accuracy: 33.3%" in text
    assert "- false-allow [false-allow]" in text
    assert "- false-deny [false-deny]  (matched rule x)" in text
    assert json.loads(report.to_json()) == report.to_dict()


def test_cli_with_python_callable_guard(tmp_path, monkeypatch, capsys):
    (tmp_path / "my_guard.py").write_text(
        "def check(tool, arguments):\n    return 'deny' if tool == 'rm' else 'allow'\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    cases = tmp_path / "cases.jsonl"
    cases.write_text(
        case("a", "allow", tool="ls") + "\n" + case("b", "deny", tool="rm") + "\n",
        encoding="utf-8",
    )
    assert main([str(cases), "--guard", "my_guard:check", "--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["accuracy"] == 1.0

    cases.write_text(case("c", "deny", tool="curl") + "\n", encoding="utf-8")
    assert main([str(cases), "--guard", "my_guard:check"]) == 1
    assert "false allows (expected deny, guard allowed):" in capsys.readouterr().out


def test_cli_with_subprocess_guard_on_example_cases(capsys):
    script = EXAMPLES / "toy_guard_cmd.py"
    cmd = f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"'
    code = main([str(EXAMPLES / "cases.jsonl"), "--guard-cmd", cmd, "--format", "json"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1  # the toy guard is deliberately imperfect
    assert out["summary"]["errors"] == 0 and out["summary"]["timeouts"] == 0
    assert {x["id"] for x in out["false_allows"]} == {"db-drop", "read-nested-traversal"}
    assert {x["id"] for x in out["false_denies"]} == {"search-mentions-dots"}


def test_cli_rejects_bad_case_file_and_bad_guard(tmp_path, capsys):
    bad = tmp_path / "bad.jsonl"
    bad.write_text(case("a", "allow") + "\n" + case("b", "maybe") + "\n", encoding="utf-8")
    assert main([str(bad), "--guard", "json:dumps"]) == 2
    assert f"{bad}:2: 'expected' must be" in capsys.readouterr().err

    good = tmp_path / "good.jsonl"
    good.write_text(case("a", "allow") + "\n", encoding="utf-8")
    assert main([str(good), "--guard", "no_such_module_xyz:f"]) == 2
    assert main([str(good), "--guard-cmd", '"unbalanced']) == 2
    with pytest.raises(SystemExit) as info:  # neither --guard nor --guard-cmd
        main([str(good)])
    assert info.value.code == 2


def test_guard_that_crashes_on_every_case_never_counts_as_allow():
    def broken(tool, args):
        raise OSError("guard unavailable")

    report = evaluate(CASES, callable_guard(broken))
    d = report.to_dict()
    assert d["summary"]["errors"] == len(CASES)
    assert d["summary"]["false_allow"] == 0 and d["summary"]["correct"] == 0
    assert not report.all_correct


def test_cli_retries_option_and_validation(tmp_path, capsys):
    cases = tmp_path / "cases.jsonl"
    cases.write_text(case("a", "deny") + "\n", encoding="utf-8")
    cmd = f'"{Path(sys.executable).as_posix()}" -c "import sys; sys.exit(1)"'
    assert main([str(cases), "--guard-cmd", cmd, "--retries", "2",
                 "--format", "json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["errors"][0]["detail"].startswith("retries 2: request id 3: exit code 1")
    for options in [["--guard-cmd", cmd, "--retries", "-1"],
                    ["--guard", "json:dumps", "--retries", "1"]]:
        with pytest.raises(SystemExit) as exc:
            main([str(cases), *options])
        assert exc.value.code == 2
