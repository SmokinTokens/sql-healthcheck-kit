"""S54: single-use plans fill the plan cache while 'optimize for ad hoc workloads' is off.

Offline proof only. The shipped SQL text is run on SQLite against fake sys.configurations and
sys.dm_exec_cached_plans tables (attached as schema "sys"), with one mechanical adaptation:
CAST(CAST(<expr> AS decimal(p, 1)) AS varchar(n)) becomes DEC1(<expr>), a Python function that
rounds half away from zero to one decimal place as SQL Server's decimal cast does. This proves
the row filter (both thresholds, exact bytes, option in use 0), the notes, the plan-kind filter
(Adhoc only; Prepared plans never count)
and the fail-closed unknown row, not SQL Server execution. Lab proof 28 compares the reader's
numbers with sa's own read on a real container.
"""
import json
import os
import re
import sqlite3
import sys
import unittest
from contextlib import closing
from decimal import ROUND_HALF_UP, Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kit_docs import kit_docs
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S54 = next(c for c in SERVER_CHECKS if c["id"] == "S54")
OPT = "optimize for ad hoc workloads"
MB = 1048576
THRESHOLD_LINE = " CROSS JOIN (SELECT CAST(536870912 AS bigint) AS min_bytes, CAST(25 AS bigint) AS min_pct) t"
NOTE_ADHOC = "single-use ad hoc batches fill the cache, the case the option is meant for"
NOTE_CFG = "single-use ad hoc plans fill the cache; the option is configured 1 and waits for RECONFIGURE"
NOTE_NO_OPT = "unknown: no optimize for ad hoc workloads value in sys.configurations"


def dec1(v):
    if v is None:
        return None
    return str(Decimal(repr(float(v))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def adapt(sql):
    out, n = re.subn(r"CAST\(CAST\((.+?) AS decimal\(\d+, 1\)\) AS varchar\(\d+\)\)", r"DEC1(\1)", sql)
    assert n == 3, n
    assert "decimal" not in out
    return out


def plan(size, use=1, objtype="Adhoc", cache="Compiled Plan"):
    return (size, use, objtype, cache)


def run(plans, in_use=0, cfg=None, option=True, sql=None):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("CREATE TABLE sys.dm_exec_cached_plans (size_in_bytes INTEGER, usecounts INTEGER, "
                    "objtype TEXT, cacheobjtype TEXT)")
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 5, 5)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)",
                        (OPT, in_use if cfg is None else cfg, in_use))
        con.executemany("INSERT INTO sys.dm_exec_cached_plans VALUES (?, ?, ?, ?)", plans)
        con.create_function("DEC1", 1, dec1)
        return [[str(v) for v in r] for r in con.execute(adapt(sql or S54["sql"])).fetchall()]


def big(adhoc_mb=600, prepared_mb=0, other_mb=100):
    """Single-use ad hoc and prepared plans plus reused proc plans, sizes in MB."""
    out = [plan(adhoc_mb * MB)] if adhoc_mb else []
    if prepared_mb:
        out.append(plan(prepared_mb * MB, objtype="Prepared"))
    if other_mb:
        out.append(plan(other_mb * MB, use=50, objtype="Proc"))
    return out


class FakeConn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S54CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S54["sql"])
        self.assertEqual(S54["severity"], "low")
        self.assertEqual(S54["area"], "Performance")
        self.assertIn(S54["area"], AREA_RANK)
        self.assertEqual(S54["cols"], ["optimize_in_use", "optimize_configured", "single_use_mb",
                                       "plan_cache_mb", "single_use_pct", "single_use_plans", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S54"), 1)
        self.assertNotIn("S54", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S54"], [])
        self.assertNotIn("S54", CAPPED)
        self.assertEqual(S54["unjudged"]["col"], "optimize_in_use")
        self.assertEqual(S54["unjudged"]["value"], "unknown")
        # One threshold line, so the lab can run the same text with both thresholds at 0.
        self.assertEqual(S54["sql"].count(THRESHOLD_LINE), 1)

    def test_reads_no_text_or_plans(self):
        sql = S54["sql"].lower()
        for bad in ("dm_exec_sql_text", "dm_exec_query_plan", "dm_exec_text_query_plan", "query_stats"):
            self.assertNotIn(bad, sql)
        self.assertEqual(S54["sql"].count("usecounts = 1 AND objtype = 'Adhoc' AND cacheobjtype = 'Compiled Plan'"), 2)
        # usecounts = 1 on a prepared plan does not prove single use: Prepared is never counted.
        self.assertNotIn("Prepared", S54["sql"])

    def test_listed_above_both_thresholds(self):
        got = run(big())
        self.assertEqual(got, [["0", "0", "600.0", "700.0", "85.7", "1", NOTE_ADHOC]])

    def test_byte_boundary_512_mb(self):
        # Exactly 512 MB single-use (and well over 25%): listed. One byte less: not.
        self.assertEqual(len(run([plan(512 * MB)])), 1)
        self.assertEqual(run([plan(512 * MB - 1)]), [])
        # Two ad hoc plans that together reach 512 MB count, even though neither does alone.
        self.assertEqual(len(run([plan(256 * MB), plan(256 * MB)])), 1)
        # An ad hoc plan plus a single-use prepared plan does not: Prepared bytes are not counted.
        self.assertEqual(run([plan(256 * MB), plan(256 * MB, objtype="Prepared")]), [])

    def test_percent_boundary_25(self):
        # 600 MB single-use of exactly 2400 MB total = 25%: listed. One more byte of other plans: not.
        self.assertEqual(len(run([plan(600 * MB), plan(1800 * MB, use=3, objtype="Proc")])), 1)
        self.assertEqual(run([plan(600 * MB), plan(1800 * MB + 1, use=3, objtype="Proc")]), [])
        # Large but under a quarter: not listed.
        self.assertEqual(run(big(adhoc_mb=600, other_mb=3000)), [])

    def test_option_on_not_listed(self):
        self.assertEqual(run(big(), in_use=1), [])
        self.assertEqual(run(big(), in_use=1, cfg=0), [])

    def test_configured_1_waits_for_reconfigure(self):
        self.assertEqual(run(big(), in_use=0, cfg=1)[0][1:], ["1", "600.0", "700.0", "85.7", "1", NOTE_CFG])

    def test_only_single_use_compiled_adhoc_plans_count(self):
        ignored = [plan(600 * MB, use=2), plan(600 * MB, objtype="Proc"),
                   plan(600 * MB, cache="Compiled Plan Stub"), plan(600 * MB, objtype="Trigger"),
                   plan(600 * MB, cache="Parse Tree", objtype="View"), plan(600 * MB, objtype="Prepared")]
        for p in ignored:
            self.assertEqual(run([p]), [], p)
        self.assertEqual(len(run([plan(600 * MB)])), 1)

    def test_prepared_usecounts_1_never_counts(self):
        # Regression (Warden, PR #46): usecounts = 1 on a Prepared plan does not prove the
        # statement ran once, so a huge single-use prepared plan alone lists nothing, and next to
        # ad hoc plans it adds nothing to the single-use bytes or plan count (only to the total).
        self.assertEqual(run(big(adhoc_mb=0, prepared_mb=5000, other_mb=0)), [])
        self.assertEqual(run(big(adhoc_mb=500, prepared_mb=600, other_mb=0)), [])
        row = run(big(adhoc_mb=600, prepared_mb=600, other_mb=0))[0]
        self.assertEqual(row, ["0", "0", "600.0", "1200.0", "50.0", "1", NOTE_ADHOC])
        # Prepared bytes still count in the total, so they can push the ad hoc share under 25%.
        self.assertEqual(run(big(adhoc_mb=600, prepared_mb=1801, other_mb=0)), [])
        for note in (NOTE_ADHOC, NOTE_CFG):
            self.assertNotIn("prepared", note.lower())

    def test_counts_and_rounding(self):
        plans = [plan(300 * MB + 52429), plan(300 * MB)] + [plan(1000, use=4, objtype="Proc")] * 3
        row = run(plans)[0]
        self.assertEqual(row[2], "600.1")  # 600.05 MB rounds half up
        self.assertEqual(row[5], "2")

    def test_missing_option_is_unknown(self):
        self.assertEqual(run(big(), option=False), [["unknown"] * 6 + [NOTE_NO_OPT]])

    def test_unknown_rows_become_check_error(self):
        rows = run(big(), option=False)
        self.assertEqual(run_check(FakeConn(rows), S54, "master"), {"error": S54["unjudged"]["error"]})
        self.assertTrue(S54["unjudged"]["error"].startswith("not judged:"))
        rows = run(big())
        self.assertEqual(run_check(FakeConn(rows), S54, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use, cfg in ((0, 0), (0, 1)):
            for r in run(big(), in_use=in_use, cfg=cfg):
                self.assertIn(r[0], ("0", "1"))

    def test_empty_cache_not_listed(self):
        self.assertEqual(run([]), [])
        # With the thresholds at 0 (the lab's comparison read) an empty cache gives one row
        # with no percent (NULL), never a division error.
        zero = S54["sql"].replace(THRESHOLD_LINE, THRESHOLD_LINE.replace("536870912", "0").replace("25 AS", "0 AS"))
        self.assertEqual(run([], sql=zero), [["0", "0", "0.0", "0.0", "None", "0", NOTE_ADHOC]])

    def test_impact_line(self):
        text = IMPACT["S54"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for phrase in ("at least 512 MB", "a quarter of the plan cache", "optimize for ad hoc workloads",
                       "depends on the workload"):
            self.assertIn(phrase, text)

    def test_fix_is_conditional_and_ordered(self):
        fix = re.sub(r"\s+", " ", S54["fix"])
        order = ["Treat this as a question for the workload owner, not a setting to flip at once",
                 "read it again at a busy time and on another day",
                 "many single-use ad hoc batches; it is not a rule for every server",
                 "With the option on, SQL Server keeps a small plan stub",
                 "no longer see the cached execution plan of a single-use query",
                 "record the current value so it can be set back",
                 "RECONFIGURE (an advanced option) in an agreed window",
                 "it affects only new plans",
                 "do not clear the plan cache just to see the effect",
                 "parameterizing queries that send literal values",
                 "Forced parameterization is a separate, tested database change",
                 "Prepared statements are not counted",
                 "does not show the statement ran only once",
                 "it does not read query text or plans"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("DBCC FREEPROCCACHE", "FREESYSTEMCACHE", "CLEAR PROCEDURE_CACHE", "restart the service",
                    "KILL", "8032", "always", "\\\""):
            self.assertNotIn(bad, fix)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S54 |", readme)
        self.assertIn("Lab proof 28 (`lab/seed-plancache.sql`, `lab/assert-plancache.py`)", readme)
        self.assertIn("optimize-for-ad-hoc-workloads-server-configuration-option", readme)
        self.assertIn("sys-dm-exec-cached-plans-transact-sql", readme)
        self.assertIn("| S54 | Single-use ad hoc plans hold at least 512 MB", readme)
        self.assertIn("`objtype` `Adhoc`, `cacheobjtype` `Compiled Plan`", readme)
        self.assertIn("Prepared plans are not counted: `usecounts = 1` on a prepared plan does not show", readme)
        # Permission wording (Warden, PR #46): 2019 and earlier VIEW SERVER STATE; 2022 and later
        # VIEW SERVER PERFORMANCE STATE, implied by VIEW SERVER STATE, cited on Microsoft Learn.
        self.assertIn("SQL Server 2019 and earlier need `VIEW SERVER STATE` for `sys.dm_exec_cached_plans`; "
                      "SQL Server 2022 and later need `VIEW SERVER PERFORMANCE STATE`, which `VIEW SERVER STATE` "
                      "implies", readme)
        self.assertIn("grant-server-permissions-transact-sql", readme)
        self.assertIn("so S54 needs no new grant", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 58)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)
        self.assertIn("The sample report shows the lab result: S54 lists no row", readme)

    def test_sample_has_real_s54_result(self):
        # Lab run 2026-12-05: the lab cache stays below the 512 MB floor, so S54 lists no row.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s54 = json.load(f)["results"]["server"]["S54"]
        self.assertNotIn("error", s54)
        self.assertEqual(s54["rows"], [])

    def test_compare(self):
        def res(s54, day="05", uptime="1000"):
            # S01 holds the uptime: compare needs it to rule out a restart between the runs.
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S01"] = {"rows": [["16", "RTM", "Dev", "4", "16384", uptime]]}
            server["S54"] = s54
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": f"2026-12-{day} 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S54")
        a, b = run(big()), run(big(adhoc_mb=800))
        later = {"day": "15", "uptime": "1240"}
        self.assertEqual(st(res({"rows": a}), res({"rows": b}, **later)), ["changed"])
        self.assertEqual(st(res({"rows": a}), res({"rows": []}, **later)), ["fixed"])
        self.assertEqual(st(res({"rows": []}), res({"rows": a}, **later)), ["new"])
        # A restart empties the plan cache: no longer listed is then no proof of a fix.
        self.assertEqual(st(res({"rows": a}), res({"rows": []}, day="15", uptime="5")), ["unknown"])
        err = {"error": S54["unjudged"]["error"]}
        self.assertNotIn("fixed", st(res({"rows": a}), res(err)))


if __name__ == "__main__":
    unittest.main()
