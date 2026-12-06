"""S56: risky legacy engine settings (priority boost, lightweight pooling, max worker threads, affinity).

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the per-row
concern, pending and note columns and the fail-closed unknown row, not SQL Server execution.
Lab proof 30 checks the reader's rows against sa's own read on a real container.
"""
import json
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S56 = next(c for c in SERVER_CHECKS if c["id"] == "S56")
CORE = ["priority boost", "lightweight pooling", "max worker threads", "affinity mask", "affinity I/O mask"]
OPTIONAL = ["affinity64 mask", "affinity64 I/O mask"]
# is_dynamic as SQL Server reports it; the check reads the column, so the test values only
# need to cover both branches.
DYN = {"priority boost": 0, "lightweight pooling": 0, "max worker threads": 1, "affinity mask": 1,
       "affinity I/O mask": 0, "affinity64 mask": 1, "affinity64 I/O mask": 0}
NOTE_DEFAULT = "default 0 in use; the configured value is not in use yet"
NOTE_PRIORITY = "on: Microsoft says it can interfere with smooth server functioning and is deprecated"
NOTE_FIBER = ("on (fiber mode): Microsoft recommends avoiding it in any version "
              "(stability and compatibility issues)")
NOTE_WORKERS = "fixed worker thread limit; the default 0 lets SQL Server size it at startup"
NOTE_CPU = "CPU affinity set; Microsoft says the default affinity is best in most cases"
NOTE_IO = "I/O affinity set; Microsoft says the default affinity is best in most cases"
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "0", "unknown", "unknown",
           "unknown: priority boost, lightweight pooling, max worker threads, affinity mask or "
           "affinity I/O mask has no sys.configurations row"]


def run(values=None, missing=(), extra=()):
    """values: {name: (in_use, cfg)}; every other option is 0/0. missing: names left out."""
    values = values or {}
    con = sqlite3.connect(":memory:")
    con.execute("ATTACH DATABASE ':memory:' AS sys")
    con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                "is_dynamic INTEGER)")
    con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', 8, 8, 1)")
    con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 50, 50, 1)")
    for name in CORE + OPTIONAL:
        if name in missing:
            continue
        in_use, cfg = values.get(name, (0, 0))
        con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (name, cfg, in_use, DYN[name]))
    for row in extra:
        con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
    return [[str(v) for v in r] for r in con.execute(S56["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S56CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S56["sql"])
        self.assertEqual(S56["severity"], "medium")
        self.assertEqual(S56["area"], "Configuration")
        self.assertIn(S56["area"], AREA_RANK)
        self.assertEqual(S56["cols"], ["option", "value_in_use", "configured", "default_value", "concern",
                                       "pending", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S56"), 1)
        self.assertNotIn("S56", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S56"], ["option"])
        self.assertNotIn("S56", CAPPED)
        self.assertEqual(S56["unjudged"]["col"], "value_in_use")
        self.assertEqual(S56["unjudged"]["value"], "unknown")
        self.assertTrue(S56["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S56["sql"])), {"configurations"})
        self.assertNotRegex(S56["sql"], r"SELECT\s+\*")
        self.assertNotIn("dm_os", S56["sql"])

    def test_all_defaults_is_clean(self):
        self.assertEqual(run(), [])

    def test_optional_affinity64_rows_may_be_absent(self):
        self.assertEqual(run(missing=OPTIONAL), [])

    def test_priority_boost_and_fiber_mode_are_medium(self):
        rows = run({"priority boost": (1, 1), "lightweight pooling": (1, 1)})
        self.assertEqual(rows, [
            ["lightweight pooling", "1", "1", "0", "medium", "none", NOTE_FIBER],
            ["priority boost", "1", "1", "0", "medium", "none", NOTE_PRIORITY]])

    def test_workers_and_affinity_are_low(self):
        rows = run({"max worker threads": (512, 512), "affinity mask": (3, 3), "affinity I/O mask": (12, 12),
                    "affinity64 mask": (1, 1), "affinity64 I/O mask": (2, 2)})
        self.assertEqual(rows, [
            ["affinity I/O mask", "12", "12", "0", "low", "none", NOTE_IO],
            ["affinity mask", "3", "3", "0", "low", "none", NOTE_CPU],
            ["affinity64 I/O mask", "2", "2", "0", "low", "none", NOTE_IO],
            ["affinity64 mask", "1", "1", "0", "low", "none", NOTE_CPU],
            ["max worker threads", "512", "512", "0", "low", "none", NOTE_WORKERS]])

    def test_negative_affinity_mask_is_listed(self):
        # affinity mask is a signed int: CPU 31 makes it negative, still non-default.
        self.assertEqual(run({"affinity mask": (-2147483648, -2147483648)})[0][:3],
                         ["affinity mask", "-2147483648", "-2147483648"])

    def test_pending_reconfigure_and_restart(self):
        # dynamic: waits for RECONFIGURE; static: waits for a service restart.
        self.assertEqual(run({"max worker threads": (0, 512)}),
                         [["max worker threads", "0", "512", "0", "low", "configured value waits for RECONFIGURE",
                           NOTE_DEFAULT]])
        self.assertEqual(run({"priority boost": (0, 1)}),
                         [["priority boost", "0", "1", "0", "medium",
                           "configured value waits for a service restart (static option)", NOTE_DEFAULT]])
        # On now, configured back to 0: the row stays and says what is still in use.
        self.assertEqual(run({"lightweight pooling": (1, 0)}),
                         [["lightweight pooling", "1", "0", "0", "medium",
                           "configured value waits for a service restart (static option)", NOTE_FIBER]])

    def test_other_options_never_listed(self):
        rows = run(extra=[("max worker threadsx", 9, 9, 1), ("priority", 1, 1, 0)])
        self.assertEqual(rows, [])

    def test_missing_core_option_is_unknown(self):
        for name in CORE:
            self.assertEqual(run(missing=[name]), [UNKNOWN], name)
        # Rows already found are still listed with the sentinel; the runner turns the whole
        # result into a check error.
        rows = run({"priority boost": (1, 1)}, missing=["affinity mask"])
        self.assertEqual(rows[0], UNKNOWN)
        self.assertEqual(len(rows), 2)

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(missing=["max worker threads"])), S56, "master")
        self.assertEqual(res, {"error": S56["unjudged"]["error"]})
        rows = run({"max worker threads": (512, 512)})
        self.assertEqual(run_check(Conn(rows), S56, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        rows = run({n: (1, 2) for n in CORE + OPTIONAL})
        self.assertEqual(len(rows), 7)
        for r in rows:
            self.assertNotEqual(r[1], "unknown")
            self.assertRegex(r[1], r"^-?\d+$")

    def test_impact_line(self):
        text = IMPACT["S56"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("away from the default 0 or have a change waiting", "can risk stability"):
            self.assertIn(phrase, text)
        for bad in ("will crash", "is unstable", "must"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S56["fix"])
        order = ["Ask the server owner why each listed option was set before changing anything",
                 "Microsoft Support advice",
                 "The concern column ranks each row",
                 "priority boost can interfere with smooth server functioning",
                 "avoiding lightweight pooling (fiber mode) in any version",
                 "hierarchyid, replication and Policy-Based Management",
                 "the default 0 is best for most systems",
                 "THREADPOOL waits",
                 "default affinity is best in most cases",
                 "ALTER SERVER CONFIGURATION SET PROCESS AFFINITY",
                 "never be set in both affinity mask and affinity I/O mask",
                 "record the current value and value in use first",
                 "in an agreed window",
                 "RECONFIGURE",
                 "Change one option at a time",
                 "service restart",
                 "it does not read the schedulers"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "restart the service now", "always", "immediately"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        src = open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8").read()
        block = src[src.index('"id": "S56"') - 2500:src.index('"id": "S56"')]
        for page in ("configure-the-priority-boost-server-configuration-option",
                     "lightweight-pooling-server-configuration-option",
                     "configure-the-max-worker-threads-server-configuration-option",
                     "affinity-mask-server-configuration-option",
                     "affinity-input-output-mask-server-configuration-option"):
            self.assertIn("learn.microsoft.com/sql/database-engine/configure-windows/" + page, block)

    def test_readme_row_and_prose(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        self.assertIn("| S56 |", readme)
        self.assertIn("Lab proof 30 (`lab/seed-workers.sql`, `lab/assert-legacyopts.py`)", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("never sets `priority boost` or `lightweight pooling`", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 60)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S56 uses only sys.configurations, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S56", f.read())

    def test_sample_has_real_s56_result(self):
        # Lab run 2026-12-06: only max worker threads (512) listed; the other options stay at 0 as controls.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s56 = json.load(f)["results"]["server"]["S56"]
        self.assertNotIn("error", s56)
        self.assertEqual([r[:3] for r in s56["rows"]], [["max worker threads", "512", "512"]])
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = " ".join(f.read().split())
        self.assertIn("The sample report shows the lab result: S56 lists `max worker threads` only", readme)

    def test_compare_keys_on_option(self):
        def res(s56):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S56"] = s56
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S56")
        mwt = ["max worker threads", "512", "512", "0", "low", "none", NOTE_WORKERS]
        mwt_pending = ["max worker threads", "512", "0", "0", "low", "configured value waits for RECONFIGURE",
                       NOTE_WORKERS]
        pb = ["priority boost", "1", "1", "0", "medium", "none", NOTE_PRIORITY]
        self.assertEqual(st(res({"rows": [mwt]}), res({"rows": [mwt_pending]})), ["changed"])
        self.assertEqual(st(res({"rows": [mwt, pb]}), res({"rows": [mwt]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [pb]})), ["new"])
        self.assertEqual(st(res({"rows": [mwt]}), res({"error": S56["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
