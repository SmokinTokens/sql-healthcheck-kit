"""lab/assert-legacyopts.py (lab proof 30, S56): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, that every column is compared, and that
lab/run-lab.sh seeds max worker threads, reads the options as sa and runs the assert."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-legacyopts.py")
SEED = os.path.join(ROOT, "lab", "seed-workers.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s56_legacyopts import CORE, DYN, OPTIONAL, run as run_sql  # noqa: E402

S56 = next(c for c in SERVER_CHECKS if c["id"] == "S56")
_spec = importlib.util.spec_from_file_location("assert_legacyopts", ASSERT)
assert _spec is not None and _spec.loader is not None
AL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AL)


def sa_read(values=None, missing=()):
    values = values or {}
    items = []
    for name in sorted(CORE + OPTIONAL, key=str.lower):
        if name in missing:
            continue
        in_use, cfg = values.get(name, (0, 0))
        items.append(f"O|{name}|{in_use}|{cfg}|{DYN[name]};")
    return "".join(items)


LAB = {"max worker threads": (512, 512)}
SA = sa_read(LAB)
ROWS = [["max worker threads", "512", "512", "0", "low", "none", AL.NOTE_WORKERS]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S56": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertLegacyoptsTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AL.NOTE_DEFAULT_IN_USE, AL.NOTE_PRIORITY, AL.NOTE_FIBER, AL.NOTE_WORKERS, AL.NOTE_CPU,
                     AL.NOTE_IO, AL.PENDING_RECONFIGURE, AL.PENDING_RESTART):
            self.assertIn(text, S56["sql"])
        self.assertEqual(S56["cols"], AL.COLS)
        self.assertEqual(AL.WIDTH, len(S56["cols"]))
        self.assertEqual(list(AL.CORE), CORE)
        self.assertEqual(list(AL.OPTIONAL), OPTIONAL)

    def test_prediction_agrees_with_sql_on_sqlite(self):
        cases = [{}, LAB, {"max worker threads": (0, 512)}, {"priority boost": (1, 1)},
                 {"lightweight pooling": (1, 0)}, {"priority boost": (0, 1)},
                 {"affinity mask": (3, 3), "affinity I/O mask": (12, 12)},
                 {"affinity64 mask": (1, 2), "affinity64 I/O mask": (0, 4)},
                 {n: (1, 2) for n in CORE + OPTIONAL}, {"affinity mask": (-2147483648, -2147483648)}]
        for values in cases:
            opts = AL.parse_sa(sa_read(values))
            self.assertIsNotNone(opts, values)
            self.assertEqual(run_sql(values), AL.predict(opts), values)
        for missing in (["affinity mask"], OPTIONAL):
            opts = AL.parse_sa(sa_read(LAB, missing))
            self.assertEqual(run_sql(LAB, missing), AL.predict(opts), missing)

    def test_pass_on_the_lab_fixture(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S56 and listed exactly the 1 row(s)"), out)
        self.assertIn("offline only", out)

    def test_pass_when_512_is_pending_reconfigure(self):
        sa = sa_read({"max worker threads": (0, 512)})
        rows = [["max worker threads", "0", "512", "0", "low", AL.PENDING_RECONFIGURE, AL.NOTE_DEFAULT_IN_USE]]
        rc, out = run_on({"rows": rows}, sa)
        self.assertEqual(rc, 0, out)

    def test_prediction_is_sorted_by_option(self):
        # The lab fixture allows only one row (controls must stay 0), so ordering is proven on
        # predict() alone; main() sorts the reader's rows the same way before comparing.
        values = dict(LAB, **{"affinity mask": (3, 3), "priority boost": (1, 1)})
        want = AL.predict(AL.parse_sa(sa_read(values)))
        self.assertEqual([r[0] for r in want], ["affinity mask", "max worker threads", "priority boost"])

    def test_every_column_is_compared(self):
        for i, col in enumerate(AL.COLS):
            bad = [list(ROWS[0])]
            bad[0][i] = bad[0][i] + "x"
            rc, out = run_on({"rows": bad})
            self.assertEqual(rc, 1, col)
            if i == 0:
                self.assertIn("listed options", out)
            else:
                self.assertIn(f"differs from sa's read in: {col}", out)

    def test_extra_or_missing_rows_fail(self):
        extra = ROWS + [["priority boost", "1", "1", "0", "medium", "none", AL.NOTE_PRIORITY]]
        self.assertEqual(run_on({"rows": extra})[0], 1)
        self.assertEqual(run_on({"rows": []})[0], 1)

    def test_errored_or_unjudged_check_fails(self):
        rc, out = run_on({"error": S56["unjudged"]["error"]})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_seed_not_applied_fails(self):
        rc, out = run_on({"rows": []}, sa_read())
        self.assertEqual(rc, 1)
        self.assertIn("configured 512", out)

    def test_control_drift_fails_even_when_rows_match(self):
        # A control moved off 0 (in use or only configured) breaks the fixture, even if the reader's
        # rows match sa's read.
        for name in [n for n in CORE + OPTIONAL if n != "max worker threads"]:
            for pair in ((1, 1), (0, 1)):
                values = dict(LAB, **{name: pair})
                sa = sa_read(values)
                rows = AL.predict(AL.parse_sa(sa))
                rc, out = run_on({"rows": rows}, sa)
                self.assertEqual(rc, 1, (name, pair))
                self.assertEqual(out.strip().splitlines(),
                                 [f"FAIL: control option(s) not 0 in use and configured in sa's read: {name}"])

    def test_bad_sa_read(self):
        for text in ("", ";", SA[:-1], SA + SA, "O|max worker threads|512|512|1;",
                     SA.replace("|1;", "|2;", 1), SA.replace("512", "\u00b9\u00b2", 1),
                     SA.replace("512", "99999999999", 1), SA.replace("512", "1" * 5000, 1),
                     SA.replace("O|", "X|", 1), SA + "O|priority|0|0|0;",
                     SA.replace("512|512", "5 12|512", 1)):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL:"), (text[:60], out))
            self.assertEqual(len(out.strip().splitlines()), 1, text[:60])

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S56": NaN}}}',
                    '{"results": {"server": {"S56": {"rows": [["a", Infinity, "x"]]}}}}',
                    '{"results": {"server": {"S56": {"rows": [["a", "b"]]}}}}',
                    '{"results": {"server": {"S56": {"rows": [[1, 2, 3, 4, 5, 6, 7]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S56": {"rows": ROWS}}, "db": {}}})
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

    def test_seed_sets_only_max_worker_threads(self):
        self.assertIn("EXEC sp_configure 'max worker threads', 512;", self.sql)
        calls = [line for line in self.sql.splitlines() if line.startswith("EXEC sp_configure")]
        self.assertEqual(calls, ["EXEC sp_configure 'show advanced options', 1;",
                                 "EXEC sp_configure 'max worker threads', 512;"])
        for risky in ("sp_configure 'priority boost'", "sp_configure 'lightweight pooling'",
                      "sp_configure 'affinity", "WITH OVERRIDE"):
            self.assertNotIn(risky, self.sql)

    def test_seed_gates_fail_loudly(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        for code in ("50130", "50131", "50132"):
            self.assertIn(f"THROW {code}", self.sql)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        # seed-workers runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(sh.index('as_sa "$HERE/seed-plancache.sql"'), sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertEqual(sh.count("seed-workers.sql\""), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("LEGACYOPTS=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-bcdefault.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-legacyopts.py" "$OUT/results.json" "$LEGACYOPTS"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-legacyopts.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.configurations WHERE name IN ('priority boost', 'lightweight pooling', "
                      "'max worker threads', 'affinity mask', 'affinity I/O mask', 'affinity64 mask', "
                      "'affinity64 I/O mask') ORDER BY name;", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('echo "FAIL: could not read the S56 engine options as sa"; exit 1', block)
        self.assertIn("Proof 30", block)

    def test_grant_reader_not_touched_by_lab_files(self):
        for p in (ASSERT, SEED):
            with open(p, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
