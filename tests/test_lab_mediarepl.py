"""lab/assert-mediarepl.py (lab proof 44, S70): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before seed-plancache and
after every lab backup, reads the options as sa and runs the assert (grant-reader.sql untouched)."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-mediarepl.py")
SEED = os.path.join(ROOT, "lab", "seed-mediarepl.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s70_mediarepl import run as run_sql  # noqa: E402

S70 = next(c for c in SERVER_CHECKS if c["id"] == "S70")
_spec = importlib.util.spec_from_file_location("assert_mediarepl", ASSERT)
assert _spec is not None and _spec.loader is not None
AM = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AM)

SA = "O|max text repl size (B)|-1|-1|1;O|media retention|7|7|1;"
OPTS = AM.parse_sa(SA)
ROWS = AM.predict(OPTS)


def run_on(check, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "results.json")
        with open(path, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S70": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, path, sa], capture_output=True, text=True)
        return r.returncode, r.stdout


class PredictionTests(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual([r[0] for r in ROWS], [AM.REPL, AM.MEDIA])
        self.assertEqual([r[1] for r in ROWS], ["-1", "7"])
        self.assertEqual(ROWS[0][5], AM.NOTE_REPL_UNLIMITED)
        self.assertEqual(ROWS[1][5], AM.NOTE_MEDIA_HEAD + "7" + AM.NOTE_MEDIA_TAIL)

    def test_prediction_matches_shipped_sql(self):
        # Every combination of interesting values: the assert's rule == the shipped SQL on SQLite.
        r_vals = [65536, -1, 0, 65535, 65537, 2147483647, -2, 2147483648]
        m_vals = [0, 7, 365, 366, -1]
        for ri, rc, mi, mc, dyn in itertools.product(r_vals, r_vals[:3], m_vals, m_vals[:3], (0, 1)):
            opts = {AM.REPL: (ri, rc, dyn), AM.MEDIA: (mi, mc, dyn)}
            want = AM.predict(opts)
            got = run_sql(repl=(ri, rc), media=(mi, mc), dyn=dyn)
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), want, (ri, rc, mi, mc, dyn))
        for name in AM.NAMES:
            opts = dict(AM.SEEDED)
            del opts[name]
            got = run_sql(repl=(-1, -1), media=(7, 7), skip=(name,))
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), AM.predict(opts), name)

    def test_notes_match_sql_text(self):
        flat = S70["sql"].replace("''", "'")
        for note in (AM.NOTE_REPL_DEFAULT, AM.NOTE_REPL_UNLIMITED, AM.NOTE_REPL_LOW, AM.NOTE_REPL_HIGH,
                     AM.NOTE_MEDIA_DEFAULT, AM.NOTE_MEDIA_HEAD, AM.NOTE_MEDIA_TAIL, AM.NOTE_UNKNOWN,
                     AM.PENDING_RECONFIGURE, AM.PENDING_RESTART):
            self.assertIn(note, flat, note[:40])
        self.assertEqual(AM.COLS, S70["cols"])
        self.assertEqual(AM.WIDTH, len(S70["cols"]))


class AssertGateTests(unittest.TestCase):
    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S70"))
        self.assertIn(AM.OFFLINE, out)
        rc, out = run_on({"rows": list(reversed(ROWS))})
        self.assertEqual(rc, 0, out)

    def test_not_the_seeded_fixture(self):
        for text in (SA.replace("|-1|-1|1;", "|65536|65536|1;"),
                     SA.replace("|7|7|1;", "|30|30|1;"),
                     SA.replace("|7|7|1;", "|7|7|0;"),
                     SA.replace("|7|7|1;", "|0|7|1;"),
                     SA.replace("|-1|-1|1;", "|0|0|1;"),
                     SA.replace("O|media retention|7|7|1;", "")):
            parsed = AM.parse_sa(text)
            self.assertIsNotNone(parsed, text)
            rc, out = run_on({"rows": AM.predict(parsed)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AM.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AM.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only repl": {"rows": [ROWS[0]]},
            "only media": {"rows": [ROWS[1]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "pending": {"rows": [ROWS[0], ROWS[1][:4] + [AM.PENDING_RECONFIGURE, ROWS[1][5]]]},
            "extra unknown": {"rows": ROWS + [list(AM.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S70["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:5], ROWS[1]]},
            "non-string": {"rows": [[-1] + ROWS[0][1:], ROWS[1]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        one = "O|media retention|7|7|1;"
        for text in ("", "x", SA[:-1], one + one, "O|media retention|7|7;",
                     "O|media retention|7|7|2;", "O|backup compression default|0|0|1;",
                     "X|media retention|7|7|1;", "O|media retention|\u00b97|7|1;",
                     "O|media retention|7|\u0667|1;", "O|media retention|" + "9" * 5000 + "|1|1;",
                     "O|max text repl size (B)|2147483648|1|1;", " " + SA, SA + " ",
                     "O|media retention|NULL|NULL|NULL;", "O|media retention|07|7|1;",
                     "O|max text repl size (B)|-0|-1|1;", "O|max text repl size (B)|-01|-1|1;",
                     "O|max text repl size (B)|-2|-1|1;", "O|max text repl size (B)|+1|-1|1;",
                     "O|media retention|-0|7|1;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:40], out))
        for bad in ("-0", "-00", "-01", "-2", "+1", "01", "1.0", " 1", "\u0661"):
            self.assertIsNone(AM._int(bad), bad)
        for good, v in (("-1", -1), ("0", 0), ("7", 7), ("2147483647", 2147483647)):
            self.assertEqual(AM._int(good), v, good)
        rc, out = run_on({"rows": ROWS}, one)
        self.assertEqual(rc, 1)
        self.assertIn("seeded fixture", out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S70": NaN}}}',
                    '{"results": {"server": {"S70": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S70": {"rows": ROWS}}, "db": {}}})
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
            '{"results": {"server": {"S70": {"error": "boom"}, "S70": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S70": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S70": {"error": "x"}}, "server": {"S70": {"rows": ' + rows + '}}, "db": {}}}',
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
        self.assertIn("EXEC sp_configure 'max text repl size', -1;", self.sql)
        self.assertIn("EXEC sp_configure 'media retention', 7;", self.sql)
        self.assertEqual(self.sql.count("EXEC sp_configure"), 2)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        self.assertNotIn("BACKUP ", self.sql.replace("BACKUP ... WITH INIT", "").replace("BACKUP\n", ""))
        set_at = self.sql.index("EXEC sp_configure 'max text repl size'")
        for code in ("50254", "50255", "50256", "50257"):
            self.assertLess(self.sql.index(f"THROW {code}"), set_at, code)
        for code in ("50258", "50259"):
            self.assertGreater(self.sql.index(f"THROW {code}"), set_at, code)
        self.assertEqual(AM.SEEDED, {AM.REPL: (-1, -1, 1), AM.MEDIA: (7, 7, 1)})

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 6)
        # 50246-50253 are held by the S69 seed on its own branch; keep clear of them too.
        self.assertFalse(mine & {str(n) for n in range(50246, 50254)})
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-mediarepl.sql":
                with open(os.path.join(ROOT, "lab", fn), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(mine & other, fn)

    def _probe(self, code):
        end = self.sql.index("THROW " + code)
        start = self.sql.rindex("IF NOT EXISTS (", 0, end) + len("IF NOT EXISTS (")
        close = self.sql.rindex(")", start, end)
        return self.sql[start:close]

    def _hit(self, probe, rows):
        with closing(sqlite3.connect(":memory:")) as con:
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                        "is_dynamic INTEGER)")
            for r in rows:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", r)
            return bool(con.execute(probe).fetchall())

    def test_advanced_options_gate_refuses_a_pending_zero(self):
        probe = self._probe("50256")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_no_pending_dynamic_option_gate(self):
        probe = self._probe("50257")
        self.assertTrue(self._hit(probe, [("cost threshold for parallelism", 50, 50, 1)]))
        self.assertTrue(self._hit(probe, [("min server memory (MB)", 0, 16, 1)]))
        self.assertTrue(self._hit(probe, [("max worker threads", 512, 0, 0)]))
        self.assertFalse(self._hit(probe, [("cost threshold for parallelism", 50, 5, 1)]))

    def test_fresh_container_gates(self):
        p = self._probe("50254")
        for in_use, cfg, ok in ((65536, 65536, True), (-1, -1, False), (65536, -1, False), (-1, 65536, False)):
            self.assertEqual(self._hit(p, [("max text repl size (B)", cfg, in_use, 1)]), ok, (in_use, cfg))
        p = self._probe("50255")
        for in_use, cfg, ok in ((0, 0, True), (7, 7, False), (0, 7, False)):
            self.assertEqual(self._hit(p, [("media retention", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_after_gates(self):
        for code, name, val in (("50258", "max text repl size (B)", -1), ("50259", "media retention", 7)):
            p = self._probe(code)
            self.assertTrue(self._hit(p, [(name, val, val, 1)]), code)
            self.assertFalse(self._hit(p, [(name, val, val, 0)]), code)
            self.assertFalse(self._hit(p, [(name, val, val + 1, 1)]), code)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-mediarepl.sql"')
        # RECONFIGURE clears the plan cache: run before seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-mediarepl.sql"'), 1)
        # show advanced options is turned on by seed-workers, which must run first.
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)

    def test_every_lab_backup_runs_before_the_seed(self):
        # media retention 7 would stop a later BACKUP ... WITH INIT onto an existing file (NOSKIP).
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-mediarepl.sql"')
        order = re.findall(r'as_sa "\$(?:HERE|ROOT)/([^"]+)"', sh)
        before = set(order[:order.index("seed-mediarepl.sql")])
        lab = os.path.join(ROOT, "lab")
        writers = []
        for fn in sorted(os.listdir(lab)):
            if fn.endswith(".sql"):
                with open(os.path.join(lab, fn), encoding="utf-8") as f:
                    if re.search(r"^\s*BACKUP\s+(DATABASE|LOG)\b", f.read(), re.I | re.M):
                        writers.append(fn)
        self.assertEqual(sorted(writers), ["seed-certs.sql", "seed-demo.sql", "seed-tlog.sql"])
        for fn in writers:
            self.assertIn(fn, before, fn)
        # No BACKUP statement is sent from run-lab.sh itself after the seed.
        self.assertIsNone(re.search(r"\bBACKUP\s+(DATABASE|LOG)\b", sh[seed:], re.I))
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertIsNone(re.search(r"\bBACKUP\s+(DATABASE|LOG)\b", f.read(), re.I))

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("MEDIAREPL=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-mediarepl.py" "$OUT/results.json" "$MEDIAREPL"'
        self.assertLess(read, sh.index(call))
        self.assertLess(sh.index(call), sh.index('PASSED_ASSERTIONS+=("lab/assert-mediarepl.py")'))
        block = sh[read:sh.index("assert-mediarepl.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('max text repl size (B)', 'media retention')", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn("AS bigint", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 44", block)
        self.assertEqual(sh.count("Proof 44"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
