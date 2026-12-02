import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/prompt-casebook/scripts/casebook.py"


def invoke(*paths):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, paths), "--format", "json"],
                          cwd=ROOT, capture_output=True, text=True, check=False)


class CasebookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def compare(self, cases, baseline, candidate):
        paths = [self.tmp / f"{label}.jsonl" for label in ("cases", "baseline", "candidate")]
        for path, rows in zip(paths, (cases, baseline, candidate)):
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return invoke(*paths)

    def test_example_aligns_by_id_and_counts_regressions(self):
        result = invoke("examples/cases.jsonl", "examples/baseline.jsonl", "examples/candidate.jsonl")
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["summary"]["regressions"], 2)
        self.assertEqual([row["classification"] for row in report["cases"]],
                         ["regression", "improved", "regression", "stable-pass"])
        self.assertEqual(report["cases"][0]["candidate"]["line"], 2)
        self.assertEqual(report["cases"][0]["candidate"]["failures"],
                         [{"rule": "contains", "index": 0}, {"rule": "excludes", "index": 0}])
        self.assertEqual(report["cases"][2]["candidate"]["state"], "missing")
        self.assertNotIn("guaranteed instantly", result.stdout)

    def test_new_case_passing_without_baseline_is_distinguished(self):
        result = self.compare([{"id": "new", "contains": ["ship"]}], [],
                              [{"id": "new", "output": "ship it"}])
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report["cases"][0]["classification"], "new-pass")
        self.assertEqual(report["summary"]["baseline_missing"], 1)

    def test_case_uses_pointer_escapes_null_and_root(self):
        expected = {"some/key": [{"til~de": None}]}
        cases = [{"id": "escaped", "json_equals": {"/some~1key/0/til~0de": None, "": expected}}]
        records = [{"id": "escaped", "output": json.dumps(expected)}]
        result = self.compare(cases, records, records)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["cases"][0]["candidate"]["state"], "pass")

    def test_json_missing_is_distinct_from_null_and_boolean_from_int(self):
        result = self.compare([{"id": "strict", "json_equals": {"/due": None, "/values/0": 1}}],
                              [{"id": "strict", "output": '{"due":null,"values":[1]}'}],
                              [{"id": "strict", "output": '{"values":[true]}'}])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["cases"][0]["candidate"]["failures"],
                         [{"rule": "json_missing", "pointer": "/due"},
                          {"rule": "json_equals", "pointer": "/values/0"}])

    def test_json_duplicates_and_code_fences_are_invalid_output(self):
        case = [{"id": "route", "json_equals": {"/queue": "billing"}}]
        for output in ('{"queue":"old","queue":"billing"}', '~~~json\n{"queue":"billing"}\n~~~'):
            with self.subTest(output=output):
                result = self.compare(case, [], [{"id": "route", "output": output}])
                self.assertEqual(result.returncode, 1)
                self.assertEqual(json.loads(result.stdout)["cases"][0]["candidate"]["failures"],
                                 [{"rule": "invalid_json"}])

    def test_case_and_capture_validation_rejects_ambiguous_inputs(self):
        valid_case = {"id": "one", "contains": ["required"]}
        valid_run = {"id": "one", "output": "required"}
        for cases, run, diagnostic in (
            ([valid_case, valid_case], [valid_run], "Duplicate id"),
            ([valid_case], [valid_run, valid_run], "Duplicate id"),
            ([{"id": "one"}], [valid_run], "Declare at least one expectation"),
            ([{"id": "one", "json_equals": {"/bad~2key": 0}}], [valid_run], "Invalid JSON pointer"),
            ([valid_case], [{"id": "one", "output": False}], "string output"),
        ):
            with self.subTest(diagnostic=diagnostic):
                result = self.compare(cases, [], run)
                self.assertEqual(result.returncode, 2)
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_unknown_candidate_ids_fail_even_with_expected_case_passing(self):
        run = [{"id": "one", "output": "ok"}]
        result = self.compare([{"id": "one", "contains": ["ok"]}], run,
                              run + [{"id": "typo", "output": "ok"}])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["unregistered"]["candidate"], [{"id": "typo", "line": 2}])

    def test_input_error_reports_physical_line(self):
        cases = self.tmp / "cases.jsonl"
        cases.write_text('\n{"id":"one","id":"two","contains":["ok"]}\n', encoding="utf-8")
        empty = self.tmp / "empty.jsonl"
        empty.touch()
        result = invoke(cases, empty, empty)
        self.assertEqual(result.returncode, 2)
        self.assertIn("cases.jsonl:2:", result.stderr)


if __name__ == "__main__":
    unittest.main()
