"""lab/assert-dtrace.py (lab proof 25, S51): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh seeds
lab/seed-dtrace.sql, reads the option as sa and runs the assert."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-dtrace.py")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s51_dtrace import run as run_sql  # noqa: E402

S51 = next(c for c in SERVER_CHECKS if c["id"] == "S51")
_spec = importlib.util.spec_from_file_location("assert_dtrace", ASSERT)
assert _spec is not None and _spec.loader is not None
AD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AD)

SA = "DT|0|0;"
ROWS = [["0", "0", AD.NOTE_OFF]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S51": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertDtraceTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for note in (AD.NOTE_OFF, AD.NOTE_OFF_PENDING_ON, AD.NOTE_ON_PENDING_OFF):
            self.assertIn(note, S51["sql"])
        self.assertEqual(S51["cols"], AD.COLS)
        self.assertEqual(AD.WIDTH, len(S51["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            self.assertEqual(run_sql(in_use, cfg), AD.predict(in_use, cfg), (in_use, cfg))

    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S51"), out)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AD.WIDTH):
            rows = [list(ROWS[0])]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AD.COLS[i], (i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + ROWS},
            "pending note": {"rows": [["0", "1", AD.NOTE_OFF_PENDING_ON]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S51["unjudged"]["error"]},
            "sentinel row": {"rows": [["unknown", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:2]]},
            "non-string": {"rows": [[0, "0", AD.NOTE_OFF]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_sa_read_must_match_the_seed(self):
        for text in ("DT|1|1;", "DT|0|1;", "DT|1|0;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text)
            self.assertTrue(out.startswith("FAIL: sa's read"), (text, out))

    def test_malformed_sa_read(self):
        for text in ("", "x", "DT|0|0", "DT|0;", "DT|0|0|0;", "DT|2|0;", "DT|NULL|NULL;", "XX|0|0;",
                     "DT|0|0;DT|0|0;", "DT|\u00b9|0;", "DT|00|0;", " DT|0|0;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text)
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text, out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S51": NaN}}}', '{"results": {"server": {"S51": {"rows": [["0", Infinity, "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        # Overflowing numbers decode to +/-inf without parse_constant: must still fail cleanly.
        good = json.dumps({"results": {"server": {"S51": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            raw = '{"secs": ' + num + ', ' + good[1:]
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        # A finite float elsewhere is still fine.
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-dtrace.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-dtrace.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        read = sh.index("DTRACE=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(read, sh.index('python3 "$HERE/assert-dtrace.py" "$OUT/results.json" "$DTRACE"'))
        block = sh[read:sh.index("assert-dtrace.py")]
        self.assertIn("-U sa", block)
        self.assertIn("FROM sys.configurations WHERE name = 'default trace enabled'", block)
        self.assertIn('echo "FAIL: could not read default trace enabled as sa"; exit 1', block)

    def test_sa_read_concats_no_catalog_text(self):
        # Msg 451 guard: the CONCAT uses only CASTs of numeric values and literals.
        read = self.sh.index("DTRACE=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        select_list = line[line.index("SELECT CONCAT('DT|'"):line.index("FROM sys.configurations")]
        self.assertIn("CAST(CAST(value_in_use AS int)", select_list)
        self.assertIn("CAST(CAST(value AS int)", select_list)
        for col in ("name", "description"):
            self.assertNotRegex(select_list, r"[(,+]\s*" + col + r"\b")

    def test_grant_reader_untouched_by_seed(self):
        self.assertNotIn("grant-reader", self.seed)
        self.assertNotIn("hc_reader", self.seed)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "EXEC sp_configure 'show advanced options', 1;",
                  "EXEC sp_configure 'default trace enabled', 0;", "RECONFIGURE;",
                  "THROW 50120", "THROW 50121"):
            self.assertIn(s, sql)
        self.assertLess(sql.index("THROW 50120"), sql.index("'default trace enabled', 0"))
        self.assertLess(sql.index("'default trace enabled', 0"), sql.index("THROW 50121"))
        self.assertNotIn("WITH OVERRIDE", sql)
        self.assertEqual(re.findall(r"CREATE DATABASE", sql), [])


if __name__ == "__main__":
    unittest.main()
