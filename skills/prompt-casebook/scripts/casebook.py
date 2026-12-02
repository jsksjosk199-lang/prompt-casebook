#!/usr/bin/env python3
"""Compare captured prompt runs against a deterministic casebook."""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass(frozen=True)
class Row:
    line: int
    data: dict


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON property {key!r}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")


def parse_json(value):
    try:
        return json.loads(value, object_pairs_hook=unique_keys, parse_constant=invalid_constant, parse_float=Decimal)
    except InvalidOperation as error:
        raise ValueError("Invalid decimal representation") from error


def validate_case(data):
    if set(data) - {"id", "contains", "excludes", "json_equals"}:
        raise ValueError("Unknown case properties")
    for key in ("contains", "excludes"):
        values = data.get(key, [])
        if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
            raise ValueError(f"{key} must be an array of nonempty strings")
    comparisons = data.get("json_equals", {})
    if not isinstance(comparisons, dict):
        raise ValueError("json_equals must map JSON pointers to expected values")
    for pointer in comparisons:
        if (pointer and not pointer.startswith("/")) or re.search(r"~(?![01])", pointer):
            raise ValueError(f"Invalid JSON pointer {pointer!r}")
    if not any(data.get(key) for key in ("contains", "excludes", "json_equals")):
        raise ValueError("Declare at least one expectation")


def validate_capture(data):
    if set(data) != {"id", "output"} or not isinstance(data["output"], str):
        raise ValueError("Capture must contain exactly id and a string output")


def load_rows(path, validate):
    result = {}
    with path.open(encoding="utf-8-sig") as stream:
        for line_number, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            try:
                data = parse_json(raw)
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                case_id = data.get("id")
                if not isinstance(case_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", case_id):
                    raise ValueError("Invalid case id")
                if case_id in result:
                    raise ValueError(f"Duplicate id {case_id!r}, first at line {result[case_id].line}")
                validate(data)
            except ValueError as error:
                raise ValueError(f"{path}:{line_number}: {error}") from error
            result[case_id] = Row(line_number, data)
    return result


def resolve_pointer(document, pointer):
    segments = pointer.split("/")[1:] if pointer else []
    for encoded in segments:
        key = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict):
            document = document[key]
        elif isinstance(document, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            if len(key) > len(str(len(document))):
                raise KeyError(key)
            document = document[int(key)]
        else:
            raise KeyError(key)
    return document


def same_json(actual, expected):
    if type(actual) != type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            same_json(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            same_json(value, reference) for value, reference in zip(actual, expected)
        )
    return actual == expected


def check_case(case, capture):
    if capture is None:
        return {"state": "missing", "line": None, "failures": []}
    output = capture.data["output"]
    failures = []
    for key in ("contains", "excludes"):
        for index, value in enumerate(case.data.get(key, [])):
            actual = value in output
            if actual != (key == "contains"):
                failures.append({"rule": key, "index": index})
    comparisons = case.data.get("json_equals", {})
    if comparisons:
        try:
            document = parse_json(output)
        except (ValueError, RecursionError):
            failures.append({"rule": "invalid_json"})
        else:
            for pointer, expected in comparisons.items():
                try:
                    actual = resolve_pointer(document, pointer)
                except (KeyError, IndexError):
                    failures.append({"rule": "json_missing", "pointer": pointer})
                else:
                    if not same_json(actual, expected):
                        failures.append({"rule": "json_equals", "pointer": pointer})
    return {"state": "fail" if failures else "pass", "line": capture.line, "failures": failures}


CLASSIFICATION = {
    ("pass", "pass"): "stable-pass",
    ("pass", "fail"): "regression",
    ("pass", "missing"): "regression",
    ("fail", "pass"): "improved",
    ("fail", "fail"): "stable-fail",
    ("fail", "missing"): "candidate-missing",
    ("missing", "pass"): "new-pass",
    ("missing", "fail"): "new-fail",
    ("missing", "missing"): "candidate-missing",
}


def compare(cases, baseline, candidate):
    rows = []
    for case_id, case in cases.items():
        before = check_case(case, baseline.get(case_id))
        after = check_case(case, candidate.get(case_id))
        rows.append({
            "id": case_id,
            "expectations_line": case.line,
            "classification": CLASSIFICATION[(before["state"], after["state"])],
            "baseline": before,
            "candidate": after,
        })
    summary = {
        "cases": len(rows),
        "regressions": sum(row["classification"] == "regression" for row in rows),
        "candidate_pass": sum(row["candidate"]["state"] == "pass" for row in rows),
        "candidate_fail": sum(row["candidate"]["state"] == "fail" for row in rows),
        "candidate_missing": sum(row["candidate"]["state"] == "missing" for row in rows),
        "baseline_missing": sum(row["baseline"]["state"] == "missing" for row in rows),
    }
    extras = {
        side: [{"id": key, "line": row.line} for key, row in captures.items() if key not in cases]
        for side, captures in (("baseline", baseline), ("candidate", candidate))
    }
    return {"summary": summary, "unregistered": extras, "cases": rows}


def describe(display, outcome):
    if outcome["line"] is None:
        return f"{display} missing"
    evidence = []
    for failure in outcome["failures"]:
        label = failure["rule"]
        if "index" in failure:
            label += f"[{failure['index']}]"
        if "pointer" in failure:
            label += f" {failure['pointer']!r}"
        evidence.append(label)
    details = f" ({', '.join(evidence)})" if evidence else ""
    return f"{display}:{outcome['line']} {outcome['state']}{details}"


def print_report(report, args):
    summary = report["summary"]
    for row in report["cases"]:
        before = describe(args.baseline, row["baseline"])
        after = describe(args.candidate, row["candidate"])
        print(
            f"{row['classification']:17} {row['id']} | {args.cases}:{row['expectations_line']} "
            f"| {before} -> {after}"
        )
    for side, items in report["unregistered"].items():
        for item in items:
            print(f"unregistered      {item['id']} | {getattr(args, side)}:{item['line']}")
    print(
        f"{summary['cases']} cases | candidate {summary['candidate_pass']} passed, "
        f"{summary['candidate_fail']} failed, {summary['candidate_missing']} missing | "
        f"{summary['regressions']} regressions"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path, help="JSONL case expectations")
    parser.add_argument("baseline", type=Path, help="JSONL baseline capture")
    parser.add_argument("candidate", type=Path, help="JSONL candidate capture")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        cases = load_rows(args.cases, validate_case)
        if not cases:
            raise ValueError(f"{args.cases}: At least one case is required")
        baseline = load_rows(args.baseline, validate_capture)
        candidate = load_rows(args.candidate, validate_capture)
        report = compare(cases, baseline, candidate)
    except (OSError, ValueError, RecursionError) as error:
        print(f"casebook: {error}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print_report(report, args)
    summary = report["summary"]
    return int(bool(summary["candidate_fail"] or summary["candidate_missing"] or report["unregistered"]["candidate"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    sys.exit(main())
