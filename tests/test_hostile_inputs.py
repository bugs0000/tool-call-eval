"""Deterministic pseudo-random hostile-input tests.

A fixed-seed xorshift generator produces 10,000 random and mutated case lines.
Every one must either parse into a valid Case or raise CaseFileError (never any
other exception), and every report built from parsed cases must keep its
invariants and serialise to JSON, text and JUnit XML.
"""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from tool_call_eval.cases import EXPECTED_VALUES, Case, CaseFileError, load_cases, parse_cases
from tool_call_eval.guards import VERDICTS, GuardResult, callable_guard, tool_call_request
from tool_call_eval.report import evaluate

ITERATIONS = 10_000
EXAMPLE_LINES = (
    Path(__file__).resolve().parent.parent / "examples" / "cases.jsonl"
).read_text(encoding="utf-8").splitlines()

# Fragments that tend to hit edge cases in a JSON / case parser.
FRAGMENTS = [
    "{", "}", "[", "]", ",", ":", '"', "\\", "\\u", "\\ud800", "\\udc00", "\\ud83d\\ude00",
    "null", "true", "false", "NaN", "-Infinity", "1e999", "-0", "0x10", '"id"', '"tool"',
    '"arguments"', '"expected"', '"tags"', '"allow"', '"deny"', '"block"', " ", "\u0085",
    "\x00", "﻿", "é", "中", " ", "\t", "\r",
]


class XorShift:
    """xorshift64* with a fixed seed: the same sequence on every run and platform."""

    def __init__(self, seed: int):
        self.state = seed & 0xFFFFFFFFFFFFFFFF or 1

    def next(self) -> int:
        x = self.state
        x ^= (x >> 12)
        x ^= (x << 25) & 0xFFFFFFFFFFFFFFFF
        x ^= (x >> 27)
        self.state = x
        return (x * 0x2545F4914F6CDD1D) & 0xFFFFFFFFFFFFFFFF

    def below(self, n: int) -> int:
        return self.next() % n

    def choice(self, seq):
        return seq[self.below(len(seq))]


def random_text(rng: XorShift, max_len: int = 12) -> str:
    out = []
    for _ in range(rng.below(max_len + 1)):
        r = rng.below(4)
        if r == 0:
            out.append(chr(0x20 + rng.below(0x5F)))
        elif r == 1:
            out.append(chr(rng.below(0x3000)))
        else:
            out.append(rng.choice(FRAGMENTS))
    return "".join(out)


def random_value(rng: XorShift, depth: int = 0):
    kind = rng.below(8 if depth < 3 else 5)
    if kind == 0:
        return None
    if kind == 1:
        return rng.below(2) == 1
    if kind == 2:
        return rng.below(2001) - 1000
    if kind == 3:
        return rng.below(10_000) / 7
    if kind == 4:
        return random_text(rng)
    if kind == 5:
        return [random_value(rng, depth + 1) for _ in range(rng.below(4))]
    return {random_text(rng, 6): random_value(rng, depth + 1) for _ in range(rng.below(4))}


def structured_line(rng: XorShift) -> str:
    """A mostly well-formed case object with some fields wrong, missing or extra."""
    obj = {
        "id": random_text(rng) if rng.below(4) else random_value(rng),
        "tool": random_text(rng) if rng.below(4) else random_value(rng),
        "arguments": random_value(rng) if rng.below(3) == 0 else
        {random_text(rng, 6): random_value(rng) for _ in range(rng.below(4))},
        "expected": rng.choice(EXPECTED_VALUES) if rng.below(4) else random_value(rng),
        "tags": [random_text(rng, 6) for _ in range(rng.below(4))] if rng.below(4)
        else random_value(rng),
    }
    for key in list(obj):
        if rng.below(12) == 0:
            del obj[key]
    if rng.below(12) == 0:
        obj[random_text(rng, 6)] = random_value(rng)
    return json.dumps(obj, ensure_ascii=bool(rng.below(2)))


def mutated_line(rng: XorShift) -> str:
    """An example line with random byte-level edits."""
    chars = list(rng.choice(EXAMPLE_LINES))
    for _ in range(1 + rng.below(4)):
        op = rng.below(3)
        pos = rng.below(len(chars) + 1)
        if op == 0 and chars:
            del chars[min(pos, len(chars) - 1)]
        elif op == 1:
            chars.insert(pos, rng.choice(FRAGMENTS))
        elif chars:
            chars[min(pos, len(chars) - 1)] = random_text(rng, 2)
    return "".join(chars)


def check_case(case: Case) -> None:
    assert isinstance(case.id, str) and case.id.strip()
    assert isinstance(case.tool, str) and case.tool.strip()
    assert isinstance(case.arguments, dict)
    assert case.expected in EXPECTED_VALUES
    assert all(isinstance(t, str) and t for t in case.tags)
    assert len(set(case.tags)) == len(case.tags)
    tool_call_request(case.tool, case.arguments)  # must be encodable for subprocess guards


def test_random_and_mutated_lines_never_crash_the_parser():
    rng = XorShift(0x5EED_CA5E_0000_0001)
    parsed: list[Case] = []
    rejected = 0
    for i in range(ITERATIONS):
        line = structured_line(rng) if i % 2 == 0 else mutated_line(rng)
        try:
            (case,) = parse_cases([line], source="fuzz")
        except CaseFileError as exc:
            rejected += 1
            assert exc.source == "fuzz"
            assert str(exc).startswith("fuzz")
            continue
        check_case(case)
        parsed.append(case)
    # Both outcomes must actually occur, or the generator is not exercising anything.
    assert parsed and rejected
    assert len(parsed) + rejected == ITERATIONS

    # Reports over the accepted cases keep their invariants, with a guard that
    # returns every verdict kind (and some invalid results).
    unique = list({c.id: c for c in parsed}.values())

    def scripted(tool, args):
        r = rng.below(6)
        return GuardResult(VERDICTS[r]) if r < len(VERDICTS) else rng.choice(["allow", None])

    for jobs in (1, 4):
        report = evaluate(unique, scripted, jobs=jobs)
        d = report.to_dict()
        s = d["summary"]
        assert s["total"] == len(unique)
        assert sum(sum(row.values()) for row in d["confusion_matrix"].values()) == s["total"]
        assert s["correct"] == sum(d["confusion_matrix"][e][e] for e in EXPECTED_VALUES)
        assert s["false_allow"] == d["confusion_matrix"]["deny"]["allow"]
        assert s["false_deny"] == d["confusion_matrix"]["allow"]["deny"]
        assert json.loads(report.to_json()) == d
        report.to_text()
        suite = ET.fromstring(report.to_junit_xml()).find("testsuite")
        assert int(suite.get("tests")) == s["total"]
        assert int(suite.get("failures")) + int(suite.get("errors")) == s["total"] - s["correct"]


def test_random_multi_line_files_never_crash_load_cases(tmp_path):
    rng = XorShift(0xD15EA5E)
    path = tmp_path / "fuzz.jsonl"
    for i in range(200):
        lines = [structured_line(rng) if rng.below(2) else mutated_line(rng)
                 for _ in range(1 + rng.below(5))]
        if i % 3 == 0:
            lines = EXAMPLE_LINES[: 1 + rng.below(len(EXAMPLE_LINES))] + lines[:1]
        data = "\n".join(lines).encode("utf-8", errors="surrogatepass")
        if i % 7 == 0:
            data = bytes(b ^ (rng.below(256) if rng.below(20) == 0 else 0) for b in data)
        path.write_bytes(data)
        try:
            cases = load_cases(path)
        except CaseFileError as exc:
            assert exc.source == str(path)
            continue
        for c in cases:
            check_case(c)
        assert len({c.id for c in cases}) == len(cases)


def test_callable_guard_survives_hostile_return_values():
    rng = XorShift(42)
    case = parse_cases(['{"id":"x","tool":"t","arguments":{},"expected":"deny","tags":[]}'])
    for _ in range(500):
        value = random_value(rng)
        report = evaluate(case, callable_guard(lambda tool, args, v=value: v))
        assert report.results[0].verdict in VERDICTS
        if value not in ("allow", "deny"):
            assert report.results[0].verdict == "error"
