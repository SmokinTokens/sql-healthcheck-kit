"""lab/assert-autostats.py (lab proof 36, S63): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed
before seed-triggers and the reader, reads the settings as sa and runs the assert
(grant-reader.sql untouched, no RECONFIGURE, no trigger).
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
ASSERT = os.path.join(ROOT, "lab", "assert-autostats.py")
SEED = os.path.join(ROOT, "lab", "seed-autostats.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s63_autostats import run as run_sql  # noqa: E402

S63 = next(c for c in SERVER_CHECKS if c["id"] == "S63")
_spec = importlib.util.spec_from_file_location("assert_autostats", ASSERT)
assert _spec is not None and _spec.loader is not None
AA = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AA)

SYS = "DB|1|master|0|0|0|1;DB|2|tempdb|0|0|0|1;DB|3|model|0|0|1|0;DB|4|msdb|0|0|1|1;"
LAB = "DB|5|NoAutoCreate|0|0|0|0;DB|6|RecTrig|0|0|1|1;DB|7|AcsControl|0|0|1|0;"
# Other lab databases at the defaults (auto create ON, recursive triggers OFF), one of them not ONLINE.
OTHER = "DB|8|DemoShop|0|0|1|0;DB|9|StateOffline|6|0|-1|-1;"
SA = SYS + LAB + OTHER
ROWS = [["NoAutoCreate", "auto create statistics", "OFF", "medium", AA.NOTE_ACS],
        ["RecTrig", "recursive triggers", "ON", "low", AA.NOTE_RT]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S63": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


def _sql_rows(dbs):
    """Run the shipped SQL on SQLite for sa's parsed read; return {(db, setting): row}."""
    def n(v):
        return None if v == -1 else v
    rows = [(name, i, n(st), 9 if sn else None, n(acs), n(rt))
            for name, (i, st, sn, acs, rt) in dbs.items()]
    return {(r[0], r[1]): r for r in run_sql(rows, system=[])}


class AssertAutoStatsTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AA.NOTE_ACS, AA.NOTE_RT):
            self.assertIn(text, S63["sql"])
        for s in ("'auto create statistics', 'OFF', 'medium'", "'recursive triggers', 'ON', 'low'"):
            self.assertIn(s, S63["sql"])
        self.assertEqual(S63["cols"], AA.COLS)
        self.assertEqual(AA.WIDTH, len(S63["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for dbid, state, snap, acs, rt in itertools.product((3, 5), (0, 1, 6), (0, 1), (0, 1), (0, 1)):
            dbs = {"X": (dbid, state, snap, acs, rt)}
            self.assertEqual(_sql_rows(dbs), AA.predict(dbs), dbs)
        dbs = AA.parse_sa(SA)
        self.assertEqual(_sql_rows({k: v for k, v in dbs.items() if v[0] > 4}), AA.predict(dbs))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(sorted(AA.predict(AA.parse_sa(SA)).values()), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S63 and listed exactly the 2 row(s)"), out)
        self.assertIn("offline only", out)

    def test_other_database_with_non_default_fails_the_fixture(self):
        # Both settings are at their defaults for new databases: any other lab database that
        # differs is a fixture surprise, even if the reader lists it correctly.
        for add, extra in (("DB|10|Surprise|0|0|0|0;", ["Surprise", "auto create statistics", "OFF", "medium",
                                                         AA.NOTE_ACS]),
                           ("DB|10|Surprise|0|0|1|1;", ["Surprise", "recursive triggers", "ON", "low", AA.NOTE_RT])):
            for rows in (ROWS, ROWS + [extra]):
                rc, out = run_on({"rows": rows}, SA + add)
                self.assertEqual(rc, 1, out)
                self.assertIn("1 unexpected non-default setting(s)", out)

    def test_sa_read_not_the_fixture_fails(self):
        for old, new in (("NoAutoCreate|0|0|0|0", "NoAutoCreate|0|0|1|0"),
                         ("NoAutoCreate|0|0|0|0", "NoAutoCreate|0|0|0|1"),
                         ("RecTrig|0|0|1|1", "RecTrig|0|0|1|0"),
                         ("RecTrig|0|0|1|1", "RecTrig|0|0|0|1"),
                         ("AcsControl|0|0|1|0", "AcsControl|0|0|0|0"),
                         ("AcsControl|0|0|1|0", "AcsControl|0|0|1|1"),
                         ("RecTrig|0|0|1|1", "RecTrig|6|0|1|1"),
                         ("RecTrig|0|0|1|1", "RecTrig|0|1|1|1"),
                         ("DB|7|AcsControl|0|0|1|0;", "")):
            sa = SA.replace(old, new)
            self.assertNotEqual(sa, SA)
            rc, out = run_on({"rows": ROWS}, sa)
            self.assertEqual(rc, 1, new)
            self.assertIn("as planted", out, new)

    def test_unreadable_sa_value_fails(self):
        for bad in ("DB|10|Closed|0|0|-1|-1;", "DB|10|Closed|0|0|2|0;", "DB|10|Closed|0|0|1|2;"):
            rc, out = run_on({"rows": ROWS}, SA + bad)
            self.assertEqual(rc, 1, bad)
            self.assertIn("no documented value", out, bad)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AA.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AA.COLS[i], (r, i, out))

    def test_concern_swapped_fails(self):
        rows = [list(x) for x in ROWS]
        rows[0][3], rows[1][3] = "low", "medium"
        rc, out = run_on({"rows": rows})
        self.assertEqual(rc, 1)
        self.assertIn("concern", out)

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "one missing": {"rows": ROWS[:1]},
            "duplicate": {"rows": ROWS + ROWS[:1]},
            "control listed": {"rows": ROWS + [["AcsControl", "recursive triggers", "ON", "low", AA.NOTE_RT]]},
            "other listed": {"rows": ROWS + [["DemoShop", "auto create statistics", "OFF", "medium", AA.NOTE_ACS]]},
            "system listed": {"rows": ROWS + [["master", "auto create statistics", "OFF", "medium", AA.NOTE_ACS]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S63["unjudged"]["error"]},
            "sentinel row": {"rows": ROWS + [["(not readable)", "(sys.databases)", "unknown", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:4]]},
            "non-string": {"rows": [[1] + ROWS[0][1:]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", SA[:-1], SA + ";", SA + "DB|5|Dup|0|0|1|0;", SA + "DB|10|RecTrig|0|0|1|0;",
                     SA + "DB|10|Bad Name|0|0|1|0;", SA + "DB|0|Zero|0|0|1|0;", SA + "DB|010|Lead|0|0|1|0;",
                     SA + "DB|10|X|0|2|1|0;", SA + "DB|10|X|0|0|1;", SA + "DB|10|X|0|0|1|0|1;",
                     SA + "DB|10|X|0|0|\u00b9|0;", SA + "DB|10|X|0|0|-2|0;", SA + "XX|10|X|0|0|1|0;",
                     SA + "DB|10|X|0|0|1|" + "9" * 5000 + ";", " " + SA):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[-40:])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[-40:], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S63": NaN}}}',
                    '{"results": {"server": {"S63": {"rows": [["a", "b", "c", Infinity, "x"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S63": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)

    def test_duplicate_json_keys_fail(self):
        # json.load keeps the last repeated key; a later valid S63 or rows must not hide an
        # earlier error or unexpected row.
        rows = json.dumps(ROWS)
        extra = json.dumps(ROWS + [["DemoShop", "auto create statistics", "OFF", "medium", AA.NOTE_ACS]])
        for raw in ('{"results": {"server": {"S63": {"error": "boom"}, "S63": {"rows": ' + rows + '}}, "db": {}}}',
                    '{"results": {"server": {"S63": {"rows": ' + extra + ', "rows": ' + rows + '}}, "db": {}}}',
                    '{"results": {"server": {}, "server": {"S63": {"rows": ' + rows + '}}, "db": {}}}'):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw[:60])
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], raw[:60])
        rc, out = run_on(None, raw='{"results": {"server": {"S63": {"rows": ' + rows + '}}, "db": {}}}')
        self.assertEqual(rc, 0, out)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_and_gates(self):
        sql = self.sql
        self.assertIn("LAB ONLY. Never run this on a real server.", sql)
        for s in ("CREATE DATABASE NoAutoCreate;", "CREATE DATABASE RecTrig;", "CREATE DATABASE AcsControl;",
                  "ALTER DATABASE NoAutoCreate SET AUTO_CREATE_STATISTICS OFF;",
                  "ALTER DATABASE NoAutoCreate SET RECURSIVE_TRIGGERS OFF;",
                  "ALTER DATABASE RecTrig SET AUTO_CREATE_STATISTICS ON;",
                  "ALTER DATABASE RecTrig SET RECURSIVE_TRIGGERS ON;",
                  "ALTER DATABASE AcsControl SET AUTO_CREATE_STATISTICS ON;",
                  "ALTER DATABASE AcsControl SET RECURSIVE_TRIGGERS OFF;"):
            self.assertIn(s, sql)
        self.assertNotIn("ALTER DATABASE AcsControl SET RECURSIVE_TRIGGERS ON", sql)
        self.assertNotIn("ALTER DATABASE AcsControl SET AUTO_CREATE_STATISTICS OFF", sql)
        for bad in ("RECONFIGURE", "sp_configure", "SHUTDOWN", "grant-reader", "CREATE TRIGGER", "ON ALL SERVER",
                    "sp_add_job", "msdb", "sp_cdc", "CREATE TABLE", "ANSI_"):
            self.assertNotIn(bad, sql)
        for code in ("50190", "50191", "50192", "50193"):
            self.assertIn(f"THROW {code}", sql)
        self.assertNotIn("THROW 50194", sql)
        self.assertLess(sql.index("THROW 50190"), sql.index("CREATE DATABASE NoAutoCreate"))
        self.assertGreater(sql.index("THROW 50191"), sql.rindex("ALTER DATABASE"))
        self.assertEqual(AA.SEEDED, {"NoAutoCreate": (0, 0), "RecTrig": (1, 1), "AcsControl": (1, 0)})

    def test_gates_check_both_settings_per_database(self):
        for name in AA.SEEDED:
            gate = re.search(r"WHERE name = N'" + name + r"'(.*?)\)\s*\n\s*THROW", self.sql, re.S)
            self.assertIsNotNone(gate, name)
            assert gate is not None
            for col in ("is_auto_create_stats_on", "is_recursive_triggers_on"):
                self.assertIn(col, gate.group(1), (name, col))

    def test_throw_codes_unique_across_seeds(self):
        lab = os.path.join(ROOT, "lab")
        for name in os.listdir(lab):
            if name.endswith(".sql") and name != "seed-autostats.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(other & {"50190", "50191", "50192", "50193"}, name)

    def test_fixture_names_unique_across_seeds(self):
        lab = os.path.join(ROOT, "lab")
        for name in os.listdir(lab):
            if name.endswith(".sql") and name != "seed-autostats.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    text = f.read()
                for db in AA.SEEDED:
                    self.assertNotRegex(text, r"\b" + db + r"\b", (name, db))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-autostats.sql"')
        # Creates databases, so it runs before seed-triggers (its DDL trigger fires on CREATE DATABASE)
        # and before the reader is created; it has no RECONFIGURE, and it runs before seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertEqual(sh.count('seed-autostats.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("AUTOSTATS=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-asyncstats.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-autostats.py" "$OUT/results.json" "$AUTOSTATS"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-autostats.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.databases ORDER BY database_id", block)
        for col in ("is_auto_create_stats_on", "is_recursive_triggers_on"):
            self.assertIn(col, block)
        self.assertIn('echo "FAIL: could not read auto create statistics and recursive triggers settings as sa"; '
                      'exit 1', block)
        self.assertIn("Proof 36", block)

    def test_sa_read_collates_catalog_text(self):
        read = self.sh.index("AUTOSTATS=$(echo")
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
