"""lab/assert-plancache.py (lab proof 28, S54): offline tests of its pass/fail gate, that its
zero-threshold SQL differs from the shipped S54 text only in the threshold line, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh seeds
lab/seed-plancache.sql, reads the numbers as sa and as the reader, and runs the assert."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-plancache.py")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s54_plancache import MB, NOTE_ADHOC, NOTE_CFG, big, plan, run as run_sql  # noqa: E402

S54 = next(c for c in SERVER_CHECKS if c["id"] == "S54")
_spec = importlib.util.spec_from_file_location("assert_plancache", ASSERT)
assert _spec is not None and _spec.loader is not None
AX = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AX)

SA = f"0|0|18.4|42.0|43.8|5051|{NOTE_ADHOC}"
RD = f"0|0|18.5|42.2|43.8|5053|{NOTE_ADHOC}"


def run_on(check, sa_text=SA, rd_text=RD, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S54": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text, rd_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertPlanCacheTests(unittest.TestCase):
    def test_constants_match_shipped_sql(self):
        self.assertEqual(S54["cols"], AX.COLS)
        self.assertEqual(AX.WIDTH, len(S54["cols"]))
        self.assertIn(AX.NOTE_ADHOC, S54["sql"])
        self.assertEqual(S54["sql"].count(AX.THRESHOLD_LINE), 1)
        self.assertEqual(AX.MIN_MB * MB, 536870912)

    def test_zero_sql_changes_only_the_threshold_line(self):
        r = subprocess.run([sys.executable, "-I", ASSERT, "--print-zero-sql"], capture_output=True, text=True,
                           cwd=tempfile.gettempdir())
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout, "SET NOCOUNT ON;\n" + S54["sql"].replace(AX.THRESHOLD_LINE, AX.ZERO_LINE) + "\n")
        self.assertEqual(AX.zero_sql().count(AX.ZERO_LINE), 1)
        self.assertNotIn("536870912", AX.zero_sql())

    def test_prediction_agrees_with_sql_on_sqlite(self):
        cases = [(big(), 0, 0), (big(adhoc_mb=511, other_mb=0), 0, 0), (big(adhoc_mb=600, other_mb=1801), 0, 0),
                 (big(adhoc_mb=600, other_mb=1799), 0, 0), (big(adhoc_mb=20, other_mb=20), 0, 0),
                 (big(), 1, 1), (big(), 0, 1)]
        zero = S54["sql"].replace(AX.THRESHOLD_LINE, AX.ZERO_LINE)
        for plans, in_use, cfg in cases:
            zrows = run_sql(plans, in_use=in_use, cfg=cfg, sql=zero)
            self.assertEqual(len(zrows), 1 if in_use == 0 else 0)
            if not zrows:
                self.assertEqual(run_sql(plans, in_use=in_use, cfg=cfg), [])
                continue
            # The rounded display values decide only away from a threshold; at a boundary the
            # assert refuses (inconclusive) rather than predict from rounded numbers.
            if AX.conclusive(zrows[0]):
                self.assertEqual(AX.predict(zrows[0]), run_sql(plans, in_use=in_use, cfg=cfg),
                                 (len(plans), in_use, cfg))
            else:
                self.assertTrue(abs(float(zrows[0][2]) - 512) <= 5 or abs(float(zrows[0][4]) - 25) <= 1, zrows)
        clear = [p for p, i, c in cases if i == 0 and AX.conclusive(run_sql(p, sql=zero)[0])]
        self.assertGreaterEqual(len(clear), 3)

    def test_pass_no_row(self):
        rc, out = run_on({"rows": []})
        self.assertEqual(rc, 0, out)
        self.assertIn("proof: hc_reader ran S54 and listed 0 row(s)", out)

    def test_pass_listed_when_sa_predicts_a_row(self):
        sa = f"0|0|900.0|1000.0|90.0|40000|{NOTE_ADHOC}"
        rd = f"0|0|900.2|1000.2|90.0|40002|{NOTE_ADHOC}"
        row = sa.split("|")
        rc, out = run_on({"rows": [row]}, sa, rd)
        self.assertEqual(rc, 0, out)
        rc, out = run_on({"rows": []}, sa, rd)
        self.assertEqual(rc, 1)
        self.assertIn("predict 1", out)
        bad = list(row)
        bad[6] = NOTE_CFG
        rc, out = run_on({"rows": [bad]}, sa, rd)
        self.assertEqual(rc, 1)
        self.assertIn("note", out)
        # Each numeric column off by more than its drift bound fails and is named.
        for i, v in ((2, "950.0"), (3, "1100.0"), (4, "80.0"), (5, "39000")):
            bad = list(row)
            bad[i] = v
            rc, out = run_on({"rows": [bad]}, sa, rd)
            self.assertEqual(rc, 1, (i, v))
            self.assertIn(AX.COLS[i], out, (i, v))
        # Malformed cells in a listed row fail (NaN, Infinity, text, superscript, >100%).
        for i, v in ((2, "NaN"), (3, "Infinity"), (3, "x"), (5, "\u00b9"), (4, "100.9"), (4, "-1.0"), (5, "1e3")):
            bad = list(row)
            bad[i] = v
            rc, out = run_on({"rows": [bad]}, sa, rd)
            self.assertEqual(rc, 1, (i, v))
            self.assertIn("well-formed", out, (i, v))

    def test_failures(self):
        row = SA.split("|")
        for check, msg in (({"rows": [row]}, "predict 0"), ({"error": "not judged: x"}, "errored"),
                           ({"rows": [row[:-1]]}, "rows of 7 strings"), ({"rows": "x"}, "rows of 7 strings")):
            rc, out = run_on(check)
            self.assertEqual(rc, 1, check)
            self.assertIn(msg, out, check)

    def test_sa_read_must_show_the_fixture(self):
        for sa in (f"1|1|18.4|42.0|43.8|5051|{NOTE_ADHOC}", f"0|1|18.4|42.0|43.8|5051|{NOTE_CFG}",
                   f"0|0|18.4|42.0|43.8|4999|{NOTE_ADHOC}", f"0|0|18.4|42.0|43.8|5051|not the ad hoc note"):
            rc, out = run_on({"rows": []}, sa)
            self.assertEqual(rc, 1, sa)
            self.assertIn("does not show the fixture", out, sa)

    def test_near_threshold_is_inconclusive(self):
        for sa in (f"0|0|510.0|900.0|56.7|9000|{NOTE_ADHOC}", f"0|0|900.0|3600.0|25.0|9000|{NOTE_ADHOC}"):
            rc, out = run_on({"rows": []}, sa, sa)
            self.assertEqual(rc, 1, sa)
            self.assertIn("inconclusive", out)

    def test_reader_read_must_match_sa(self):
        for rd, col in ((f"0|0|18.5|42.2|43.8|4990|{NOTE_ADHOC}", "fewer than the planted"),
                        (f"0|0|18.5|42.2|43.8|5100|{NOTE_ADHOC}", "single_use_plans"),
                        (f"0|0|30.0|42.2|43.8|5053|{NOTE_ADHOC}", "single_use_mb"),
                        (f"0|0|18.5|60.0|43.8|5053|{NOTE_ADHOC}", "plan_cache_mb"),
                        (f"0|0|18.5|42.2|1.0|5053|{NOTE_ADHOC}", "single_use_pct"),
                        (f"0|1|18.5|42.2|43.8|5053|{NOTE_CFG}", "optimize_configured")):
            rc, out = run_on({"rows": []}, SA, rd)
            self.assertEqual(rc, 1, rd)
            self.assertIn(col, out, rd)

    def test_drift_bounds_are_exact(self):
        # Exactly at each bound passes; one tenth (or one plan) beyond fails. 32.2 - 31.2 is
        # 1.0000000000000036 in binary floats, so this also guards the decimal compare.
        sa = f"0|0|18.4|59.0|31.2|5051|{NOTE_ADHOC}"
        ok = f"0|0|23.4|64.0|32.2|5071|{NOTE_ADHOC}"
        rc, out = run_on({"rows": []}, sa, ok)
        self.assertEqual(rc, 0, out)
        for rd, col in ((f"0|0|23.5|64.0|32.2|5071|{NOTE_ADHOC}", "single_use_mb"),
                        (f"0|0|23.4|64.1|32.2|5071|{NOTE_ADHOC}", "plan_cache_mb"),
                        (f"0|0|23.4|64.0|32.3|5071|{NOTE_ADHOC}", "single_use_pct"),
                        (f"0|0|23.4|64.0|32.2|5072|{NOTE_ADHOC}", "single_use_plans")):
            rc, out = run_on({"rows": []}, sa, rd)
            self.assertEqual(rc, 1, rd)
            self.assertIn(col, out, rd)
        self.assertEqual(AX.numeric_diff("0|0|18.4|59.0|32.2|5051|a".split("|"),
                                         "0|0|18.4|59.0|31.2|5051|a".split("|")), [])

    def test_malformed_reads(self):
        for v in ("", "0|0|18.4", SA + "|x", SA.replace("18.4", "18"), SA.replace("5051", "05051"),
                  SA.replace("5051", "\u00b9"), SA.replace("43.8", "NULL"), SA.replace("43.8", "143.8"), SA.replace("43.8", "100.9"),
                  SA.replace("0|0|", "2|0|", 1), SA.replace(NOTE_ADHOC, "x|y"), "1e999|0|1.0|1.0|1.0|1|a"):
            for args in ((v, RD), (SA, v)):
                rc, out = run_on({"rows": []}, *args)
                self.assertEqual(rc, 1, args)
                self.assertIn("7 '|' cells", out, args)

    def test_invalid_input(self):
        for raw in ("not json", "[]", '{"results": []}', '{"results": {"server": []}}',
                    '{"results": {"server": {}}}', '{"results": {"server": {"S54": []}}}',
                    '{"results": {"server": {"S54": {"rows": [[NaN]]}}}}',
                    '{"results": {"server": {"S54": {"rows": [[1e999]]}}}}'):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw)
            self.assertTrue(out.startswith("FAIL:"), raw)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-plancache.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-plancache.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        read = sh.index('S54ZERO=$(python3 "$HERE/assert-plancache.py" --print-zero-sql)')
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        final = sh.index('python3 "$HERE/assert-plancache.py" "$OUT/results.json" "$PLANCACHE_SA" "$PLANCACHE_RD"')
        block = sh[read:final]
        self.assertIn("-U sa", block)
        self.assertIn("-U hc_reader", block)
        self.assertIn('SQLCMDPASSWORD="$HC_PW"', block)
        self.assertIn("-s '|'", block)
        self.assertIn('echo "FAIL: could not read the plan cache numbers (sa and hc_reader)"; exit 1', block)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "WHILE @i <= 5000", "THROW 50150", "THROW 50151",
                  "N'SELECT COUNT(*) AS lab_s54_' + CAST(@i AS nvarchar(11)) + N' FROM sys.objects;'",
                  "cp.usecounts = 1 AND cp.objtype = 'Adhoc' AND cp.cacheobjtype = 'Compiled Plan'"):
            self.assertIn(s, sql)
        self.assertLess(sql.index("THROW 50150"), sql.index("WHILE @i"))
        self.assertLess(sql.index("WHILE @i"), sql.index("THROW 50151"))
        self.assertIn(f"WHILE @i <= {AX.PLANTED}", sql)
        self.assertIn(f"IF @n < {AX.PLANTED}", sql)
        up = sql.upper()
        for bad in ("SP_CONFIGURE", "RECONFIGURE", "FREEPROCCACHE", "FREESYSTEMCACHE", "CLEAR PROCEDURE_CACHE",
                    "INSERT", "UPDATE ", "DELETE", "HC_READER", "GRANT-READER", "SHUTDOWN"):
            self.assertNotIn(bad, up)


class FixtureMarginTests(unittest.TestCase):
    """The planted fixture must keep sa's read clearly on one side of both S54 thresholds.

    Measured in the lab (S64 branch, the heaviest seed set so far): 2,023 single-use ad hoc
    plans took 114.9 MB of a 463.0 MB cache (24.8%), inside the assert's inconclusive band
    around 25%. Project the planted count from that per-plan size and the rest of the cache.
    """
    SINGLE_MB, PLANS, TOTAL_MB = 114.9, 2023, 463.0

    def project(self, other_growth=1.0):
        single = self.SINGLE_MB / self.PLANS * AX.PLANTED
        other = (self.TOTAL_MB - self.SINGLE_MB) * other_growth
        return single, 100.0 * single / (single + other)

    def test_share_clears_25_percent_by_a_wide_margin(self):
        single, pct = self.project()
        self.assertGreaterEqual(pct, 35.0, (single, pct))
        # Still at least 30% if the rest of the cache grows by half again (more seeds and checks).
        self.assertGreaterEqual(self.project(1.5)[1], 30.0)

    def test_planted_mb_stays_clearly_below_512(self):
        single, _ = self.project()
        self.assertLess(single, AX.MIN_MB - 100, single)

    def test_projection_is_conclusive_and_predicts_no_row(self):
        single, pct = self.project()
        sa = f"0|0|{single:.1f}|{single * 100 / pct:.1f}|{pct:.1f}|{AX.PLANTED + 23}|{NOTE_ADHOC}".split("|")
        self.assertTrue(AX.conclusive(sa), sa)
        self.assertEqual(AX.predict(sa), [])

    def test_old_fixture_was_inconclusive(self):
        sa = f"0|0|{self.SINGLE_MB}|{self.TOTAL_MB}|24.8|{self.PLANS}|{NOTE_ADHOC}".split("|")
        self.assertFalse(AX.conclusive(sa))


if __name__ == "__main__":
    unittest.main()
