"""Offline tests for the lab case with a database name that ends with a space."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("verify_endspace", os.path.join(ROOT, "lab", "verify-endspace.py"))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

REPORT = "- Skipped 1 database(s) with unusual names.\n"


def good():
    return {"dbs": ["DemoShop"], "restricted_dbs": [], "skipped_dbs": ["LabEndSpace "],
            "results": {"server": {"S02": {"rows": [["LabEndSpace ", "FULL", "NEVER"]]}},
                        "db": {"DemoShop": {}}}}


class VerifyTests(unittest.TestCase):
    def test_the_expected_run_passes(self):
        self.assertEqual(verify.problems(good(), REPORT), [])

    def test_each_fault_is_found(self):
        def cut_in_list(d):  # what the kit did before: the short name was opened
            d["skipped_dbs"] = []
            d["dbs"].append("LabEndSpace")

        def opened(d):
            d["results"]["db"]["LabEndSpace"] = {}

        def s02_error(d):
            d["results"]["server"]["S02"] = {"error": "x", "rows": []}

        def s02_drops_space(d):
            d["results"]["server"]["S02"]["rows"][0][0] = "LabEndSpace"

        def s02_lists_it_twice(d):
            d["results"]["server"]["S02"]["rows"].append(["LabEndSpace", "FULL", "NEVER"])

        for change in (cut_in_list, opened, s02_error, s02_drops_space, s02_lists_it_twice):
            d = good()
            change(d)
            with self.subTest(change.__name__):
                self.assertTrue(verify.problems(d, REPORT))
        self.assertTrue(verify.problems(good(), ""))

    def test_exit_code(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(verify.main([folder]), 1)
            self.assertEqual(verify.main([]), 1)
            for name, text in (("results.json", json.dumps(good())), ("report.md", REPORT)):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                    f.write(text)
            self.assertEqual(verify.main([folder]), 0)

    def read(self, name):
        with open(os.path.join(ROOT, "lab", name), encoding="utf-8") as f:
            return f.read()

    def test_the_driver_runs_it_after_every_assertion_and_before_the_proofs_are_written(self):
        driver = self.read("run-lab.sh")
        call = driver.index('DOCKER="$DOCKER" bash "$HERE/run-endspace.sh" "$NAME" "$OUT-endspace"')
        self.assertGreater(call, driver.rindex("PASSED_ASSERTIONS+="))
        self.assertLess(call, driver.index("sqlhc.lab_proofs finalize"))

    def test_the_case_plants_the_name_collects_as_the_reader_and_checks(self):
        sh = self.read("run-endspace.sh")
        order = [sh.index(part) for part in (
            "CREATE DATABASE [LabEndSpace ]", "DATALENGTH(name) = 24",
            'SQLCMDPASSWORD="$HC_PW" python3 -m sqlhc --server localhost --user hc_reader',
            'python3 "$HERE/verify-endspace.py" "$OUT"')]
        self.assertEqual(order, sorted(order))
        self.assertIn("set -euo pipefail", sh)
        for name in ("run-endspace.sh", "run-lab.sh"):
            r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", name)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
