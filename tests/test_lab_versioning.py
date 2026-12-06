"""lab/assert-versioning.py (lab proof 34, S60): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed
before seed-triggers and the reader, reads the settings as sa and runs the assert
(grant-reader.sql untouched, no RECONFIGURE)."""
import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-versioning.py")
SEED = os.path.join(ROOT, "lab", "seed-versioning.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s60_versioning import run as run_sql  # noqa: E402

S60 = next(c for c in SERVER_CHECKS if c["id"] == "S60")
_spec = importlib.util.spec_from_file_location("assert_versioning", ASSERT)
assert _spec is not None and _spec.loader is not None
AV = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AV)

SYS = "DB|1|master|0|0|0|1|0;DB|2|tempdb|0|0|0|1|1;DB|3|model|0|0|0|0|0;DB|4|msdb|0|0|0|1|1;"
LAB = "DB|5|ParamForced|0|0|1|0|0;DB|6|SnapAllow|0|0|0|1|0;DB|7|RcsiOn|0|0|0|0|1;DB|8|VerControl|0|0|0|0|0;"
SA = SYS + LAB
ROWS = [["ParamForced", AV.PF, "FORCED", AV.NOTE_FORCED],
        ["RcsiOn", AV.RC, "ON", AV.NOTE_RCSI],
        ["SnapAllow", AV.SI, "ON", AV.NOTE_SI[1][1]]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S60": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


def _sql_rows(dbs):
    """Run the shipped SQL on SQLite for sa's parsed read; return {(db, setting): row}."""
    def n(v):
        return None if v == -1 else v
    rows = [(name, i, n(st), 9 if sn else None, n(pf), n(si), n(rc))
            for name, (i, st, sn, pf, si, rc) in dbs.items()]
    return {(r[0], r[1]): r for r in run_sql(rows, system=[])}


class AssertVersioningTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AV.NOTE_FORCED, AV.NOTE_RCSI, AV.PF, AV.SI, AV.RC):
            self.assertIn(text, S60["sql"])
        for value, note in AV.NOTE_SI.values():
            self.assertIn(f"'{value}'", S60["sql"])
            self.assertIn(note, S60["sql"])
        self.assertEqual(S60["cols"], AV.COLS)
        self.assertEqual(AV.WIDTH, len(S60["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for dbid, state, snap, pf, si, rc in itertools.product((3, 5), (0, 1, 6), (0, 1), (0, 1), (0, 1, 2, 3),
                                                               (0, 1)):
            dbs = {"X": (dbid, state, snap, pf, si, rc)}
            self.assertEqual(_sql_rows(dbs), AV.predict(dbs), dbs)
        dbs = AV.parse_sa(SA)
        self.assertEqual(_sql_rows({k: v for k, v in dbs.items() if v[0] > 4}), AV.predict(dbs))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(sorted(AV.predict(AV.parse_sa(SA)).values()), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S60 and listed exactly the 3 row(s)"), out)
        self.assertIn("0 other row(s)", out)
        self.assertIn("offline only", out)

    def test_other_lab_database_must_be_listed(self):
        sa = SA + "DB|9|DemoShop|0|0|0|0|1;"
        extra = ["DemoShop", AV.RC, "ON", AV.NOTE_RCSI]
        rc, out = run_on({"rows": ROWS}, sa)
        self.assertEqual(rc, 1)
        self.assertIn("did not list DemoShop", out)
        rc, out = run_on({"rows": ROWS + [extra]}, sa)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 other row(s)", out)

    def test_sa_read_not_the_fixture_fails(self):
        for old, new in (("ParamForced|0|0|1|0|0", "ParamForced|0|0|0|0|0"),
                         ("SnapAllow|0|0|0|1|0", "SnapAllow|0|0|0|3|0"),
                         ("RcsiOn|0|0|0|0|1", "RcsiOn|0|0|0|0|0"),
                         ("VerControl|0|0|0|0|0", "VerControl|0|0|0|0|1"),
                         ("ParamForced|0|0|1|0|0", "ParamForced|0|0|1|1|0"),
                         ("ParamForced|0|0|1|0|0", "ParamForced|6|0|1|0|0"),
                         ("ParamForced|0|0|1|0|0", "ParamForced|0|1|1|0|0"),
                         ("DB|8|VerControl|0|0|0|0|0;", "")):
            sa = SA.replace(old, new)
            self.assertNotEqual(sa, SA)
            rc, out = run_on({"rows": ROWS}, sa)
            self.assertEqual(rc, 1, new)
            self.assertIn("as planted", out, new)

    def test_unreadable_sa_value_fails(self):
        for bad in ("DB|9|Closed|0|0|-1|-1|-1;", "DB|9|Closed|0|0|0|4|0;", "DB|9|Closed|0|0|2|0|0;"):
            rc, out = run_on({"rows": ROWS}, SA + bad)
            self.assertEqual(rc, 1, bad)
            self.assertIn("no documented value", out, bad)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AV.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AV.COLS[i], (r, i, out))

    def test_failures(self):
        control = ["VerControl", AV.RC, "ON", AV.NOTE_RCSI]
        cases = {
            "no rows": {"rows": []},
            "one missing": {"rows": ROWS[:2]},
            "duplicate": {"rows": ROWS + ROWS[:1]},
            "control listed": {"rows": ROWS + [control]},
            "system listed": {"rows": ROWS + [["msdb", AV.RC, "ON", AV.NOTE_RCSI]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S60["unjudged"]["error"]},
            "sentinel row": {"rows": ROWS + [["(not readable)", "(sys.databases)", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:3]]},
            "non-string": {"rows": [[1, AV.PF, "FORCED", AV.NOTE_FORCED]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", SA[:-1], SA + ";", SA + "DB|5|Dup|0|0|0|0|0;", SA + "DB|9|ParamForced|0|0|0|0|0;",
                     SA + "DB|9|Bad Name|0|0|0|0|0;", SA + "DB|0|Zero|0|0|0|0|0;", SA + "DB|09|Lead|0|0|0|0|0;",
                     SA + "DB|9|X|0|2|0|0|0;", SA + "DB|9|X|0|0|0|0;", SA + "DB|9|X|0|0|0|0|0|1;",
                     SA + "DB|9|X|0|0|\u00b9|0|0;", SA + "DB|9|X|0|0|0|-2|0;", SA + "XX|9|X|0|0|0|0|0;",
                     SA + "DB|9|X|0|0|0|0|" + "9" * 5000 + ";", " " + SA):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[-40:])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[-40:], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S60": NaN}}}',
                    '{"results": {"server": {"S60": {"rows": [["a", Infinity, "0", "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S60": {"rows": ROWS}}, "db": {}}})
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
        for s in ("CREATE DATABASE ParamForced;", "CREATE DATABASE SnapAllow;", "CREATE DATABASE RcsiOn;",
                  "CREATE DATABASE VerControl;", "ALTER DATABASE ParamForced SET PARAMETERIZATION FORCED;",
                  "ALTER DATABASE SnapAllow SET ALLOW_SNAPSHOT_ISOLATION ON;",
                  "ALTER DATABASE RcsiOn SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;"):
            self.assertIn(s, sql)
        self.assertNotIn("ALTER DATABASE VerControl", sql)
        for bad in ("RECONFIGURE", "sp_configure", "SHUTDOWN", "grant-reader"):
            self.assertNotIn(bad, sql)
        for code in ("50170", "50171", "50172", "50173", "50174"):
            self.assertIn(f"THROW {code}", sql)
        self.assertLess(sql.index("THROW 50170"), sql.index("CREATE DATABASE ParamForced"))
        self.assertGreater(sql.index("THROW 50171"), sql.index("READ_COMMITTED_SNAPSHOT ON WITH"))
        self.assertEqual(AV.SEEDED, {"ParamForced": (1, 0, 0), "SnapAllow": (0, 1, 0), "RcsiOn": (0, 0, 1),
                                     "VerControl": (0, 0, 0)})

    def test_gates_check_all_three_settings_per_database(self):
        for name in AV.SEEDED:
            gate = re.search(r"WHERE name = N'" + name + r"'(.*?)\)\s*\n\s*THROW", self.sql, re.S)
            self.assertIsNotNone(gate, name)
            assert gate is not None
            for col in ("is_parameterization_forced", "snapshot_isolation_state", "is_read_committed_snapshot_on"):
                self.assertIn(col, gate.group(1), (name, col))

    def test_throw_codes_unique_across_seeds(self):
        lab = os.path.join(ROOT, "lab")
        for name in os.listdir(lab):
            if name.endswith(".sql") and name != "seed-versioning.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(other & {"50170", "50171", "50172", "50173", "50174"}, name)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-versioning.sql"')
        # Creates databases, so it runs before seed-triggers (its DDL trigger fires on CREATE DATABASE)
        # and before the reader is created; it has no RECONFIGURE, and it runs before seed-plancache
        # (a database-level option change can flush that database's plans, not the plan cache fixture).
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertEqual(sh.count('seed-versioning.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("VERSIONING=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-durability.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-versioning.py" "$OUT/results.json" "$VERSIONING"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-versioning.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        for col in ("is_parameterization_forced", "snapshot_isolation_state", "is_read_committed_snapshot_on"):
            self.assertIn(col, block)
        self.assertIn('echo "FAIL: could not read parameterization and row versioning settings as sa"; exit 1',
                      block)
        self.assertIn("Proof 34", block)

    def test_sa_read_collates_catalog_text(self):
        # Msg 451 guard: the only catalog string in the CONCAT is name, with COLLATE DATABASE_DEFAULT.
        read = self.sh.index("VERSIONING=$(echo")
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
