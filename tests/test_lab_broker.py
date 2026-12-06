"""lab/assert-broker.py (lab proof 35, S62): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed
before seed-triggers and the reader, reads the settings as sa and runs the assert
(grant-reader.sql untouched, no RECONFIGURE).
"""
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
ASSERT = os.path.join(ROOT, "lab", "assert-broker.py")
SEED = os.path.join(ROOT, "lab", "seed-broker.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s62_broker import run as run_sql  # noqa: E402

S62 = next(c for c in SERVER_CHECKS if c["id"] == "S62")
_spec = importlib.util.spec_from_file_location("assert_broker", ASSERT)
assert _spec is not None and _spec.loader is not None
AB = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AB)

SYS = "DB|1|master|0|0|0|0|1;DB|2|tempdb|0|0|1|1|1;DB|3|model|0|0|0|1|0;DB|4|msdb|0|0|1|0|1;"
LAB = ("DB|5|BrokerOn|0|0|1|0|1;DB|6|StatsAsync|0|0|0|1|1;DB|7|AsyncNoEff|0|0|0|1|0;"
       "DB|8|BrkControl|0|0|0|0|1;")
SA = SYS + LAB
ROWS = [["AsyncNoEff", AB.AS, "ON (no effect)", AB.NOTE_AS_NOEFF],
        ["BrokerOn", AB.SB, "ON", AB.NOTE_SB],
        ["StatsAsync", AB.AS, "ON", AB.NOTE_AS]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S62": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


def _sql_rows(dbs):
    """Run the shipped SQL on SQLite for sa's parsed read; return {(db, setting): row}."""
    def n(v):
        return None if v == -1 else v
    rows = [(name, i, n(st), 9 if sn else None, n(sb), n(asy), n(au))
            for name, (i, st, sn, sb, asy, au) in dbs.items()]
    return {(r[0], r[1]): r for r in run_sql(rows, system=[])}


class AssertBrokerTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AB.NOTE_SB, AB.NOTE_AS, AB.NOTE_AS_NOEFF, AB.SB, AB.AS):
            self.assertIn(text, S62["sql"])
        self.assertIn("'ON (no effect)'", S62["sql"])
        self.assertEqual(S62["cols"], AB.COLS)
        self.assertEqual(AB.WIDTH, len(S62["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for dbid, state, snap, sb, asy, au in itertools.product((3, 5), (0, 1, 6), (0, 1), (0, 1), (0, 1), (0, 1)):
            dbs = {"X": (dbid, state, snap, sb, asy, au)}
            self.assertEqual(_sql_rows(dbs), AB.predict(dbs), dbs)
        dbs = AB.parse_sa(SA)
        self.assertEqual(_sql_rows({k: v for k, v in dbs.items() if v[0] > 4}), AB.predict(dbs))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(sorted(AB.predict(AB.parse_sa(SA)).values()), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S62 and listed exactly the 3 row(s)"), out)
        self.assertIn("0 other row(s)", out)
        self.assertIn("offline only", out)

    def test_other_lab_database_with_default_broker_must_be_listed(self):
        # New databases have Service Broker on by default, so other lab databases are listed too.
        sa = SA + "DB|9|DemoShop|0|0|1|0|1;"
        extra = ["DemoShop", AB.SB, "ON", AB.NOTE_SB]
        rc, out = run_on({"rows": ROWS}, sa)
        self.assertEqual(rc, 1)
        self.assertIn("did not list DemoShop", out)
        rc, out = run_on({"rows": ROWS + [extra]}, sa)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 other row(s)", out)

    def test_sa_read_not_the_fixture_fails(self):
        for old, new in (("BrokerOn|0|0|1|0|1", "BrokerOn|0|0|0|0|1"),
                         ("BrokerOn|0|0|1|0|1", "BrokerOn|0|0|1|1|1"),
                         ("StatsAsync|0|0|0|1|1", "StatsAsync|0|0|0|1|0"),
                         ("StatsAsync|0|0|0|1|1", "StatsAsync|0|0|1|1|1"),
                         ("AsyncNoEff|0|0|0|1|0", "AsyncNoEff|0|0|0|1|1"),
                         ("BrkControl|0|0|0|0|1", "BrkControl|0|0|1|0|1"),
                         ("BrkControl|0|0|0|0|1", "BrkControl|0|0|0|1|1"),
                         ("BrokerOn|0|0|1|0|1", "BrokerOn|6|0|1|0|1"),
                         ("BrokerOn|0|0|1|0|1", "BrokerOn|0|1|1|0|1"),
                         ("DB|8|BrkControl|0|0|0|0|1;", "")):
            sa = SA.replace(old, new)
            self.assertNotEqual(sa, SA)
            rc, out = run_on({"rows": ROWS}, sa)
            self.assertEqual(rc, 1, new)
            self.assertIn("as planted", out, new)

    def test_unreadable_sa_value_fails(self):
        for bad in ("DB|9|Closed|0|0|-1|-1|-1;", "DB|9|Closed|0|0|2|0|1;", "DB|9|Closed|0|0|0|0|2;"):
            rc, out = run_on({"rows": ROWS}, SA + bad)
            self.assertEqual(rc, 1, bad)
            self.assertIn("no documented value", out, bad)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AB.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AB.COLS[i], (r, i, out))

    def test_no_effect_value_swapped_fails(self):
        rows = [list(x) for x in ROWS]
        rows[0][2], rows[0][3] = "ON", AB.NOTE_AS
        rc, out = run_on({"rows": rows})
        self.assertEqual(rc, 1)
        self.assertIn("value, note", out)

    def test_failures(self):
        control = ["BrkControl", AB.SB, "ON", AB.NOTE_SB]
        cases = {
            "no rows": {"rows": []},
            "one missing": {"rows": ROWS[:2]},
            "duplicate": {"rows": ROWS + ROWS[:1]},
            "control listed": {"rows": ROWS + [control]},
            "system listed": {"rows": ROWS + [["msdb", AB.SB, "ON", AB.NOTE_SB]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S62["unjudged"]["error"]},
            "sentinel row": {"rows": ROWS + [["(not readable)", "(sys.databases)", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:3]]},
            "non-string": {"rows": [[1, AB.SB, "ON", AB.NOTE_SB]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", SA[:-1], SA + ";", SA + "DB|5|Dup|0|0|0|0|1;", SA + "DB|9|BrokerOn|0|0|0|0|1;",
                     SA + "DB|9|Bad Name|0|0|0|0|1;", SA + "DB|0|Zero|0|0|0|0|1;", SA + "DB|09|Lead|0|0|0|0|1;",
                     SA + "DB|9|X|0|2|0|0|1;", SA + "DB|9|X|0|0|0|0;", SA + "DB|9|X|0|0|0|0|1|1;",
                     SA + "DB|9|X|0|0|\u00b9|0|1;", SA + "DB|9|X|0|0|0|-2|1;", SA + "XX|9|X|0|0|0|0|1;",
                     SA + "DB|9|X|0|0|0|0|" + "9" * 5000 + ";", " " + SA):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[-40:])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[-40:], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S62": NaN}}}',
                    '{"results": {"server": {"S62": {"rows": [["a", Infinity, "0", "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S62": {"rows": ROWS}}, "db": {}}})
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
        for s in ("CREATE DATABASE BrokerOn;", "CREATE DATABASE StatsAsync;", "CREATE DATABASE AsyncNoEff;",
                  "CREATE DATABASE BrkControl;",
                  "ALTER DATABASE BrokerOn SET ENABLE_BROKER WITH ROLLBACK IMMEDIATE;",
                  "ALTER DATABASE StatsAsync SET AUTO_UPDATE_STATISTICS_ASYNC ON;",
                  "ALTER DATABASE AsyncNoEff SET AUTO_UPDATE_STATISTICS OFF;",
                  "ALTER DATABASE AsyncNoEff SET AUTO_UPDATE_STATISTICS_ASYNC ON;",
                  "ALTER DATABASE BrkControl SET DISABLE_BROKER WITH ROLLBACK IMMEDIATE;"):
            self.assertIn(s, sql)
        # The control explicitly turns broker off (new databases have it on by default).
        self.assertNotIn("ALTER DATABASE BrkControl SET ENABLE_BROKER", sql)
        self.assertNotIn("ALTER DATABASE BrkControl SET AUTO_UPDATE_STATISTICS_ASYNC ON", sql)
        for bad in ("RECONFIGURE", "sp_configure", "SHUTDOWN", "grant-reader", "NEW_BROKER",
                    "ERROR_BROKER_CONVERSATIONS", "CREATE QUEUE", "CREATE SERVICE", "CREATE TRIGGER",
                    "ON ALL SERVER", "sp_add_job", "msdb", "sp_cdc", "CREATE TABLE"):
            self.assertNotIn(bad, sql)
        for code in ("50180", "50181", "50182", "50183", "50184"):
            self.assertIn(f"THROW {code}", sql)
        self.assertLess(sql.index("THROW 50180"), sql.index("CREATE DATABASE BrokerOn"))
        self.assertGreater(sql.index("THROW 50181"), sql.rindex("ALTER DATABASE"))
        self.assertEqual(AB.SEEDED, {"BrokerOn": (1, 0, 1), "StatsAsync": (0, 1, 1), "AsyncNoEff": (0, 1, 0),
                                     "BrkControl": (0, 0, 1)})

    def test_gates_check_all_three_settings_per_database(self):
        for name in AB.SEEDED:
            gate = re.search(r"WHERE name = N'" + name + r"'(.*?)\)\s*\n\s*THROW", self.sql, re.S)
            self.assertIsNotNone(gate, name)
            assert gate is not None
            for col in ("is_broker_enabled", "is_auto_update_stats_async_on", "is_auto_update_stats_on"):
                self.assertIn(col, gate.group(1), (name, col))

    def test_throw_codes_unique_across_seeds(self):
        lab = os.path.join(ROOT, "lab")
        for name in os.listdir(lab):
            if name.endswith(".sql") and name != "seed-broker.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(other & {"50180", "50181", "50182", "50183", "50184"}, name)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-broker.sql"')
        # Creates databases, so it runs before seed-triggers (its DDL trigger fires on CREATE DATABASE)
        # and before the reader is created; it has no RECONFIGURE, and it runs before seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertEqual(sh.count('seed-broker.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("BROKER=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-versioning.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-broker.py" "$OUT/results.json" "$BROKER"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-broker.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        for col in ("is_broker_enabled", "is_auto_update_stats_async_on", "is_auto_update_stats_on"):
            self.assertIn(col, block)
        self.assertIn('echo "FAIL: could not read Service Broker and statistics update settings as sa"; exit 1',
                      block)
        self.assertIn("Proof 35", block)

    def test_sa_read_collates_catalog_text(self):
        read = self.sh.index("BROKER=$(echo")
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
