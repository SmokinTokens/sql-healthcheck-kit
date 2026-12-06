"""lab/assert-cdc.py (lab proof 38, S61): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed right after
seed-triggers (CDC creates the server trigger tr_MScdc_db_ddl_event) and before the reader,
reads the flags as sa and runs the assert (grant-reader.sql untouched, no RECONFIGURE)."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-cdc.py")
SEED = os.path.join(ROOT, "lab", "seed-cdc.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s61_cdc import run as run_sql  # noqa: E402

S61 = next(c for c in SERVER_CHECKS if c["id"] == "S61")
_spec = importlib.util.spec_from_file_location("assert_cdc", ASSERT)
assert _spec is not None and _spec.loader is not None
AC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AC)

SYS = ("DB|1|master|0|0|0|0|0|0|NOTHING;DB|2|tempdb|0|0|0|0|0|0|NOTHING;DB|3|model|0|0|0|0|0|0|NOTHING;"
       "DB|4|msdb|0|0|0|0|0|0|NOTHING;")
LAB = "DB|5|CdcOn|0|0|1|0|0|0|NOTHING;DB|6|CdcControl|0|0|0|0|0|0|NOTHING;"
SA = SYS + LAB
ROWS = [["CdcOn", AC.CDC, "NOTHING", AC.NOTE[AC.CDC]]]
CODES = ("50175", "50176", "50177", "50178", "50179")


def run_on(check, sa_text=SA, raw=None, pre=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S61": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text if pre is None else pre, sa_text],
                           capture_output=True, text=True)
        return r.returncode, r.stdout


def _sql_rows(dbs):
    """Run the shipped SQL on SQLite for sa's parsed read; return {(db, feature): row}."""
    def n(v):
        return None if v == -1 else v
    rows = [(name, i, n(st), 9 if sn else None, *[n(f) for f in flags], None if w == "-" else w)
            for name, (i, st, sn, flags, w) in dbs.items()]
    return {(r[0], r[1]): r for r in run_sql(rows, system=[])}


class AssertCdcTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for feature, note in AC.NOTE.items():
            self.assertIn(f"'{feature}'", S61["sql"])
            self.assertIn(note, S61["sql"])
        self.assertEqual(S61["cols"], AC.COLS)
        self.assertEqual(AC.WIDTH, len(S61["cols"]))
        self.assertIn("'(not recorded)'", S61["sql"])

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for dbid, state, snap, cdc, pub, merge, dist, wait in itertools.product(
                (3, 5), (0, 1, 6), (0, 1), (0, 1), (0, 1), (0, 1), (0, 1), ("NOTHING", "REPLICATION", "-")):
            dbs = {"X": (dbid, state, snap, (cdc, pub, merge, dist), wait)}
            self.assertEqual(_sql_rows(dbs), AC.predict(dbs), dbs)
        dbs = AC.parse_sa(SA)
        self.assertEqual(_sql_rows({k: v for k, v in dbs.items() if v[0] > 4}), AC.predict(dbs))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(sorted(AC.predict(AC.parse_sa(SA)).values()), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S61 and listed exactly the 1 row(s)"), out)
        self.assertIn("log_reuse_wait NOTHING", out)
        self.assertIn("0 other row(s)", out)
        self.assertIn("offline only", out)

    def test_unstable_reads_are_inconclusive(self):
        # Review r1: log_reuse_wait_desc can change at a checkpoint between the reader's run and
        # sa's read; a change in a listed row or any flag is exit 4 (not evidence), never a pass or FAIL.
        moved = SA.replace("CdcOn|0|0|1|0|0|0|NOTHING", "CdcOn|0|0|1|0|0|0|REPLICATION")
        for pre, post in ((SA, moved), (moved, SA),
                          (SA, SA.replace("CdcControl|0|0|0|0|0|0", "CdcControl|0|0|0|1|0|0")),
                          (SA, SA + "DB|9|Late|0|0|0|0|0|0|NOTHING;")):
            rc, out = run_on({"rows": ROWS}, post, pre=pre)
            self.assertEqual(rc, 4, (pre[-60:], post[-60:], out))
            self.assertTrue(out.startswith("INCONCLUSIVE"), out)
        # A wait change in a database S61 does not list does not matter.
        quiet = SA.replace("CdcControl|0|0|0|0|0|0|NOTHING", "CdcControl|0|0|0|0|0|0|LOG_BACKUP")
        rc, out = run_on({"rows": ROWS}, quiet, pre=SA)
        self.assertEqual(rc, 0, out)
        self.assertIn("reads before and after the reader's run agreed", out)
        # A malformed first read is a FAIL, not inconclusive.
        rc, out = run_on({"rows": ROWS}, SA, pre="x")
        self.assertEqual(rc, 1)
        self.assertTrue(out.startswith("FAIL: SA_READ"), out)

    def test_wait_is_compared(self):
        sa = SA.replace("CdcOn|0|0|1|0|0|0|NOTHING", "CdcOn|0|0|1|0|0|0|REPLICATION")
        rc, out = run_on({"rows": ROWS}, sa)
        self.assertEqual(rc, 1)
        self.assertIn("differs from sa's read in: log_reuse_wait", out)
        rc, out = run_on({"rows": [["CdcOn", AC.CDC, "REPLICATION", AC.NOTE[AC.CDC]]]}, sa)
        self.assertEqual(rc, 0, out)

    def test_other_lab_database_must_be_listed(self):
        sa = SA + "DB|9|distribution|0|0|0|0|0|1|NOTHING;"
        extra = ["distribution", AC.DIST, "NOTHING", AC.NOTE[AC.DIST]]
        rc, out = run_on({"rows": ROWS}, sa)
        self.assertEqual(rc, 1)
        self.assertIn("did not list distribution", out)
        rc, out = run_on({"rows": ROWS + [extra]}, sa)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 other row(s)", out)

    def test_sa_read_not_the_fixture_fails(self):
        for old, new in (("CdcOn|0|0|1|0|0|0", "CdcOn|0|0|0|0|0|0"),
                         ("CdcOn|0|0|1|0|0|0", "CdcOn|0|0|1|1|0|0"),
                         ("CdcOn|0|0|1|0|0|0", "CdcOn|6|0|1|0|0|0"),
                         ("CdcOn|0|0|1|0|0|0", "CdcOn|0|1|1|0|0|0"),
                         ("CdcControl|0|0|0|0|0|0", "CdcControl|0|0|1|0|0|0"),
                         ("CdcControl|0|0|0|0|0|0", "CdcControl|0|0|0|0|0|1"),
                         ("DB|6|CdcControl|0|0|0|0|0|0|NOTHING;", "")):
            sa = SA.replace(old, new)
            self.assertNotEqual(sa, SA)
            rc, out = run_on({"rows": ROWS}, sa)
            self.assertEqual(rc, 1, new)
            self.assertIn("as planted", out, new)

    def test_unreadable_sa_value_fails(self):
        for bad in ("DB|9|Closed|0|0|-1|-1|-1|-1|-;", "DB|9|Closed|0|0|2|0|0|0|NOTHING;",
                    "DB|9|Closed|0|0|0|0|0|-1|NOTHING;"):
            rc, out = run_on({"rows": ROWS}, SA + bad)
            self.assertEqual(rc, 1, bad)
            self.assertIn("no documented flag value", out, bad)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AC.WIDTH):
            rows = [list(x) for x in ROWS]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AC.COLS[i], (i, out))

    def test_failures(self):
        control = ["CdcControl", AC.CDC, "NOTHING", AC.NOTE[AC.CDC]]
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + ROWS},
            "control listed": {"rows": ROWS + [control]},
            "system listed": {"rows": ROWS + [["msdb", AC.CDC, "NOTHING", AC.NOTE[AC.CDC]]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S61["unjudged"]["error"]},
            "sentinel row": {"rows": ROWS + [["(not readable)", "unknown", "(sys.databases)", "x"]]},
            "short row": {"rows": [ROWS[0][:3]]},
            "non-string": {"rows": [[1, AC.CDC, "NOTHING", AC.NOTE[AC.CDC]]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", SA[:-1], SA + ";", SA + "DB|5|Dup|0|0|0|0|0|0|NOTHING;",
                     SA + "DB|9|CdcOn|0|0|0|0|0|0|NOTHING;", SA + "DB|9|Bad Name|0|0|0|0|0|0|NOTHING;",
                     SA + "DB|0|Zero|0|0|0|0|0|0|NOTHING;", SA + "DB|09|Lead|0|0|0|0|0|0|NOTHING;",
                     SA + "DB|9|X|0|2|0|0|0|0|NOTHING;", SA + "DB|9|X|0|0|0|0|0|NOTHING;",
                     SA + "DB|9|X|0|0|0|0|0|0|NOTHING|1;", SA + "DB|9|X|0|0|\u00b9|0|0|0|NOTHING;",
                     SA + "DB|9|X|0|0|0|-2|0|0|NOTHING;", SA + "XX|9|X|0|0|0|0|0|0|NOTHING;",
                     SA + "DB|9|X|0|0|0|0|0|0|BOGUS;", SA + "DB|9|X|0|0|0|0|0|0|;",
                     SA + "DB|9|X|0|0|0|0|0|" + "9" * 5000 + "|NOTHING;", " " + SA):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[-40:])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[-40:], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S61": NaN}}}',
                    '{"results": {"server": {"S61": {"rows": [["a", Infinity, "0", "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S61": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        for argv in (["x"], ["x", SA]):
            r = subprocess.run([sys.executable, "-I", ASSERT] + argv, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_and_gates(self):
        sql = self.sql
        self.assertIn("LAB ONLY. Never run this on a real server.", sql)
        for s in ("CREATE DATABASE CdcOn;", "CREATE DATABASE CdcControl;", "USE CdcOn;",
                  "EXEC sys.sp_cdc_enable_db;"):
            self.assertIn(s, sql)
        # Only the database is enabled: no table capture, so no Agent job is needed.
        for bad in ("RECONFIGURE", "sp_configure", "SHUTDOWN", "grant-reader", "sp_cdc_enable_table",
                    "sp_replicationdboption", "sp_adddistributor", "USE CdcControl"):
            self.assertNotIn(bad, sql)
        for code in CODES:
            self.assertIn(f"THROW {code}", sql)
        self.assertLess(sql.index("THROW 50175"), sql.index("CREATE DATABASE CdcOn"))
        self.assertGreater(sql.index("THROW 50176"), sql.index("EXEC sys.sp_cdc_enable_db"))
        self.assertEqual(AC.SEEDED, {"CdcOn": (1, 0, 0, 0), "CdcControl": (0, 0, 0, 0)})

    def test_gates_check_all_four_flags_per_database(self):
        for name in AC.SEEDED:
            gate = re.search(r"WHERE name = N'" + name + r"'(.*?)\)\s*\n\s*THROW", self.sql, re.S)
            self.assertIsNotNone(gate, name)
            assert gate is not None
            for col in ("is_cdc_enabled", "is_published", "is_merge_published", "is_distributor"):
                self.assertIn(col, gate.group(1), (name, col))

    def test_throw_codes_unique_across_seeds(self):
        lab = os.path.join(ROOT, "lab")
        for name in os.listdir(lab):
            if name.endswith(".sql") and name != "seed-cdc.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(other & set(CODES), name)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-cdc.sql"')
        # sys.sp_cdc_enable_db creates the server trigger tr_MScdc_db_ddl_event, which trips
        # seed-triggers' fresh-container guard (Msg 50080, Lead diagnosis 12-06), so seed-cdc runs
        # right AFTER seed-triggers (lab_ddl_createdb fires on its CREATE DATABASE: a no-op body)
        # and before the reader is created. It has no RECONFIGURE, so running after seed-plancache
        # does not clear the plan cache fixture.
        trig = sh.index('as_sa "$HERE/seed-triggers.sql"')
        self.assertLess(trig, seed)
        self.assertNotIn("as_sa", sh[trig + 1:seed].replace('as_sa "$HERE/seed-triggers.sql"', ""))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(sh.index('as_sa "$HERE/seed-plancache.sql"'), seed)
        self.assertEqual(sh.count('seed-cdc.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        main_run = sh.rindex("python3 -m sqlhc --server localhost --user hc_reader")
        func = sh.index("cdc_read() {")
        pre = sh.index("CDCFLAGS_PRE=$(cdc_read) || exit 1")
        post = sh.index("CDCFLAGS=$(cdc_read) || exit 1")
        # Review r1: sa reads just before and just after the reader's main run.
        self.assertLess(func, pre)
        self.assertLess(pre, main_run)
        self.assertNotIn("as_sa", sh[pre:main_run])
        self.assertNotIn("python3", sh[pre:main_run])
        self.assertLess(main_run, post)
        self.assertLess(sh.index('assert-versioning.py" "$OUT'), post)
        call = 'python3 "$HERE/assert-cdc.py" "$OUT/results.json" "$CDCFLAGS_PRE" "$CDCFLAGS"'
        self.assertLess(post, sh.index(call))
        self.assertEqual(sh.count("assert-cdc.py\" "), 1)
        block = sh[func:sh.index("CDCFLAGS_PRE=")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        for col in ("is_cdc_enabled", "is_published", "is_merge_published", "is_distributor",
                    "log_reuse_wait_desc"):
            self.assertIn(col, block)
        self.assertIn('echo "FAIL: could not read change data capture and replication flags as sa" >&2; return 1',
                      block)
        self.assertIn("Proof 38", sh[post:sh.index(call)])

    def test_sa_read_collates_catalog_text(self):
        # Msg 451 guard: every catalog string in the CONCAT carries COLLATE DATABASE_DEFAULT.
        read = self.sh.index("  v=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        self.assertIn("name COLLATE DATABASE_DEFAULT", line)
        self.assertIn("log_reuse_wait_desc COLLATE DATABASE_DEFAULT", line)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
