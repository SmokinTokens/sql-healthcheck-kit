"""lab/assert-contained.py (lab proof 24, S50): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh seeds
lab/seed-contained.sql, reads the option and containment as sa and runs the assert."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-contained.py")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s50_contained import run as run_sql  # noqa: E402

S50 = next(c for c in SERVER_CHECKS if c["id"] == "S50")
_spec = importlib.util.spec_from_file_location("assert_contained", ASSERT)
assert _spec is not None and _spec.loader is not None
AC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AC)

DBS = [("master", 0, "NONE"), ("tempdb", 0, "NONE"), ("model", 0, "NONE"), ("msdb", 0, "NONE"),
       ("DemoShop", 0, "NONE"), ("ContainPartial", 1, "PARTIAL"), ("ContainNone", 0, "NONE")]
ROWS = [
    ["(server option)", "(instance)", "1", "1", AC.NOTE_ON],
    ["ContainPartial", "PARTIAL", "1", "1", AC.NOTE_DB_ON],
]


def sa(in_use=1, cfg=1, dbs=DBS):
    return f"CDA|{in_use}|{cfg};" + "".join(f"DB|{n}|{c}|{d};" for n, c, d in dbs)


def run_on(check, sa_text=None, raw=None):
    if sa_text is None:
        sa_text = sa()
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S50": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertContainedTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        sql = S50["sql"]
        for note in (AC.NOTE_ON, AC.NOTE_ON_PENDING_OFF, AC.NOTE_OFF_PENDING_ON, AC.NOTE_DB_ON, AC.NOTE_DB_OFF):
            self.assertIn(note, sql)
        self.assertEqual(S50["cols"], AC.COLS)

    def test_prediction_agrees_with_sql_on_sqlite(self):
        # Same inputs through the assert's rule and through the shipped SQL: identical rows.
        dbs = [("Sales", 5, 1), ("Hr", 6, 0), ("Odd", 7, 1)]
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            want = AC.predict(in_use, cfg, {n: (c, {0: "NONE", 1: "PARTIAL"}[c]) for n, _, c in dbs})
            got = run_sql(in_use, cfg, dbs=dbs)
            self.assertEqual(sorted(got), sorted(want.values()), (in_use, cfg))

    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertIn("exactly the 2 item(s)", out)
        self.assertIn("0 other contained database(s)", out)

    def test_pass_in_any_row_order_and_with_other_contained(self):
        self.assertEqual(run_on({"rows": list(reversed(ROWS))})[0], 0)
        extra = ["Other", "PARTIAL", "1", "1", AC.NOTE_DB_ON]
        rc, out = run_on({"rows": ROWS + [extra]}, sa(dbs=DBS + [("Other", 1, "PARTIAL")]))
        self.assertEqual(rc, 0, out)
        self.assertIn("1 other contained database(s)", out)
        # ...and the other contained database must be listed when sa sees it.
        self.assertEqual(run_on({"rows": ROWS}, sa(dbs=DBS + [("Other", 1, "PARTIAL")]))[0], 1)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(5):
            for r in range(len(ROWS)):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                self.assertTrue(out.startswith("FAIL"), (r, i))
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AC.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "missing server row": {"rows": ROWS[1:]},
            "missing partial": {"rows": ROWS[:1]},
            "control listed": {"rows": ROWS + [["ContainNone", "NONE", "1", "1", AC.NOTE_DB_ON]]},
            "control listed odd label": {"rows": ROWS + [["ContainNone", "PARTIAL", "1", "1", AC.NOTE_DB_ON]]},
            "extra db": {"rows": ROWS + [["DemoShop", "PARTIAL", "1", "1", AC.NOTE_DB_ON]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S50["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:4]] + ROWS[1:]},
            "non-string": {"rows": [ROWS[0][:4] + [1]] + ROWS[1:]},
            "no rows": {"rows": []},
            "rows not list": {"rows": "x"},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_sa_read_must_match_the_seed(self):
        def swap(name, c, d):
            return [x for x in DBS if x[0] != name] + [(name, c, d)]
        bad = {
            "option off": sa(0, 0),
            "option pending": sa(1, 0),
            "partial is none": sa(dbs=swap("ContainPartial", 0, "NONE")),
            "none is partial": sa(dbs=swap("ContainNone", 1, "PARTIAL")),
            "partial missing": sa(dbs=[x for x in DBS if x[0] != "ContainPartial"]),
            "none missing": sa(dbs=[x for x in DBS if x[0] != "ContainNone"]),
        }
        for name, text in bad.items():
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL: sa's read"), (name, out))

    def test_malformed_sa_read(self):
        good = sa()
        for text in ("", "x", good[:-1], "CDA|1;" + good[good.index(";") + 1:], "CDA|2|1;" + good[10:],
                     "CDA|NULL|NULL;" + good[10:], good.replace("CDA", "CDX", 1), "CDA|1|1;",
                     good + "DB|a b|0|NONE;", good + "DB|x|3|NONE;", good + "DB|x|0;",
                     good + "XX|x|0|NONE;", good + "DB|master|0|NONE;", good.replace("|1|1;", "|\u00b9|1;", 1)):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL"), text[:60])

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S50": NaN}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-contained.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-contained.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        read = sh.index("CONTAINED=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(read, sh.index('python3 "$HERE/assert-contained.py" "$OUT/results.json" "$CONTAINED"'))
        block = sh[read:sh.index("assert-contained.py")]
        self.assertIn("-U sa", block)
        self.assertIn("FROM sys.configurations WHERE name = 'contained database authentication'", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        self.assertIn('echo "FAIL: could not read containment settings as sa"; exit 1', block)

    def test_sa_read_collates_every_catalog_string(self):
        # sys.databases name/containment_desc and literals can differ in collation
        # (Msg 451 in CONCAT on SQL 2022); every catalog string operand must be collated.
        import re
        read = self.sh.index("CONTAINED=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        db_stmt = line[line.index("SELECT CONCAT('DB|'"):]
        db_stmt = db_stmt[:db_stmt.index("FROM sys.databases")]
        for col in ("name", "containment_desc"):
            self.assertRegex(db_stmt, r"[(,]\s*" + col + r" COLLATE DATABASE_DEFAULT\s*,")
            bare = re.findall(r"[(,]\s*" + col + r"\s*[,)]", db_stmt)
            self.assertEqual(bare, [], col + " concatenated without COLLATE")
        cda_stmt = line[line.index("SELECT CONCAT('CDA|'"):line.index("SELECT CONCAT('DB|'")]
        select_list = cda_stmt[:cda_stmt.index("FROM sys.configurations")]
        # The CDA concat must use only CASTs of numeric values and literals, no catalog text.
        for col in ("name", "description", "value_in_use AS", "value AS"):
            if col.endswith("AS"):
                self.assertIn("CAST(" + col, select_list)
            else:
                self.assertNotRegex(select_list, r"[(,+]\s*" + col + r"\b")

    def test_grant_reader_untouched_by_seed(self):
        self.assertNotIn("grant-reader", self.seed)
        self.assertNotIn("hc_reader", self.seed)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "EXEC sp_configure 'contained database authentication', 1;", "RECONFIGURE;",
                  "CREATE DATABASE ContainPartial CONTAINMENT = PARTIAL;",
                  "CREATE DATABASE ContainNone CONTAINMENT = NONE;",
                  "THROW 50110", "THROW 50111", "THROW 50112", "THROW 50113"):
            self.assertIn(s, sql)
        self.assertNotIn("WITH PASSWORD", sql)
        self.assertEqual(set(re.findall(r"CREATE DATABASE (\w+)", sql)), {"ContainPartial", "ContainNone"})


if __name__ == "__main__":
    unittest.main()
