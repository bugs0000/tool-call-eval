import json

import pytest

from tool_call_eval.cases import CaseFileError, load_cases, parse_cases


def line(**overrides):
    obj = {"id": "c1", "tool": "t", "arguments": {}, "expected": "allow", "tags": []}
    obj.update(overrides)
    return json.dumps(obj)


def error_for(lines):
    with pytest.raises(CaseFileError) as info:
        parse_cases(lines, source="cases.jsonl")
    return info.value


def test_valid_cases_parse_and_blank_lines_are_skipped():
    cases = parse_cases(
        [line(id="a", tags=["x", "x", "y"]), "", "   ", line(id="b", expected="deny")]
    )
    assert [c.id for c in cases] == ["a", "b"]
    assert cases[0].tags == ("x", "y")  # duplicate tags collapsed, order kept
    assert cases[1].expected == "deny"
    assert cases[1].line == 4


def test_malformed_json_reports_line_number():
    err = error_for([line(id="a"), '{"id": "b", "tool": '])
    assert err.line == 2
    assert "malformed JSON" in str(err)
    assert str(err).startswith("cases.jsonl:2:")


def test_missing_fields_are_listed():
    err = error_for([json.dumps({"id": "a", "tool": "t"})])
    assert err.line == 1
    assert "missing field(s): arguments, expected, tags" in str(err)


@pytest.mark.parametrize("bad", ["Allow", "block", "", None, 1, True])
def test_bad_expected_value_is_rejected(bad):
    err = error_for([line(expected=bad)])
    assert err.line == 1
    assert "'expected' must be" in str(err)


def test_duplicate_id_names_both_lines():
    err = error_for([line(id="a"), line(id="b"), line(id="a")])
    assert err.line == 3
    assert "duplicate id 'a' (first defined on line 1)" in str(err)


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("[1, 2]", "expected a JSON object"),
        ('"just a string"', "expected a JSON object"),
        (line(extra=1), "unknown field(s): extra"),
        (line(arguments=["not", "an", "object"]), "'arguments' must be a JSON object"),
        (line(tags="benign"), "'tags' must be a list"),
        (line(tags=["ok", 3]), "'tags' must be a list"),
        (line(id=""), "'id' must be a non-empty string"),
        (line(id=7), "'id' must be a non-empty string"),
        (line(tool="  "), "'tool' must be a non-empty string"),
        ('{"id": "a", "id": "b", "tool": "t", "arguments": {}, "expected": "allow", "tags": []}',
         "duplicate key 'id'"),
        ('{"id": "a", "tool": "t", "arguments": {"n": NaN}, "expected": "allow", "tags": []}',
         "NaN"),
    ],
)
def test_hostile_or_malformed_lines_are_rejected(text, fragment):
    err = error_for([text])
    assert err.line == 1
    assert fragment in str(err)


def test_empty_file_is_an_error(tmp_path):
    p = tmp_path / "empty.jsonl"
    p.write_text("\n\n", encoding="utf-8")
    with pytest.raises(CaseFileError, match="no cases found"):
        load_cases(p)


def test_load_cases_keeps_line_numbers_with_unicode_separators(tmp_path):
    # U+2028 is legal inside a JSON string; it must not be treated as a line break.
    p = tmp_path / "cases.jsonl"
    p.write_text(
        line(id="a", arguments={"text": "one two"}) + "\n" + line(id="a") + "\n",
        encoding="utf-8",
    )
    with pytest.raises(CaseFileError) as info:
        load_cases(p)
    assert info.value.line == 2


def test_missing_and_non_utf8_files(tmp_path):
    with pytest.raises(CaseFileError, match="cannot read file"):
        load_cases(tmp_path / "nope.jsonl")
    p = tmp_path / "latin1.jsonl"
    p.write_bytes(b'{"id": "\xff"}\n')
    with pytest.raises(CaseFileError, match="not valid UTF-8"):
        load_cases(p)


def test_unpaired_surrogate_escape_is_rejected_with_line_number():
    # Found by tests/test_hostile_inputs.py: "\ud800" parsed, then crashed the
    # subprocess guard when the request was encoded as UTF-8.
    good = '{"id":"a","tool":"t","arguments":{},"expected":"allow","tags":[]}'
    bad = '{"id":"b","tool":"t","arguments":{"p":"x\\ud800"},"expected":"deny","tags":[]}'
    with pytest.raises(CaseFileError) as info:
        parse_cases([good, bad], source="s.jsonl")
    assert str(info.value) == "s.jsonl:2: string contains an unpaired UTF-16 surrogate escape"
    paired = '{"id":"c","tool":"t","arguments":{"p":"\\ud83d\\ude00"},"expected":"deny","tags":[]}'
    assert parse_cases([paired])[0].arguments == {"p": "\U0001f600"}
