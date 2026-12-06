"""lab/assert-bcdefault.py (lab proof 29, S55): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh reads the option
as sa and runs the assert (no seed, and grant-reader.sql untouched)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-bcdefault.py")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s55_bcdefault import run as run_sql  # noqa: E402

S55 = next(c for c in SERVER_CHECKS if c["id"] == "S55")
_spec = importlib.util.spec_from_file_location("assert_bcdefault", ASSERT)
assert _spec is not None and _spec.loader is not None
AB = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AB)

SA = "BC|0|0;"
ROWS = [["0", "0", AB.NOTE_OFF]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S55": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertBcdefaultTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for note in (AB.NOTE_OFF, AB.NOTE_OFF_PENDING_ON, AB.NOTE_ON_PENDING_OFF):
            self.assertIn(note, S55["sql"])
        self.assertEqual(S55["cols"], AB.COLS)
        self.assertEqual(AB.WIDTH, len(S55["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            self.assertEqual(run_sql(in_use, cfg), AB.predict(in_use, cfg), (in_use, cfg))

    def test_pass_on_the_lab_default(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S55 and listed exactly the 1 row(s)"), out)
        self.assertIn("offline only", out)

    def test_every_sa_state_passes_with_its_predicted_rows(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            rc, out = run_on({"rows": AB.predict(in_use, cfg)}, f"BC|{in_use}|{cfg};")
            self.assertEqual(rc, 0, (in_use, cfg, out))

    def test_on_in_use_with_a_row_fails(self):
        rc, out = run_on({"rows": ROWS}, "BC|1|1;")
        self.assertEqual(rc, 1)
        self.assertIn("predicts 0", out)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AB.WIDTH):
            rows = [list(ROWS[0])]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AB.COLS[i], (i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + ROWS},
            "pending note": {"rows": [["0", "1", AB.NOTE_OFF_PENDING_ON]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S55["unjudged"]["error"]},
            "sentinel row": {"rows": [["unknown", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:2]]},
            "non-string": {"rows": [[0, "0", AB.NOTE_OFF]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", "BC|0|0", "BC|0;", "BC|0|0|0;", "BC|2|0;", "BC|NULL|NULL;", "XX|0|0;",
                     "BC|0|0;BC|0|0;", "BC|\u00b9|0;", "BC|00|0;", " BC|0|0;", "BC|0|0; "):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text)
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text, out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S55": NaN}}}',
                    '{"results": {"server": {"S55": {"rows": [["0", Infinity, "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S55": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("BCDEFAULT=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index("assert-plancache.py\" \"$OUT"), read)
        call = 'python3 "$HERE/assert-bcdefault.py" "$OUT/results.json" "$BCDEFAULT"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-bcdefault.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.configurations WHERE name = 'backup checksum default'", block)
        self.assertIn("'NULL|NULL'", block)
        self.assertIn('echo "FAIL: could not read backup checksum default as sa"; exit 1', block)
        self.assertIn("Proof 29", block)

    def test_no_seed_and_no_state_change(self):
        self.assertNotIn("seed-bcdefault", self.sh)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "lab", "seed-bcdefault.sql")))
        with open(ASSERT, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("sp_configure", src)

    def test_sa_read_concats_no_catalog_text(self):
        # Msg 451 guard: the CONCAT uses only CASTs of numeric values and literals.
        read = self.sh.index("BCDEFAULT=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        select_list = line[line.index("SELECT CONCAT('BC|'"):line.index("FROM sys.configurations")]
        self.assertIn("CAST(CAST(value_in_use AS int)", select_list)
        self.assertIn("CAST(CAST(value AS int)", select_list)

    def test_grant_reader_not_touched_by_lab_files(self):
        with open(ASSERT, encoding="utf-8") as f:
            self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
