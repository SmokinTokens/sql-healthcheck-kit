"""lab/assert-xdbchain.py (lab proof 26, S52): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh seeds
lab/seed-xdbchain.sql, reads the settings as sa and runs the assert."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-xdbchain.py")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s52_xdbchain import run as run_sql  # noqa: E402

S52 = next(c for c in SERVER_CHECKS if c["id"] == "S52")
_spec = importlib.util.spec_from_file_location("assert_xdbchain", ASSERT)
assert _spec is not None and _spec.loader is not None
AX = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AX)

SA = "XDB|0|0;DB|1|master|1;DB|2|tempdb|1;DB|3|model|0;DB|4|msdb|1;DB|5|ChainOn|1;DB|6|ChainOff|0;"
ROWS = [["ChainOn", "database", "0", "0", AX.NOTE_DB]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S52": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertXdbchainTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for note in (AX.NOTE_ON, AX.NOTE_ON_PENDING_OFF, AX.NOTE_OFF_PENDING_ON, AX.NOTE_DB_SERVER_ON, AX.NOTE_DB):
            self.assertIn(note, S52["sql"])
        self.assertEqual(S52["cols"], AX.COLS)
        self.assertEqual(AX.WIDTH, len(S52["cols"]))
        self.assertIn("NOT IN (1, 2, 4)", S52["sql"])
        self.assertEqual(AX.SKIP_IDS, (1, 2, 4))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        system = [("master", 1, 1), ("tempdb", 2, 1), ("model", 3, 1), ("msdb", 4, 1)]
        user = [("ChainOn", 5, 1), ("ChainOff", 6, 0), ("Other", 7, 1)]
        dbs = {n: (i, on) for n, i, on in system + user}
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            sql_rows = run_sql(in_use, cfg, dbs=user, system=system)
            want = AX.predict(in_use, cfg, dbs)
            self.assertEqual(sorted(sql_rows), sorted(want.values()), (in_use, cfg))

    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S52"), out)

    def test_other_chaining_database_must_be_listed(self):
        sa = SA + "DB|7|Other|1;"
        self.assertEqual(run_on({"rows": ROWS}, sa)[0], 1)
        rc, out = run_on({"rows": ROWS + [["Other", "database", "0", "0", AX.NOTE_DB]]}, sa)
        self.assertEqual(rc, 0, out)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AX.WIDTH):
            rows = [list(ROWS[0])]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AX.COLS[i], (i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + ROWS},
            "control listed": {"rows": ROWS + [["ChainOff", "database", "0", "0", AX.NOTE_DB]]},
            "master listed": {"rows": ROWS + [["master", "database", "0", "0", AX.NOTE_DB]]},
            "msdb listed": {"rows": ROWS + [["msdb", "database", "0", "0", AX.NOTE_DB]]},
            "tempdb listed": {"rows": ROWS + [["tempdb", "database", "0", "0", AX.NOTE_DB]]},
            "server row": {"rows": ROWS + [["(server option)", "(instance)", "0", "1", AX.NOTE_OFF_PENDING_ON]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S52["unjudged"]["error"]},
            "sentinel row": {"rows": [["(not visible to this login)", "unknown", "unknown", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:4]]},
            "non-string": {"rows": [["ChainOn", "database", 0, "0", AX.NOTE_DB]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_sa_read_must_match_the_seed(self):
        for text in (SA.replace("XDB|0|0;", "XDB|1|1;"), SA.replace("XDB|0|0;", "XDB|0|1;"),
                     SA.replace("DB|5|ChainOn|1;", "DB|5|ChainOn|0;"),
                     SA.replace("DB|6|ChainOff|0;", "DB|6|ChainOff|1;"),
                     SA.replace("DB|5|ChainOn|1;", ""), SA.replace("DB|6|ChainOff|0;", "")):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text)
            self.assertTrue(out.startswith("FAIL: sa's read"), (text, out))

    def test_malformed_sa_read(self):
        for text in ("", "x", "XDB|0|0", "XDB|0|0;", "XDB|0;", "XDB|2|0;DB|5|A|1;", "XX|0|0;DB|5|A|1;",
                     "XDB|NULL|NULL;DB|5|A|1;", "XDB|0|0;DB|5|A;", "XDB|0|0;DB|5|A|2;",
                     "XDB|0|0;DB|\u00b9|A|1;", "XDB|0|0;DB|05|A|1;", "XDB|0|0;DB|1234567890|A|1;",
                     "XDB|0|0;DB|5|A|1;DB|5|B|1;", "XDB|0|0;DB|5|A|1;DB|6|A|1;", "XDB|0|0;DB|5|a b|1;",
                     "XDB|0|0;XDB|0|0;", " XDB|0|0;DB|5|A|1;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text)
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text, out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S52": NaN}}}',
                    '{"results": {"server": {"S52": {"rows": [["a", "b", Infinity, "0", "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S52": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            raw = '{"secs": ' + num + ', ' + good[1:]
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-xdbchain.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-xdbchain.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        read = sh.index("XDBCHAIN=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(read, sh.index('python3 "$HERE/assert-xdbchain.py" "$OUT/results.json" "$XDBCHAIN"'))
        block = sh[read:sh.index("assert-xdbchain.py")]
        self.assertIn("-U sa", block)
        self.assertIn("FROM sys.configurations WHERE name = 'cross db ownership chaining'", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        self.assertIn('echo "FAIL: could not read cross db ownership chaining as sa"; exit 1', block)

    def test_sa_read_collates_catalog_text(self):
        # Msg 451 guard: the only catalog string in a CONCAT is the database name, collated.
        read = self.sh.index("XDBCHAIN=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        self.assertIn("name COLLATE DATABASE_DEFAULT", line)
        self.assertIn("CAST(CAST(is_db_chaining_on AS int) AS varchar(11))", line)
        self.assertEqual(len(re.findall(r"[(,+]\s*name\b", line)), 1)

    def test_grant_reader_untouched_by_seed(self):
        self.assertNotIn("grant-reader", self.seed)
        self.assertNotIn("hc_reader", self.seed)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "CREATE DATABASE ChainOn;", "CREATE DATABASE ChainOff;",
                  "ALTER DATABASE ChainOn SET DB_CHAINING ON;", "ALTER DATABASE ChainOff SET DB_CHAINING OFF;",
                  "THROW 50130", "THROW 50131", "THROW 50132", "THROW 50133", "THROW 50134"):
            self.assertIn(s, sql)
        self.assertLess(sql.index("THROW 50131"), sql.index("CREATE DATABASE ChainOn"))
        self.assertLess(sql.index("SET DB_CHAINING ON"), sql.index("THROW 50133"))
        # The server option stays at its default 0: the seed never changes it.
        self.assertNotIn("sp_configure", sql)
        self.assertNotIn("WITH OVERRIDE", sql)


if __name__ == "__main__":
    unittest.main()
