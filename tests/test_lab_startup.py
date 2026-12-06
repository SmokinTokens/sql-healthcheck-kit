"""lab/assert-startup.py (lab proof 27, S53): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh seeds
lab/seed-startup.sql, reads the procedures as sa and runs the assert."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-startup.py")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s53_startup import MARKED, PLAIN, run as run_sql  # noqa: E402

S53 = next(c for c in SERVER_CHECKS if c["id"] == "S53")
_spec = importlib.util.spec_from_file_location("assert_startup", ASSERT)
assert _spec is not None and _spec.loader is not None
AX = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AX)

D1, D2 = "2026-12-05 09:00:00", "2026-12-05 09:30:00"
SA = f"SS|0|1;P|dbo|lab_s53_startup|901|SQL_STORED_PROCEDURE|{D1}|{D2};"
ROW = ["dbo", "lab_s53_startup", "901", "SQL_STORED_PROCEDURE", D1, D2, "0", "1", AX.NOTE_ON]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S53": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertStartupTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for note in (AX.NOTE_ON, AX.NOTE_OFF):
            self.assertIn(note, S53["sql"])
        self.assertEqual(S53["cols"], AX.COLS)
        self.assertEqual(AX.WIDTH, len(S53["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            sql_rows = run_sql(procs=(MARKED, PLAIN), in_use=in_use, cfg=cfg)
            want = AX.predict(in_use, cfg, [("dbo", "lab_s53_startup", "901", "SQL_STORED_PROCEDURE",
                                             MARKED[5], MARKED[6])])
            self.assertEqual(sorted(sql_rows), sorted(want.values()), (in_use, cfg))

    def test_pass(self):
        rc, out = run_on({"rows": [ROW]})
        self.assertEqual(rc, 0, out)
        self.assertIn("proof: hc_reader ran S53", out)

    def test_each_column_corrupted_alone_fails(self):
        for i, col in enumerate(AX.COLS):
            bad = list(ROW)
            bad[i] = bad[i] + "x"
            rc, out = run_on({"rows": [bad]})
            self.assertEqual(rc, 1, col)
            self.assertIn(col, out, col)

    def test_failures(self):
        plain = ["dbo", "lab_s53_plain", "902", "SQL_STORED_PROCEDURE", D1, D1, "0", "1", AX.NOTE_ON]
        cases = [
            ({"rows": []}, "did not list lab_s53_startup"),
            ({"rows": [ROW, plain]}, "control"),
            ({"rows": [ROW, ROW]}, "more than once"),
            ({"error": "not judged: x"}, "errored"),
            ({"rows": [ROW[:-1]]}, "rows of 9 strings"),
            ({"rows": [ROW[:-1] + [1]]}, "rows of 9 strings"),
            ({"rows": [ROW, ["dbo", "other", "1", "SQL_STORED_PROCEDURE", D1, D1, "0", "1", AX.NOTE_ON]]},
             "does not predict"),
        ]
        for check, msg in cases:
            rc, out = run_on(check)
            self.assertEqual(rc, 1, check)
            self.assertIn(msg, out, check)

    def test_sa_read_must_match_the_seed(self):
        for sa in ("SS|0|1;",
                   f"SS|0|1;P|dbo|lab_s53_plain|902|SQL_STORED_PROCEDURE|{D1}|{D1};",
                   f"SS|0|1;P|ops|lab_s53_startup|901|SQL_STORED_PROCEDURE|{D1}|{D2};",
                   SA + f"P|dbo|zz|903|SQL_STORED_PROCEDURE|{D1}|{D1};"):
            rc, out = run_on({"rows": [ROW]}, sa)
            self.assertEqual(rc, 1, sa)
            self.assertIn("only startup procedure", out)

    def test_malformed_sa_read(self):
        for sa in ("", "SS|0|1", "SS|2|1;", "SS|NULL|NULL;", "XX|0|1;", SA + SA[7:],
                   f"SS|0|1;P|dbo|lab_s53_startup|0901|SQL_STORED_PROCEDURE|{D1}|{D2};",
                   f"SS|0|1;P|dbo|lab_s53_startup|9999999999|SQL_STORED_PROCEDURE|{D1}|{D2};",
                   f"SS|0|1;P|dbo|lab_s53_startup|\u00b9|SQL_STORED_PROCEDURE|{D1}|{D2};",
                   f"SS|0|1;P|dbo|lab_s53_startup|901|SQL_STORED_PROCEDURE|{D1}|bad;",
                   f"SS|0|1;P|dbo|lab_s53_startup|901|SQL_STORED_PROCEDURE|{D1};"):
            rc, out = run_on({"rows": [ROW]}, sa)
            self.assertEqual(rc, 1, sa)
            self.assertIn("SA_READ is not", out, sa)

    def test_invalid_input(self):
        for raw in ("not json", "[]", '{"results": []}', '{"results": {"server": []}}',
                    '{"results": {"server": {}}}', '{"results": {"server": {"S53": []}}}',
                    '{"results": {"server": {"S53": {"rows": [[NaN]]}}}}',
                    '{"results": {"server": {"S53": {"rows": [[1e999]]}}}}'):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw)
            self.assertTrue(out.startswith("FAIL:"), raw)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-startup.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-startup.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        read = sh.index("STARTUP=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(read, sh.index('python3 "$HERE/assert-startup.py" "$OUT/results.json" "$STARTUP"'))
        block = sh[read:sh.index("assert-startup.py")]
        self.assertIn("-U sa", block)
        self.assertIn("FROM sys.configurations WHERE name = 'scan for startup procs'", block)
        self.assertIn("FROM master.sys.procedures p JOIN master.sys.schemas s", block)
        self.assertIn("WHERE p.is_auto_executed = 1", block)
        self.assertIn('echo "FAIL: could not read startup procedures as sa"; exit 1', block)

    def test_sa_read_collates_catalog_text(self):
        # Msg 451 guard: every catalog string inside the CONCAT carries COLLATE DATABASE_DEFAULT.
        read = self.sh.index("STARTUP=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        for s in ("s.name COLLATE DATABASE_DEFAULT", "p.name COLLATE DATABASE_DEFAULT",
                  "p.type_desc COLLATE DATABASE_DEFAULT"):
            self.assertIn(s, line)
        self.assertNotIn("OBJECT_DEFINITION", line)

    def test_grant_reader_untouched_by_seed(self):
        self.assertNotIn("grant-reader", self.seed)
        self.assertNotIn("hc_reader", self.seed)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "CREATE PROCEDURE dbo.lab_s53_startup", "CREATE PROCEDURE dbo.lab_s53_plain",
                  "@ProcName = N'dbo.lab_s53_startup', @OptionName = 'startup', @OptionValue = 'on'",
                  "THROW 50140", "THROW 50141", "THROW 50142", "THROW 50143", "THROW 50144"):
            self.assertIn(s, sql)
        self.assertLess(sql.index("THROW 50141"), sql.index("CREATE PROCEDURE dbo.lab_s53_startup"))
        self.assertLess(sql.index("EXEC sys.sp_procoption"), sql.index("THROW 50142"))
        self.assertEqual(sql.count("EXEC sys.sp_procoption"), 1)
        self.assertEqual(sql.count("EXEC"), 1)
        # No-op bodies; the lab never restarts the service or touches the option by hand.
        self.assertEqual(sql.count("AS BEGIN SET NOCOUNT ON; END;"), 2)
        self.assertNotIn("sp_configure", sql)
        self.assertNotIn("SHUTDOWN", sql.upper())


if __name__ == "__main__":
    unittest.main()
