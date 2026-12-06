"""lab/assert-durability.py (lab proof 33, S59): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed
before seed-triggers and the reader, reads the settings as sa and runs the assert
(grant-reader.sql untouched, no RECONFIGURE)."""
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-durability.py")
SEED = os.path.join(ROOT, "lab", "seed-durability.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s59_durability import run as run_sql  # noqa: E402

S59 = next(c for c in SERVER_CHECKS if c["id"] == "S59")
_spec = importlib.util.spec_from_file_location("assert_durability", ASSERT)
assert _spec is not None and _spec.loader is not None
AD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AD)

SYS = "DB|1|master|0|0|0|0;DB|2|tempdb|0|0|0|0;DB|3|model|0|0|0|60;DB|4|msdb|0|0|0|0;"
LAB = "DB|5|DurForced|0|0|2|60;DB|6|DurAllowed|0|0|1|60;DB|7|LegacyCkpt|0|0|0|0;DB|8|DurControl|0|0|0|60;"
SA = SYS + LAB
ROWS = [["DurAllowed", AD.DD, "ALLOWED", "low", AD.NOTE_ALLOWED],
        ["DurForced", AD.DD, "FORCED", "medium", AD.NOTE_FORCED],
        ["LegacyCkpt", AD.TRT, "0", "low", AD.NOTE_LEGACY]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S59": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


def _sql_rows(dbs):
    """Run the shipped SQL on SQLite for sa's parsed read; return {(db, setting): row}."""
    rows = [(n, i, st if st != -1 else None, 9 if sn else None, dd if dd != -1 else None,
             trt if trt != -1 else None) for n, (i, st, sn, dd, trt) in dbs.items()]
    return {(r[0], r[1]): r for r in run_sql(rows, system=[])}


class AssertDurabilityTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AD.NOTE_FORCED, AD.NOTE_ALLOWED, AD.NOTE_LEGACY, AD.DD, AD.TRT):
            self.assertIn(text, S59["sql"])
        self.assertEqual(S59["cols"], AD.COLS)
        self.assertEqual(AD.WIDTH, len(S59["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for dbid, state, snap, dd, trt in itertools.product((3, 5), (0, 1, 6), (0, 1), (0, 1, 2), (0, 60)):
            dbs = {"X": (dbid, state, snap, dd, trt)}
            self.assertEqual(_sql_rows(dbs), AD.predict(dbs), dbs)
        dbs = AD.parse_sa(SA)
        self.assertEqual(_sql_rows({k: v for k, v in dbs.items() if v[0] > 4}), AD.predict(dbs))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(sorted(AD.predict(AD.parse_sa(SA)).values()), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S59 and listed exactly the 3 row(s)"), out)
        self.assertIn("0 other row(s)", out)
        self.assertIn("offline only", out)

    def test_other_lab_database_must_be_listed(self):
        sa = SA + "DB|9|DemoShop|0|0|0|0;"
        extra = ["DemoShop", AD.TRT, "0", "low", AD.NOTE_LEGACY]
        rc, out = run_on({"rows": ROWS}, sa)
        self.assertEqual(rc, 1)
        self.assertIn("did not list DemoShop", out)
        rc, out = run_on({"rows": ROWS + [extra]}, sa)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 other row(s)", out)

    def test_sa_read_not_the_fixture_fails(self):
        for old, new in (("DurForced|0|0|2|60", "DurForced|0|0|1|60"),
                         ("DurAllowed|0|0|1|60", "DurAllowed|0|0|0|60"),
                         ("LegacyCkpt|0|0|0|0", "LegacyCkpt|0|0|0|60"),
                         ("DurControl|0|0|0|60", "DurControl|0|0|0|0"),
                         ("DurForced|0|0|2|60", "DurForced|6|0|2|60"),
                         ("DurForced|0|0|2|60", "DurForced|0|1|2|60"),
                         ("DB|8|DurControl|0|0|0|60;", "")):
            sa = SA.replace(old, new)
            self.assertNotEqual(sa, SA)
            rc, out = run_on({"rows": ROWS}, sa)
            self.assertEqual(rc, 1, new)
            self.assertIn("as planted", out, new)

    def test_unreadable_sa_value_fails(self):
        rc, out = run_on({"rows": ROWS}, SA + "DB|9|Closed|0|0|-1|-1;")
        self.assertEqual(rc, 1)
        self.assertIn("no documented value", out)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AD.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AD.COLS[i], (r, i, out))

    def test_failures(self):
        control = ["DurControl", AD.DD, "ALLOWED", "low", AD.NOTE_ALLOWED]
        cases = {
            "no rows": {"rows": []},
            "one missing": {"rows": ROWS[:2]},
            "duplicate": {"rows": ROWS + ROWS[:1]},
            "control listed": {"rows": ROWS + [control]},
            "system listed": {"rows": ROWS + [["master", AD.TRT, "0", "low", AD.NOTE_LEGACY]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S59["unjudged"]["error"]},
            "sentinel row": {"rows": ROWS + [["(not readable)", "(sys.databases)", "unknown", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:4]]},
            "non-string": {"rows": [[1, AD.DD, "ALLOWED", "low", AD.NOTE_ALLOWED]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", SA[:-1], SA + ";", SA + "DB|5|Dup|0|0|0|60;", SA + "DB|9|DurForced|0|0|0|60;",
                     SA + "DB|9|Bad Name|0|0|0|60;", SA + "DB|0|Zero|0|0|0|60;", SA + "DB|09|Lead|0|0|0|60;",
                     SA + "DB|9|X|0|2|0|60;", SA + "DB|9|X|0|0|0;", SA + "DB|9|X|0|0|0|60|1;",
                     SA + "DB|9|X|0|0|\u00b9|60;", SA + "DB|9|X|0|0|0|-2;", SA + "XX|9|X|0|0|0|60;",
                     SA + "DB|9|X|0|0|0|" + "9" * 5000 + ";", " " + SA):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[-40:])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[-40:], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S59": NaN}}}',
                    '{"results": {"server": {"S59": {"rows": [["a", Infinity, "0", "x", "y"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S59": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_and_gates(self):
        sql = self.sql
        self.assertIn("LAB ONLY. Never run this on a real server.", sql)
        for s in ("CREATE DATABASE DurForced;", "CREATE DATABASE DurAllowed;", "CREATE DATABASE LegacyCkpt;",
                  "CREATE DATABASE DurControl;", "ALTER DATABASE DurForced SET DELAYED_DURABILITY = FORCED;",
                  "ALTER DATABASE DurAllowed SET DELAYED_DURABILITY = ALLOWED;",
                  "ALTER DATABASE LegacyCkpt SET TARGET_RECOVERY_TIME = 0 SECONDS;"):
            self.assertIn(s, sql)
        self.assertNotIn("ALTER DATABASE DurControl", sql)
        for bad in ("RECONFIGURE", "sp_configure", "SHUTDOWN", "grant-reader"):
            self.assertNotIn(bad, sql)
        for code in ("50160", "50161", "50162", "50163", "50164"):
            self.assertIn(f"THROW {code}", sql)
        self.assertLess(sql.index("THROW 50160"), sql.index("CREATE DATABASE DurForced"))
        self.assertGreater(sql.index("THROW 50164"), sql.index("TARGET_RECOVERY_TIME = 0 SECONDS"))
        self.assertEqual(AD.SEEDED, {"DurForced": (2, 60), "DurAllowed": (1, 60), "LegacyCkpt": (0, 0),
                                     "DurControl": (0, 60)})

    def test_throw_codes_unique_across_seeds(self):
        import re
        lab = os.path.join(ROOT, "lab")
        for name in os.listdir(lab):
            if name.endswith(".sql") and name != "seed-durability.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(other & {"50160", "50161", "50162", "50163", "50164"}, name)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-durability.sql"')
        # Creates databases, so it runs before seed-triggers (its DDL trigger fires on CREATE DATABASE)
        # and before the reader is created.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-durability.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("DURABILITY=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-fillfactor.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-durability.py" "$OUT/results.json" "$DURABILITY"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-durability.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        self.assertIn('echo "FAIL: could not read delayed durability and target recovery time as sa"; exit 1', block)
        self.assertIn("Proof 33", block)

    def test_sa_read_collates_catalog_text(self):
        # Msg 451 guard: the only catalog string in the CONCAT is name, with COLLATE DATABASE_DEFAULT.
        read = self.sh.index("DURABILITY=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        self.assertIn("name COLLATE DATABASE_DEFAULT", line)
        self.assertNotIn("_desc", line)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
