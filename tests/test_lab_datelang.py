"""lab/assert-datelang.py (lab proof 42, S68): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, that the seed keeps the reader's messages English, and that
lab/run-lab.sh runs the seed before seed-plancache and before the reader login is created, reads the
options and languages as sa and runs the assert (grant-reader.sql untouched)."""
import importlib.util
import itertools
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-datelang.py")
SEED = os.path.join(ROOT, "lab", "seed-datelang.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s68_datelang import LANGS, run as run_sql  # noqa: E402

S68 = next(c for c in SERVER_CHECKS if c["id"] == "S68")
_spec = importlib.util.spec_from_file_location("assert_datelang", ASSERT)
assert _spec is not None and _spec.loader is not None
AD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AD)

SA = ("O|default language|23|23|1;O|two digit year cutoff|2030|2030|1;"
      "L|23|British English|dmy|1;")
OPTS, LANGMAP = AD.parse_sa(SA)
ROWS = AD.predict(OPTS, LANGMAP)


def run_on(check, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "results.json")
        with open(path, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S68": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, path, sa], capture_output=True, text=True)
        return r.returncode, r.stdout


class PredictionTests(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual([r[0] for r in ROWS], [AD.LANG, AD.YEAR])
        self.assertEqual(ROWS[0][4], "British English (langid 23, dateformat dmy, datefirst 1)")
        self.assertIn("1931 to 2030", ROWS[1][7])

    def test_prediction_matches_shipped_sql(self):
        # Every combination of interesting values: the assert's rule == the shipped SQL on SQLite.
        langs = {row[0]: (row[1], row[2], row[3]) for row in LANGS}
        lang_vals = [0, 1, 23, 30, -1, 10000]
        year_vals = [2049, 2030, 1753, 9999, 1752, 10000]
        for li, lc, yi, yc, dyn in itertools.product(lang_vals, lang_vals[:4], year_vals, year_vals[:3], (0, 1)):
            opts = {AD.LANG: (li, lc, dyn), AD.YEAR: (yi, yc, dyn)}
            want = AD.predict(opts, langs)
            got = run_sql(lang=(li, lc), year=(yi, yc), dyn=dyn)
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), want, (li, lc, yi, yc, dyn))
        for skip in ((AD.LANG,), (AD.YEAR,)):
            opts = {AD.LANG: (23, 23, 1), AD.YEAR: (2030, 2030, 1)}
            for s in skip:
                del opts[s]
            got = run_sql(lang=(23, 23), year=(2030, 2030), skip=skip)
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), AD.predict(opts, langs), skip)

    def test_notes_match_sql_text(self):
        flat = S68["sql"]
        for note in (AD.NOTE_LANG_DEFAULT, AD.NOTE_LANG_SET, AD.NOTE_YEAR_DEFAULT, AD.NOTE_UNKNOWN,
                     AD.PENDING_RECONFIGURE, AD.PENDING_RESTART):
            self.assertIn(note, flat, note[:40])
        self.assertEqual(AD.COLS, S68["cols"])
        self.assertEqual(AD.WIDTH, len(S68["cols"]))


class AssertGateTests(unittest.TestCase):
    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S68"))
        self.assertIn(AD.OFFLINE, out)
        rc, out = run_on({"rows": list(reversed(ROWS))})
        self.assertEqual(rc, 0, out)

    def test_not_the_seeded_fixture(self):
        for text in (SA.replace("|23|23|1;O", "|2|2|1;O").replace("L|23|British English", "L|2|French"),
                     SA.replace("|2030|2030|", "|2049|2049|"),
                     SA.replace("|2030|2030|1;", "|2030|2030|0;"),
                     SA.replace("|2030|2030|", "|2030|2049|"),
                     SA.replace("British English|dmy|1", "British English|mdy|1"),
                     SA.replace("British English|dmy|1", "British English|dmy|7"),
                     SA.replace("L|23|British English|dmy|1;", ""),
                     SA + "L|0|English|mdy|7;"):
            parsed = AD.parse_sa(text)
            self.assertIsNotNone(parsed, text)
            rc, out = run_on({"rows": AD.predict(*parsed)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AD.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AD.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only language": {"rows": [ROWS[0]]},
            "only year": {"rows": [ROWS[1]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "langid label": {"rows": [ROWS[0][:4] + ["langid 23 (no sys.syslanguages row visible)"] + ROWS[0][5:],
                                      ROWS[1]]},
            "pending": {"rows": [ROWS[0][:6] + [AD.PENDING_RECONFIGURE, AD.NOTE_LANG_SET], ROWS[1]]},
            "extra unknown": {"rows": ROWS + [list(AD.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S68["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:7], ROWS[1]]},
            "non-string": {"rows": [[23] + ROWS[0][1:], ROWS[1]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        one = "O|two digit year cutoff|2030|2030|1;"
        for text in ("", "x", SA[:-1], one + one, "O|two digit year cutoff|2030|2030;",
                     "O|two digit year cutoff|2030|2030|2;", "O|fill factor (%)|0|0|0;", "X|default language|1|1|1;",
                     "O|two digit year cutoff|\u00b9030|2030|1;", "O|two digit year cutoff|2030|\u0661|1;",
                     "O|two digit year cutoff|" + "9" * 5000 + "|1|1;", "O|default language|2147483648|1|1;",
                     " " + SA, SA + " ", "O|default language|NULL|NULL|NULL;",
                     "L|23|British English|dmy|1;L|23|British English|dmy|1;", "L|23|British English|dmy|0;",
                     "L|23|British English|dmy|8;", "L|23|British English|xyz|1;", "L|23|Brit;sh|dmy|1;",
                     "L|23||dmy|1;", "L|x|British English|dmy|1;", "L|23|British English|dmy;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:40], out))
        rc, out = run_on({"rows": ROWS}, one)
        self.assertEqual(rc, 1)
        self.assertIn("seeded fixture", out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S68": NaN}}}',
                    '{"results": {"server": {"S68": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S68": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)

    def test_duplicate_keys_refused(self):
        rows = json.dumps(ROWS)
        for raw in (
            '{"results": {"server": {"S68": {"error": "boom"}, "S68": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S68": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S68": {"error": "x"}}, "server": {"S68": {"rows": ' + rows + '}}, "db": {}}}',
        ):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw)
            self.assertEqual(out.strip(), "FAIL: cannot read results JSON", raw)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_fixture_and_gates(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        self.assertIn("EXEC sp_configure 'default language', 23;", self.sql)
        self.assertIn("EXEC sp_configure 'two digit year cutoff', 2030;", self.sql)
        self.assertEqual(self.sql.count("EXEC sp_configure"), 2)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        self.assertNotIn("ALTER LOGIN", self.sql.upper())
        self.assertNotIn("CREATE LOGIN", self.sql.upper())
        set_at = self.sql.index("EXEC sp_configure 'default language'")
        for code in ("50240", "50241", "50242", "50243"):
            self.assertLess(self.sql.index(f"THROW {code}"), set_at, code)
        for code in ("50244", "50245"):
            self.assertGreater(self.sql.index(f"THROW {code}"), set_at, code)
        self.assertEqual(AD.SEEDED, {AD.LANG: (23, 23, 1), AD.YEAR: (2030, 2030, 1)})
        self.assertEqual(AD.SEEDED_LANGS, {23: ("British English", "dmy", 1)})

    def test_language_keeps_english_messages(self):
        # The reader login is created after this seed and gets the default language. runner.py
        # matches English server text ('Cannot open database'), so the seed must gate on English
        # messages (msglangid 1033) for the planted language.
        gate = self.sql[self.sql.rindex("IF NOT EXISTS (", 0, self.sql.index("THROW 50243")):
                        self.sql.index("THROW 50243")]
        self.assertIn("langid = 23", gate)
        self.assertIn("msglangid = 1033", gate)
        self.assertIn("dateformat = N'dmy'", gate)
        with open(os.path.join(ROOT, "sqlhc", "runner.py"), encoding="utf-8") as f:
            self.assertIn("Cannot open database", f.read())

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 6)
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-datelang.sql":
                with open(os.path.join(ROOT, "lab", fn), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(mine & other, fn)
        # S67 (in flight) uses 50227-50232; keep clear of it.
        self.assertFalse(mine & {str(n) for n in range(50227, 50233)})

    def _probe(self, code):
        end = self.sql.index("THROW " + code)
        start = self.sql.rindex("IF NOT EXISTS (", 0, end) + len("IF NOT EXISTS (")
        close = self.sql.rindex(")", start, end)
        probe = self.sql[start:close]
        self.assertTrue(probe.startswith("SELECT 1 FROM sys.configurations"), code)
        return probe

    def _hit(self, probe, rows):
        with closing(sqlite3.connect(":memory:")) as con:
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                        "is_dynamic INTEGER)")
            for r in rows:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", r)
            return bool(con.execute(probe).fetchall())

    def test_advanced_options_gate_refuses_a_pending_zero(self):
        probe = self._probe("50242")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_fresh_container_gates(self):
        lg = self._probe("50240")
        for in_use, cfg, ok in ((0, 0, True), (23, 23, False), (0, 23, False), (23, 0, False)):
            self.assertEqual(self._hit(lg, [("default language", cfg, in_use, 1)]), ok, (in_use, cfg))
        yr = self._probe("50241")
        for in_use, cfg, ok in ((2049, 2049, True), (2030, 2030, False), (2049, 2030, False)):
            self.assertEqual(self._hit(yr, [("two digit year cutoff", cfg, in_use, 1)]), ok, (in_use, cfg))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-datelang.sql"')
        # RECONFIGURE clears the plan cache: run before seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        # The reader login must be created after the default language changes, so it runs under it.
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-datelang.sql"'), 1)
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("DATELANG=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-datelang.py" "$OUT/results.json" "$DATELANG"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-datelang.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('default language', 'two digit year cutoff')", block)
        self.assertIn("FROM sys.syslanguages", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 42", block)
        self.assertEqual(sh.count("Proof 42"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
