"""lab/assert-useropts.py (lab proof 41, S67): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before
seed-plancache, reads the options as sa and runs the assert (grant-reader.sql untouched).
"""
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
ASSERT = os.path.join(ROOT, "lab", "assert-useropts.py")
SEED = os.path.join(ROOT, "lab", "seed-useropts.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s67_useropts import BITS as TEST_BITS  # noqa: E402
from test_s67_useropts import run as run_sql  # noqa: E402

S67 = next(c for c in SERVER_CHECKS if c["id"] == "S67")
_spec = importlib.util.spec_from_file_location("assert_useropts", ASSERT)
assert _spec is not None and _spec.loader is not None
AU = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AU)

BIG = AU.BIG
SA = "O|remote query timeout (s)|0|0|1;O|user options|0|0|1;"
ROWS = [[AU.RQT, "0", "0", "600", "low", AU.PENDING_NONE, "n/a", "n/a", AU.NOTE_RQT_ZERO]]
# A user options row the lab cannot plant (Msg 12830 with contained databases): listing it fails.
UO_ROW = [AU.UO, "512", "512", "0", "medium", AU.PENDING_NONE, "NOCOUNT", "NOCOUNT", AU.NOTE_UO_SET]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S67": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertUseroptsTests(unittest.TestCase):
    def test_notes_bits_and_cols_match_shipped_sql(self):
        for text in (AU.NOTE_UO_SET, AU.NOTE_UO_PENDING, AU.NOTE_RQT_ZERO, AU.NOTE_RQT_PENDING, AU.NOTE_UNKNOWN,
                     AU.PENDING_RESTART, AU.PENDING_RECONFIGURE):
            self.assertIn(text, S67["sql"])
        self.assertEqual(S67["cols"], AU.COLS)
        self.assertEqual(AU.WIDTH, len(S67["cols"]))
        self.assertEqual(list(AU.BITS), TEST_BITS)

    def test_prediction_agrees_with_sql_on_sqlite(self):
        uos = ((0, 0), (512, 512), (0, 512), (512, 0), (1, 1), (16384, 16384), (32767, 32767), (360, 520),
               (-1, -1), (32768, 32768), (0, 32768))
        rqts = ((600, 600), (0, 0), (0, 600), (600, 0), (1, 1), (BIG, BIG), (-1, -1),
                (BIG + 1, 600))
        for uo, rqt, dyn in itertools.product(uos, rqts, (0, 1)):
            opts = {AU.UO: (uo[0], uo[1], dyn), AU.RQT: (rqt[0], rqt[1], dyn)}
            self.assertEqual(run_sql(uo=uo, rqt=rqt, dyn=dyn), AU.predict(opts), (uo, rqt, dyn))
        for skip in (AU.UO, AU.RQT):
            opts = {n: v for n, v in {AU.UO: (512, 512, 1), AU.RQT: (0, 0, 1)}.items() if n != skip}
            self.assertEqual(run_sql(uo=(512, 512), rqt=(0, 0), skip=(skip,)), AU.predict(opts), skip)

    def test_decode_every_value_agrees_with_sql(self):
        # Every documented user options value, decoded by the assert and by the shipped SQL.
        for v in range(0, 32768, 97):
            got = run_sql(uo=(v, v))
            if v == 0:
                self.assertEqual(got, [])
                continue
            self.assertEqual(got[0][6], AU.decode(v), v)

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(AU.predict(AU.SEEDED), ROWS)
        self.assertEqual(AU.parse_sa(SA), AU.SEEDED)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S67 and listed exactly the 1 row(s)"), out)
        self.assertIn("no user options row", out)
        self.assertIn("contained databases", out)
        self.assertIn("offline only", out)

    def test_user_options_row_fails(self):
        # The control: user options stays 0, so a listed user options row is a mismatch.
        for rows in (ROWS + [UO_ROW], [UO_ROW]):
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1)
            self.assertIn("listed options", out)

    def test_sa_read_not_the_fixture_fails(self):
        uo = "O|user options|0|0|1;"
        for text in (SA.replace(uo, "O|user options|512|512|1;"),
                     SA.replace("|0|0|1;O|user", "|600|600|1;O|user"),
                     SA.replace(uo, "O|user options|0|512|1;"),
                     SA.replace(uo, "O|user options|0|0|0;"),
                     SA.replace("|0|0|1;O|user", "|0|0|0;O|user"),
                     SA.replace("|0|0|1;O|user", "|0|600|1;O|user")):
            self.assertNotEqual(text, SA)
            opts = AU.parse_sa(text)
            self.assertIsNotNone(opts, text)
            rc, out = run_on({"rows": AU.predict(opts)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AU.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AU.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only user options": {"rows": [UO_ROW]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "medium timeout": {"rows": [ROWS[0][:4] + ["medium"] + ROWS[0][5:]]},
            "pending": {"rows": [ROWS[0][:5] + [AU.PENDING_RECONFIGURE] + ROWS[0][6:]]},
            "extra unknown": {"rows": ROWS + [list(AU.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S67["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:8]]},
            "non-string": {"rows": [[0] + ROWS[0][1:]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        one = "O|user options|0|0|1;"
        for text in ("", "x", SA[:-1], one + one, "O|user options|512|512;",
                     "O|user options|512|512|2;", "O|cursor threshold|0|0|1;", "X|user options|512|512|1;",
                     "O|user options|\u00b9512|512|1;", "O|user options|512|\u0661|1;",
                     "O|user options|" + "9" * 5000 + "|1|1;", "O|user options|2147483648|1|1;",
                     " " + SA, SA + " ", "O|user options|NULL|NULL|NULL;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:40], out))
        rc, out = run_on({"rows": ROWS}, one)
        self.assertEqual(rc, 1)
        self.assertIn("seeded fixture", out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S67": NaN}}}',
                    '{"results": {"server": {"S67": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S67": {"rows": ROWS}}, "db": {}}})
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
            '{"results": {"server": {"S67": {"error": "boom"}, "S67": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S67": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S67": {"error": "x"}}, "server": {"S67": {"rows": ' + rows + '}}, "db": {}}}',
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
        # SQL Server refuses user options other than 0 while contained databases exist (Msg 12830),
        # and seed-contained plants one, so the seed must not set user options at all.
        self.assertNotIn("sp_configure 'user options'", self.sql)
        self.assertIn("EXEC sp_configure 'remote query timeout', 0;", self.sql)
        self.assertIn("Msg 12830", self.sql)
        # The seed changes no other option: exactly one sp_configure call and one RECONFIGURE.
        self.assertEqual(self.sql.count("EXEC sp_configure"), 1)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        set_at = self.sql.index("EXEC sp_configure 'remote query timeout'")
        for code in ("50227", "50228", "50229", "50230"):
            self.assertLess(self.sql.index(f"THROW {code}"), set_at, code)
        for code in ("50231", "50232"):
            self.assertGreater(self.sql.index(f"THROW {code}"), set_at, code)
        self.assertEqual(AU.SEEDED, {AU.UO: (0, 0, 1), AU.RQT: (0, 0, 1)})

    def test_user_options_control_gate(self):
        # After the seed, 50231 requires user options still 0 in use and configured (the control).
        uo = self._probe("50231")
        for in_use, cfg, ok in ((0, 0, True), (512, 512, False), (0, 512, False), (512, 0, False)):
            self.assertEqual(self._hit(uo, [("user options", cfg, in_use, 1)]), ok, (in_use, cfg))
        self.assertFalse(self._hit(uo, [("user options", 0, 0, 0)]))

    def test_contained_seed_kept_before_useropts(self):
        # Do not reorder or drop seed-contained: it is why user options cannot be planted.
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.assertLess(sh.index('as_sa "$HERE/seed-contained.sql"'), sh.index('as_sa "$HERE/seed-useropts.sql"'))

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 6)
        for d in ("lab", "sql"):
            for fn in os.listdir(os.path.join(ROOT, d)):
                if fn.endswith(".sql") and fn != "seed-useropts.sql":
                    with open(os.path.join(ROOT, d, fn), encoding="utf-8") as f:
                        other = set(re.findall(r"THROW (\d+)", f.read()))
                    self.assertFalse(mine & other, fn)

    def _probe(self, code):
        # The IF NOT EXISTS (...) gate right before THROW <code>.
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

    def test_fresh_container_gates(self):
        uo = self._probe("50227")
        for in_use, cfg, ok in ((0, 0, True), (512, 512, False), (0, 512, False), (512, 0, False)):
            self.assertEqual(self._hit(uo, [("user options", cfg, in_use, 1)]), ok, (in_use, cfg))
        rqt = self._probe("50228")
        for in_use, cfg, ok in ((600, 600, True), (0, 0, False), (600, 0, False), (0, 600, False)):
            self.assertEqual(self._hit(rqt, [("remote query timeout (s)", cfg, in_use, 1)]), ok, (in_use, cfg))
        ra = self._probe("50229")
        for in_use, ok in ((1, True), (0, False)):
            self.assertEqual(self._hit(ra, [("remote access", 1, in_use, 0)]), ok, in_use)

    def test_no_pending_dynamic_change_gate(self):
        probe = self._probe("50230")
        base = [("user options", 0, 0, 1), ("remote query timeout (s)", 600, 600, 1)]
        self.assertTrue(self._hit(probe, base))
        # A dynamic option waiting for RECONFIGURE refuses (this seed's RECONFIGURE would apply it).
        self.assertFalse(self._hit(probe, base + [("cursor threshold", 1000, -1, 1)]))
        self.assertFalse(self._hit(probe, base + [("show advanced options", 0, 1, 1)]))
        # A static option configured but waiting for a restart is not applied by RECONFIGURE.
        self.assertTrue(self._hit(probe, base + [("user connections", 500, 0, 0)]))
        # min server memory configured 0 may show 8 or 16 in use with nothing waiting (Learn).
        for iu in (8, 16):
            self.assertTrue(self._hit(probe, base + [("min server memory (MB)", 0, iu, 1)]), iu)
        self.assertFalse(self._hit(probe, base + [("min server memory (MB)", 512, 16, 1)]))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        # seed-useropts runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        seed = sh.index('as_sa "$HERE/seed-useropts.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-useropts.sql"'), 1)
        # After seed-minmem: that seed's pending-change gate must not see this seed's options.
        self.assertLess(sh.index('as_sa "$HERE/seed-minmem.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("USEROPTS=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-useropts.py" "$OUT/results.json" "$USEROPTS"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-useropts.py")]
        self.assertIn("SET NOCOUNT ON;", block)
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('user options', 'remote query timeout (s)')", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 41", block)
        self.assertEqual(sh.count("Proof 41"), 1)

    def test_every_sa_read_after_the_seed_sets_nocount(self):
        # With NOCOUNT on by default the reads would still work, but every read must already set it
        # itself, so no read depends on the planted user options.
        sh = self.sh[self.sh.index('as_sa "$HERE/seed-useropts.sql"'):]
        lines = sh.splitlines()
        for i, ln in enumerate(lines):
            if "$SQLCMD" in ln and "-h -1" in ln:
                ctx = " ".join(lines[max(0, i - 3):i + 1])
                self.assertTrue("SET NOCOUNT ON" in ctx or "S54ZERO" in ctx, ln)

    def test_no_lab_file_parses_a_rowcount_line(self):
        for d in ("lab", os.path.join("lab", "load")):
            for fn in os.listdir(os.path.join(ROOT, d)):
                p = os.path.join(ROOT, d, fn)
                if os.path.isfile(p) and fn != "seed-useropts.sql":
                    with open(p, encoding="utf-8", errors="replace") as f:
                        text = f.read()
                    self.assertNotIn("rows affected", text, fn)
                    self.assertNotIn("@@ROWCOUNT", text, fn)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
