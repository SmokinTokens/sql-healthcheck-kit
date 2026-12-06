"""lab/assert-surface2.py (lab proof 31, S57): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, that every column is compared, and that
lab/run-lab.sh seeds Database Mail XPs, reads the options as sa and runs the assert."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-surface2.py")
SEED = os.path.join(ROOT, "lab", "seed-dbmailxps.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s57_surface2 import CORE, DEFAULTS, DYN, OPTIONAL, run as run_sql  # noqa: E402

S57 = next(c for c in SERVER_CHECKS if c["id"] == "S57")
_spec = importlib.util.spec_from_file_location("assert_surface2", ASSERT)
assert _spec is not None and _spec.loader is not None
AS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AS)


def sa_read(values=None, missing=()):
    values = values or {}
    items = []
    for name in sorted(CORE + OPTIONAL, key=str.lower):
        if name in missing:
            continue
        in_use, cfg = values.get(name, DEFAULTS[name])
        items.append(f"O|{name}|{in_use}|{cfg}|{DYN[name]};")
    return "".join(items)


LAB = {"Database Mail XPs": (1, 1)}
SA = sa_read(LAB)
ROWS = [["Database Mail XPs", "1", "1", "0", "low", "none", AS.NOTE_MAIL],
        ["remote access", "1", "1", "1", "low", "none", AS.NOTE_REMOTE]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S57": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertSurface2Tests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AS.NOTE_OFF_IN_USE, AS.NOTE_EXT, AS.NOTE_MAIL, AS.NOTE_REMOTE, AS.NOTE_POLYBASE,
                     AS.PENDING_RECONFIGURE, AS.PENDING_RESTART, AS.UNKNOWN_NOTE):
            self.assertIn(text, S57["sql"])
        self.assertEqual(S57["cols"], AS.COLS)
        self.assertEqual(AS.WIDTH, len(S57["cols"]))
        self.assertEqual(list(AS.CORE), CORE)
        self.assertEqual(list(AS.OPTIONAL), OPTIONAL)

    def test_prediction_agrees_with_sql_on_sqlite(self):
        cases = [{}, LAB, {"remote access": (0, 0)}, {"Database Mail XPs": (0, 1)},
                 {"remote access": (1, 0)}, {"remote access": (0, 1)},
                 {"external scripts enabled": (1, 1)}, {"external scripts enabled": (1, 0)},
                 {"polybase enabled": (1, 1)}, {n: (1, 1) for n in CORE + OPTIONAL},
                 {n: (0, 0) for n in CORE + OPTIONAL}]
        for values in cases:
            opts = AS.parse_sa(sa_read(values))
            self.assertIsNotNone(opts, values)
            self.assertEqual(run_sql(values), AS.predict(opts), values)
        for missing in (["remote access"], ["Database Mail XPs"], OPTIONAL):
            opts = AS.parse_sa(sa_read(LAB, missing))
            self.assertEqual(run_sql(LAB, missing), AS.predict(opts), missing)

    def test_pass_on_the_lab_fixture(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S57 and listed exactly the 2 row(s)"), out)
        self.assertIn("offline only", out)

    def test_pass_when_remote_access_is_off_or_optional_rows_absent(self):
        # remote access is listed as the container has it; an image with it off still proves S57.
        sa = sa_read(dict(LAB, **{"remote access": (0, 0)}))
        rc, out = run_on({"rows": ROWS[:1]}, sa)
        self.assertEqual(rc, 0, out)
        # polybase enabled has no row before SQL Server 2019; external scripts before 2016.
        rc, out = run_on({"rows": ROWS}, sa_read(LAB, OPTIONAL))
        self.assertEqual(rc, 0, out)

    def test_every_column_is_compared(self):
        for r in range(len(ROWS)):
            for i, col in enumerate(AS.COLS):
                bad = [list(x) for x in ROWS]
                bad[r][i] = bad[r][i] + "x"
                rc, out = run_on({"rows": bad})
                self.assertEqual(rc, 1, (r, col))
                if i == 0:
                    self.assertIn("listed options", out)
                else:
                    self.assertIn(f"differs from sa's read in: {col}", out)

    def test_extra_or_missing_rows_fail(self):
        extra = ROWS + [["polybase enabled", "1", "1", "0", "low", "none", AS.NOTE_POLYBASE]]
        self.assertEqual(run_on({"rows": extra})[0], 1)
        self.assertEqual(run_on({"rows": ROWS[:1]})[0], 1)
        self.assertEqual(run_on({"rows": []})[0], 1)

    def test_errored_or_unjudged_check_fails(self):
        rc, out = run_on({"error": S57["unjudged"]["error"]})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_seed_not_applied_fails(self):
        for pair in ((0, 0), (0, 1), (1, 0)):
            rc, out = run_on({"rows": ROWS}, sa_read({"Database Mail XPs": pair}))
            self.assertEqual(rc, 1, pair)
            self.assertIn("Database Mail XPs 1 in use and configured", out)

    def test_missing_core_in_sa_read_fails(self):
        for name in CORE:
            rc, out = run_on({"rows": ROWS}, sa_read(LAB, [name]))
            self.assertEqual(rc, 1, name)
            self.assertIn("lacks Database Mail XPs or remote access", out)

    def test_control_drift_fails_even_when_rows_match(self):
        for name in OPTIONAL:
            for pair in ((1, 1), (0, 1), (1, 0)):
                values = dict(LAB, **{name: pair})
                sa = sa_read(values)
                rows = AS.predict(AS.parse_sa(sa))
                rc, out = run_on({"rows": rows}, sa)
                self.assertEqual(rc, 1, (name, pair))
                self.assertEqual(out.strip().splitlines(),
                                 [f"FAIL: control option(s) not 0 in use and configured in sa's read: {name}"])

    def test_bad_sa_read(self):
        for text in ("", ";", SA[:-1], SA + SA, "O|Database Mail XPs|1|1|1;",
                     SA.replace("|1;", "|2;", 1), SA.replace("|1|1|1;", "|\u00b9|1|1;", 1),
                     SA.replace("|1|1|1;", "|99999999999|1|1;", 1), SA.replace("|1|1|1;", "|" + "1" * 5000 + "|1|1;", 1),
                     SA.replace("O|", "X|", 1), SA + "O|Agent XPs|0|0|1;",
                     SA.replace("|1|1|1;", "|1 |1|1;", 1)):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL:"), (text[:60], out))
            self.assertEqual(len(out.strip().splitlines()), 1, text[:60])

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S57": NaN}}}',
                    '{"results": {"server": {"S57": {"rows": [["a", Infinity, "x"]]}}}}',
                    '{"results": {"server": {"S57": {"rows": [["a", "b"]]}}}}',
                    '{"results": {"server": {"S57": {"rows": [[1, 2, 3, 4, 5, 6, 7]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S57": {"rows": ROWS}}, "db": {}}})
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

    def test_seed_sets_only_database_mail_xps(self):
        calls = [line for line in self.sql.splitlines() if line.startswith("EXEC sp_configure")]
        self.assertEqual(calls, ["EXEC sp_configure 'show advanced options', 1;",
                                 "EXEC sp_configure 'Database Mail XPs', 1;"])
        for risky in ("sp_configure 'external scripts enabled'", "sp_configure 'polybase enabled'",
                      "sp_configure 'remote access'", "WITH OVERRIDE", "sysmail_add", "sp_send_dbmail"):
            self.assertNotIn(risky, self.sql)

    def test_seed_gates_fail_loudly(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        for code in ("50140", "50141", "50142"):
            self.assertIn(f"THROW {code}", self.sql)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        # seed-dbmailxps runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        seed = sh.index('as_sa "$HERE/seed-dbmailxps.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-dbmailxps.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("SURFACE2=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-legacyopts.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-surface2.py" "$OUT/results.json" "$SURFACE2"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-surface2.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.configurations WHERE name IN ('external scripts enabled', 'Database Mail XPs', "
                      "'remote access', 'polybase enabled') ORDER BY name;", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('echo "FAIL: could not read the S57 surface-area options as sa"; exit 1', block)
        self.assertIn("Proof 31", block)

    def test_grant_reader_not_touched_by_lab_files(self):
        for p in (ASSERT, SEED):
            with open(p, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
