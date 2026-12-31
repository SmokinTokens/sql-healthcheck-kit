"""lab/assert-numaph.py (lab proof 45, S71): offline tests of its pass/fail gate, that its prediction agrees
with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before seed-plancache, no later
lab step runs RECONFIGURE, reads the options as sa and runs the assert (grant-reader.sql untouched)."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-numaph.py")
SEED = os.path.join(ROOT, "lab", "seed-numaph.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s71_numaph import run as run_sql  # noqa: E402

S71 = next(c for c in SERVER_CHECKS if c["id"] == "S71")
_spec = importlib.util.spec_from_file_location("assert_numaph", ASSERT)
assert _spec is not None and _spec.loader is not None
AN = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AN)

SA = "O|automatic soft-NUMA disabled|0|1|0|0|1;O|PH timeout (s)|120|120|1|1|3600;"
OPTS = AN.parse_sa(SA)
ROWS = AN.predict(OPTS)


def run_on(check, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "results.json")
        with open(path, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S71": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, path, sa], capture_output=True, text=True)
        return r.returncode, r.stdout


class PredictionTests(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual([r[0] for r in ROWS], [AN.SOFTNUMA, AN.PH])
        self.assertEqual(ROWS[0][1:5], ["0", "1", "0", AN.PENDING_RESTART])
        self.assertEqual(ROWS[0][5], AN.NOTE_NUMA_DEFAULT)
        self.assertEqual(ROWS[1][1:5], ["120", "120", "60", AN.PENDING_NONE])
        self.assertEqual(ROWS[1][5], AN.NOTE_PH_HEAD + "120" + AN.NOTE_PH_HIGH_TAIL)

    def test_prediction_matches_shipped_sql(self):
        # Every combination of interesting values: the assert's rule == the shipped SQL on SQLite.
        n_vals = [0, 1, 2]
        p_vals = [60, 1, 59, 61, 120, 3600, 3601, 0]
        for ni, nc, pi, pc, nd, pd in itertools.product(n_vals, n_vals, p_vals, p_vals[:5], (0, 1), (0, 1)):
            opts = {AN.SOFTNUMA: (ni, nc, nd, 0, 1), AN.PH: (pi, pc, pd, 1, 3600)}
            want = AN.predict(opts)
            got = run_sql(numa=(ni, nc), ph=(pi, pc), numa_dyn=nd, ph_dyn=pd)
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), want, (ni, nc, pi, pc, nd, pd))
        # An is_dynamic other than 0 or 1 is not judged by either (the SA_READ parser refuses it too).
        for dyn in (None, 2):
            opts = {AN.SOFTNUMA: (0, 1, dyn, 0, 1), AN.PH: (120, 120, 1, 1, 3600)}
            got = run_sql(numa=(0, 1), ph=(120, 120), numa_dyn=dyn)
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), AN.predict(opts), dyn)
        # A wider maximum reported by the row is honoured by both.
        opts = {AN.SOFTNUMA: (0, 0, 0, 0, 1), AN.PH: (5000, 5000, 1, 1, 86400)}
        got = run_sql(ph=(5000, 5000), ph_range=(1, 86400))
        self.assertEqual(got, AN.predict(opts))
        for name in AN.NAMES:
            opts = {AN.SOFTNUMA: (0, 1, 0, 0, 1), AN.PH: (120, 120, 1, 1, 3600)}
            del opts[name]
            got = run_sql(numa=(0, 1), ph=(120, 120), skip=(name,))
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), AN.predict(opts), name)

    def test_notes_match_sql_text(self):
        flat = S71["sql"].replace("''", "'")
        for note in (AN.NOTE_NUMA_DEFAULT, AN.NOTE_NUMA_OFF, AN.NOTE_PH_DEFAULT, AN.NOTE_PH_HEAD,
                     AN.NOTE_PH_LOW_TAIL, AN.NOTE_PH_HIGH_TAIL, AN.NOTE_UNKNOWN, AN.PENDING_RECONFIGURE,
                     AN.PENDING_RESTART):
            self.assertIn(note, flat, note[:40])
        self.assertEqual(AN.COLS, S71["cols"])
        self.assertEqual(AN.WIDTH, len(S71["cols"]))


class AssertGateTests(unittest.TestCase):
    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S71"))
        self.assertIn(AN.OFFLINE, out)
        self.assertIn("automatic soft-NUMA disabled 1 configured with 0 in use", out)
        rc, out = run_on({"rows": list(reversed(ROWS))})
        self.assertEqual(rc, 0, out)
        # A different maximum on sa's row does not change the fixture.
        rc, out = run_on({"rows": ROWS}, SA.replace("|1|3600;", "|1|86400;"))
        self.assertEqual(rc, 0, out)

    def test_not_the_seeded_fixture(self):
        for text in (SA.replace("disabled|0|1|0|", "disabled|1|1|0|"),
                     SA.replace("disabled|0|1|0|", "disabled|0|0|0|"),
                     SA.replace("disabled|0|1|0|", "disabled|0|1|1|"),
                     SA.replace("|120|120|1|", "|60|60|1|"),
                     SA.replace("|120|120|1|", "|60|120|1|"),
                     SA.replace("|120|120|1|", "|120|120|0|"),
                     SA.replace("O|PH timeout (s)|120|120|1|1|3600;", "")):
            parsed = AN.parse_sa(text)
            self.assertIsNotNone(parsed, text)
            rc, out = run_on({"rows": AN.predict(parsed)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AN.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AN.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only numa": {"rows": [ROWS[0]]},
            "only ph": {"rows": [ROWS[1]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "numa not pending": {"rows": [ROWS[0][:4] + [AN.PENDING_NONE, ROWS[0][5]], ROWS[1]]},
            "numa reconfigure": {"rows": [ROWS[0][:4] + [AN.PENDING_RECONFIGURE, ROWS[0][5]], ROWS[1]]},
            "numa off note": {"rows": [ROWS[0][:5] + [AN.NOTE_NUMA_OFF], ROWS[1]]},
            "extra unknown": {"rows": ROWS + [list(AN.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S71["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:5], ROWS[1]]},
            "non-string": {"rows": [[0] + ROWS[0][1:], ROWS[1]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        one = "O|PH timeout (s)|120|120|1|1|3600;"
        for text in ("", "x", SA[:-1], one + one, "O|PH timeout (s)|120|120|1|1;",
                     "O|PH timeout (s)|120|120|2|1|3600;", "O|remote login timeout (s)|10|10|1|0|2147483647;",
                     "X|PH timeout (s)|120|120|1|1|3600;", "O|PH timeout (s)|\u00b9120|120|1|1|3600;",
                     "O|PH timeout (s)|120|\u0661|1|1|3600;", "O|PH timeout (s)|" + "9" * 5000 + "|1|1|1|3600;",
                     "O|PH timeout (s)|2147483648|1|1|1|3600;", " " + SA, SA + " ",
                     "O|PH timeout (s)|NULL|NULL|NULL|NULL|NULL;", "O|PH timeout (s)|0120|120|1|1|3600;",
                     "O|PH timeout (s)|-0|120|1|1|3600;", "O|PH timeout (s)|+120|120|1|1|3600;",
                     "O|automatic soft-NUMA disabled|-1|1|0|0|1;",
                     "O|automatic soft-NUMA disabled|0|1|0|-0|1;",
                     "O|automatic soft-NUMA disabled|0|1|0|0|01;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:40], out))
        for bad in ("-0", "-1", "+1", "01", "1.0", " 1", "\u0661", "2147483648"):
            self.assertIsNone(AN._int(bad), bad)
        for good, v in (("0", 0), ("1", 1), ("120", 120), ("2147483647", 2147483647)):
            self.assertEqual(AN._int(good), v, good)
        rc, out = run_on({"rows": ROWS}, one)
        self.assertEqual(rc, 1)
        self.assertIn("seeded fixture", out)

    def test_out_of_range_on_sa_row_is_not_the_fixture(self):
        # If the row's own maximum is below the planted value, the prediction holds the unknown row and the
        # fixture gate still refuses (values unchanged, so the gate passes; the rows then do not match).
        text = SA.replace("|1|3600;", "|1|100;")
        parsed = AN.parse_sa(text)
        self.assertIn(AN.UNKNOWN_ROW, AN.predict(parsed))
        rc, out = run_on({"rows": ROWS}, text)
        self.assertEqual(rc, 1, out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S71": NaN}}}',
                    '{"results": {"server": {"S71": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S71": {"rows": ROWS}}, "db": {}}})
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
            '{"results": {"server": {"S71": {"error": "boom"}, "S71": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S71": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S71": {"error": "x"}}, "server": {"S71": {"rows": ' + rows + '}}, "db": {}}}',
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
        self.assertIn("EXEC sp_configure 'PH timeout', 120;", self.sql)
        self.assertIn("EXEC (N'ALTER SERVER CONFIGURATION SET SOFTNUMA OFF;');", self.sql)
        self.assertIn("EXEC sp_configure 'automatic soft-NUMA disabled', 1;", self.sql)
        self.assertEqual(self.sql.count("EXEC sp_configure"), 2)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        # The only RECONFIGURE runs before soft-NUMA is touched, so the static value stays pending.
        reconf = self.sql.index("RECONFIGURE;")
        self.assertLess(reconf, self.sql.index("EXEC (N'ALTER SERVER CONFIGURATION SET SOFTNUMA"))
        self.assertLess(reconf, self.sql.index("EXEC sp_configure 'automatic soft-NUMA disabled'"))
        self.assertLess(self.sql.index("EXEC sp_configure 'PH timeout'"), reconf)
        set_at = self.sql.index("EXEC sp_configure 'PH timeout'")
        for code in ("50260", "50261", "50262", "50263"):
            self.assertLess(self.sql.index(f"THROW {code}"), set_at, code)
        numa_at = self.sql.index("EXEC sp_configure 'automatic soft-NUMA disabled'")
        for code in ("50264", "50265"):
            self.assertGreater(self.sql.index(f"THROW {code}"), numa_at, code)
        self.assertEqual(AN.SEEDED, {AN.SOFTNUMA: (0, 1, 0), AN.PH: (120, 120, 1)})

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 6)
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-numaph.sql":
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
        probe = self._probe("50262")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_no_pending_dynamic_option_gate(self):
        probe = self._probe("50263")
        self.assertTrue(self._hit(probe, [("cost threshold for parallelism", 50, 50, 1)]))
        self.assertTrue(self._hit(probe, [("min server memory (MB)", 0, 16, 1)]))
        # Earlier static seeds (fill factor, user connections) leave pending static values: allowed.
        self.assertTrue(self._hit(probe, [("fill factor (%)", 90, 0, 0)]))
        self.assertFalse(self._hit(probe, [("cost threshold for parallelism", 50, 5, 1)]))

    def test_fresh_container_gates(self):
        p = self._probe("50260")
        for in_use, cfg, ok in ((0, 0, True), (1, 1, False), (0, 1, False), (1, 0, False)):
            self.assertEqual(self._hit(p, [("automatic soft-NUMA disabled", cfg, in_use, 0)]), ok, (in_use, cfg))
        p = self._probe("50261")
        for in_use, cfg, ok in ((60, 60, True), (120, 120, False), (60, 120, False)):
            self.assertEqual(self._hit(p, [("PH timeout (s)", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_after_gates(self):
        p = self._probe("50264")
        self.assertTrue(self._hit(p, [("PH timeout (s)", 120, 120, 1)]))
        self.assertFalse(self._hit(p, [("PH timeout (s)", 120, 120, 0)]))
        self.assertFalse(self._hit(p, [("PH timeout (s)", 120, 60, 1)]))
        p = self._probe("50265")
        self.assertTrue(self._hit(p, [("automatic soft-NUMA disabled", 1, 0, 0)]))
        # Applied (a restart or RECONFIGURE that took effect), not set, or dynamic: refused.
        self.assertFalse(self._hit(p, [("automatic soft-NUMA disabled", 1, 1, 0)]))
        self.assertFalse(self._hit(p, [("automatic soft-NUMA disabled", 0, 0, 0)]))
        self.assertFalse(self._hit(p, [("automatic soft-NUMA disabled", 1, 0, 1)]))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-numaph.sql"')
        # RECONFIGURE clears the plan cache: run before seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-numaph.sql"'), 1)
        # show advanced options is turned on by seed-workers, which must run first.
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)
        # It runs after every other RECONFIGURE seed, so its pending static value is never applied.
        self.assertLess(sh.index('as_sa "$HERE/seed-mediarepl.sql"'), seed)

    def test_no_later_seed_runs_reconfigure(self):
        # A later sa RECONFIGURE could set a pending SOFTNUMA change back or apply it (Learn), so no seed or
        # script sent as sa after seed-numaph may run RECONFIGURE.
        sh = self.sh
        order = re.findall(r'as_sa "\$(HERE|ROOT)/([^"]+)"', sh)
        names = [n for _, n in order]
        after = names[names.index("seed-numaph.sql") + 1:]
        self.assertTrue(after)
        for name in after:
            path = os.path.join(ROOT, "lab", name) if not name.startswith("sql/") else os.path.join(ROOT, name)
            with open(path, encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r"(?im)^[^-\n]*\bRECONFIGURE\b", name)
        # The only RECONFIGURE in run-lab.sh itself is the reader's denied probe.
        hits = [m.start() for m in re.finditer(r"RECONFIGURE", sh[sh.index('as_sa "$HERE/seed-numaph.sql"'):])]
        self.assertEqual(len(hits), 1)
        self.assertIn("\"EXEC sp_configure 'show advanced options', 1; RECONFIGURE\"", sh)

    def test_lab_never_restarts_the_container(self):
        self.assertIsNone(re.search(r"docker[^\n]*\brestart\b|\$DOCKER restart|SHUTDOWN", self.sh))

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("NUMAPH=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-numaph.py" "$OUT/results.json" "$NUMAPH"'
        self.assertLess(read, sh.index(call))
        self.assertLess(sh.index(call), sh.index('PASSED_ASSERTIONS+=("lab/assert-numaph.py")'))
        block = sh[read:sh.index("assert-numaph.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('automatic soft-NUMA disabled', 'PH timeout (s)')", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn("CAST(CAST(minimum AS bigint)", block)
        self.assertIn("CAST(CAST(maximum AS bigint)", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 45", sh[read:sh.index(call)])
        self.assertEqual(sh.count("Proof 45"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
