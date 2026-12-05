"""Offline tests for the S46 lab gate; not SQL Server execution evidence."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ASSERT = ROOT / "lab" / "assert-audits.py"
COLS = ["scope", "audit_id", "audit", "status", "on_failure", "issue"]
BASELINE = [
    ["server", "0", "(all audits)", "none", "n/a", "no started server audit"],
    ["logins", "0", "(all audits)", "none", "n/a",
     "no started unfiltered audit with enabled FAILED_LOGIN_GROUP specification"],
]


def run_gate(check=None, phase="baseline", raw=None):
    suffix = os.environ.get("SQLHC_TEST_SUFFIX", "-audit-tests")
    with tempfile.TemporaryDirectory(suffix=suffix) as directory:
        path = Path(directory) / ("results.json" + suffix)
        path.write_text(raw if raw is not None else json.dumps(
            {"results": {"server": {"S46": check}}}), encoding="utf-8")
        return subprocess.run([sys.executable, "-I", str(ASSERT), str(path), phase],
                              capture_output=True, text=True, check=False)


class AssertAuditsTests(unittest.TestCase):
    def test_baseline_requires_both_exact_global_rows(self):
        result = run_gate({"rows": BASELINE})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("proof:", result.stdout)
        self.assertIn("no-audit baseline", result.stdout)
        self.assertIn("does not prove persisted events", result.stdout)

    def test_baseline_order_is_not_significant(self):
        result = run_gate({"rows": BASELINE[::-1]})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_baseline_row_column_corrupted_fails_with_column_name(self):
        for row_index in range(2):
            for index, column in enumerate(COLS):
                with self.subTest(row=row_index, column=column):
                    rows = [list(row) for row in BASELINE]
                    rows[row_index][index] += "x"
                    result = run_gate({"rows": rows})
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(column, result.stdout)
                    self.assertEqual(result.stderr, "")

    def test_baseline_missing_duplicate_or_extra_rows_fail(self):
        for rows in ([], BASELINE[:1], BASELINE[1:], [BASELINE[0]] * 2,
                     BASELINE + BASELINE[:1]):
            with self.subTest(rows=rows):
                result = run_gate({"rows": rows})
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stdout.startswith("FAIL:"))
                self.assertEqual(result.stderr, "")

    def test_seeded_requires_explicit_empty_rows(self):
        result = run_gate({"rows": []}, phase="seeded")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("rows []", result.stdout)
        self.assertIn("does not prove persisted events", result.stdout)

    def test_seeded_rejects_global_and_runtime_failure_rows(self):
        rows = BASELINE + [
            ["audit", "65536", "lab_s46_started", status, "CONTINUE",
             "enabled audit is not STARTED"]
            for status in ("unknown", "NOT_STARTED", "RUNTIME_FAIL", "TARGET_CREATION_FAILED")
        ]
        for row in rows:
            with self.subTest(row=row):
                result = run_gate({"rows": [row]}, phase="seeded")
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stdout.startswith("FAIL:"))
                self.assertEqual(result.stderr, "")
        result = run_gate({"rows": BASELINE}, phase="seeded")
        self.assertEqual(result.returncode, 1)

    def assert_clean_failure(self, result):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertTrue(result.stdout.startswith("FAIL:"))

    def test_malformed_json_and_schema_fail_cleanly(self):
        raw_cases = ["", "{", "null", "[]", "true", "1", '"text"',
                     '{}', '{"results": []}', '{"results": {"server": []}}',
                     '{"results": {"server": {}}}',
                     '{"results": {"server": {"S46": {"rows": [], "rows": []}}}}']
        for value in (None, [], "text", 1, True, {}, {"rows": None}, {"rows": {}},
                      {"rows": ""}, {"error": "private diagnostic"},
                      {"rows": [], "error": None}, {"rows": [None]}, {"rows": [[]]},
                      {"rows": [BASELINE[0][:5]]}, {"rows": [BASELINE[0] + ["extra"]]}):
            raw_cases.append(json.dumps({"results": {"server": {"S46": value}}}))
        for constant in ("NaN", "Infinity", "-Infinity"):
            raw_cases.append('{"results":{"server":{"S46":{"rows":[]}}},"other":' + constant + '}')
        for index in range(len(COLS)):
            for value in (None, 0, False, [], {}):
                row = [value if cell_index == index else cell
                       for cell_index, cell in enumerate(BASELINE[0])]
                raw_cases.append(json.dumps({"results": {"server": {"S46": {"rows": [row]}}}}))
        for phase in ("baseline", "seeded"):
            for index, raw in enumerate(raw_cases):
                with self.subTest(phase=phase, case=index):
                    self.assert_clean_failure(run_gate(phase=phase, raw=raw))

    def test_invalid_audit_id_strings_fail_cleanly(self):
        for value in ("²", "9" * 5000, "-1", "1.0", "NaN"):
            rows = [list(row) for row in BASELINE]
            rows[0][1] = value
            self.assert_clean_failure(run_gate({"rows": rows}))

    def test_invalid_phase_and_cli_arguments_fail_cleanly(self):
        self.assert_clean_failure(run_gate({"rows": BASELINE}, phase="wrong"))
        for args in ([], ["missing"], ["missing", "baseline", "extra"], ["missing", "baseline"]):
            result = subprocess.run([sys.executable, "-I", str(ASSERT), *args],
                                    capture_output=True, text=True, check=False)
            self.assert_clean_failure(result)


class RunLabAuditWiringTests(unittest.TestCase):
    def test_baseline_seed_and_main_collection_order_preserves_guard(self):
        shell = (ROOT / "lab" / "run-lab.sh").read_text(encoding="utf-8")
        baseline = shell.index('python3 "$HERE/assert-audits.py" "$OUT-no-audits/results.json" baseline')
        seed = shell.index('as_sa "$HERE/seed-audits.sql"')
        seeded = shell.index('python3 "$HERE/assert-audits.py" "$OUT/results.json" seeded')
        collectors = [i for i in range(len(shell)) if shell.startswith(
            "python3 -m sqlhc --server localhost --user hc_reader", i)]
        self.assertEqual(len(collectors), 2)
        self.assertLess(shell.index('as_sa "$ROOT/sql/grant-reader.sql"'), collectors[0])
        self.assertLess(shell.index('echo "proof: DENIED for hc_reader:'), collectors[0])
        self.assertLess(collectors[0], baseline)
        self.assertLess(baseline, seed)
        self.assertLess(seed, collectors[1])
        self.assertLess(collectors[1], seeded)
        self.assertIn('--out "$OUT-no-audits"', shell[collectors[0]:baseline])
        self.assertIn('--out "$OUT"', shell[collectors[1]:seeded])
        self.assertNotIn("--allow-powerful-login", shell)
        self.assertIn("does not prove persisted events", shell)
        result = subprocess.run(["bash", "-n", str(ROOT / "lab" / "run-lab.sh")],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_seed_has_bounded_unfiltered_started_audit_and_disabled_control(self):
        sql = (ROOT / "lab" / "seed-audits.sql").read_text(encoding="utf-8")
        for fragment in ("LAB ONLY", "CREATE SERVER AUDIT lab_s46_started",
                         "CREATE SERVER AUDIT lab_s46_disabled", "FILEPATH = N'/var/opt/mssql/data/'",
                         "MAXSIZE = 2 MB", "MAX_ROLLOVER_FILES = 2", "ON_FAILURE = CONTINUE",
                         "ADD (FAILED_LOGIN_GROUP)", "WITH (STATE = ON)",
                         "ALTER SERVER AUDIT lab_s46_started WITH (STATE = ON)",
                         "sys.dm_server_audit_status", "status_desc = N'STARTED'",
                         "a.predicate IS NULL", "a.is_state_enabled = 1", "s.is_state_enabled = 1",
                         "s.audit_guid = a.audit_guid", "d.server_specification_id = s.server_specification_id",
                         "d.audit_action_name = N'FAILED_LOGIN_GROUP'", "a.is_state_enabled = 0",
                         "sys.server_file_audits", "max_file_size = 2", "max_rollover_files = 2"):
            self.assertIn(fragment, sql)
        self.assertNotIn("ALTER SERVER AUDIT lab_s46_disabled WITH (STATE = ON)", sql)
        for forbidden in ("fn_get_audit_file", "GRANT ", "SHUTDOWN", "FAIL_OPERATION", "UNLIMITED"):
            self.assertNotIn(forbidden, sql)


if __name__ == "__main__":
    unittest.main()
