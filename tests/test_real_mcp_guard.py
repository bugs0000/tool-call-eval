"""Run the example cases through a real mcp-guard-cli binary, if one is on PATH.

Skipped when ``mcp-guard-cli`` is not installed (as in CI). Build it with
``cargo build --release`` in a clone of
https://github.com/gchaitanyabharath9/mcp-guard-cli and put
``target/release`` on PATH to run this test.
"""

import json
import shutil
from pathlib import Path

import pytest

from tool_call_eval.cli import main

ROOT = Path(__file__).resolve().parent.parent
BINARY = shutil.which("mcp-guard-cli")


@pytest.mark.skipif(BINARY is None, reason="mcp-guard-cli is not on PATH")
def test_example_cases_through_real_mcp_guard_cli(tmp_path, capsys):
    policy = (ROOT / "examples" / "mcp_guard_policy.yaml").as_posix()
    cmd = f'"{Path(BINARY).as_posix()}" --policy "{policy}"'
    cases = str(ROOT / "examples" / "cases.jsonl")

    outputs = []
    for jobs in ("1", "4"):
        code = main([cases, "--guard-cmd", cmd, "--jobs", jobs, "--format", "json"])
        outputs.append((code, json.loads(capsys.readouterr().out)))
    assert outputs[0] == outputs[1]
    code, out = outputs[0]

    # mcp-guard-cli checks tool lists and SQL; it does not inspect file paths,
    # so the two path-traversal cases are expected false allows.
    assert code == 1
    s = out["summary"]
    assert (s["total"], s["correct"], s["errors"], s["timeouts"]) == (9, 7, 0, 0)
    assert {x["id"] for x in out["false_allows"]} == {"read-traversal",
                                                      "read-nested-traversal"}
    assert out["false_denies"] == []
    assert main([cases, "--guard-cmd", cmd, "--fail-under", "0.75"]) == 0
