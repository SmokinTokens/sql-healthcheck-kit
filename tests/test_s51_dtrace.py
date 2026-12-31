"""S51: default trace turned off, or configured differently and waiting for RECONFIGURE.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the notes
(off, pending RECONFIGURE both ways) and the fail-closed unknown row, not SQL Server
execution. Lab proof 25 checks the option off on a real container.
"""
import json
import os
import re
import sqlite3
import sys
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kit_docs import kit_docs
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S51 = next(c for c in SERVER_CHECKS if c["id"] == "S51")
OPT = "default trace enabled"
NOTE_OFF = "off: the default trace is not recording; the built-in default is 1 (on)"
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_ON_PENDING_OFF = "on now; configured off, the default trace stops at the next RECONFIGURE"
NOTE_NO_OPT = "unknown: no default trace enabled value in sys.configurations"


def run(in_use=1, cfg=None, option=True, name=OPT):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 5, 5)")
        con.execute("INSERT INTO sys.configurations VALUES ('show advanced options', 0, 0)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)",
                        (name, in_use if cfg is None else cfg, in_use))
        return [[str(v) for v in r] for r in con.execute(S51["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S51CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S51["sql"])
        self.assertEqual(S51["severity"], "low")
        self.assertEqual(S51["area"], "Configuration")
        self.assertIn(S51["area"], AREA_RANK)
        self.assertEqual(S51["cols"], ["dt_in_use", "dt_configured", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S51"), 1)
        self.assertNotIn("S51", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S51"], [])
        self.assertNotIn("S51", CAPPED)
        self.assertEqual(S51["unjudged"]["col"], "dt_in_use")
        self.assertEqual(S51["unjudged"]["value"], "unknown")
        self.assertTrue(S51["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S51["sql"])), {"configurations"})
        self.assertNotRegex(S51["sql"], r"SELECT\s+\*")
        self.assertNotIn("traces", S51["sql"])

    def test_default_on_is_clean(self):
        self.assertEqual(run(1), [])

    def test_off_is_one_row(self):
        self.assertEqual(run(0), [["0", "0", NOTE_OFF]])

    def test_pending_reconfigure_both_ways(self):
        self.assertEqual(run(0, cfg=1), [["0", "1", NOTE_OFF_PENDING_ON]])
        self.assertEqual(run(1, cfg=0), [["1", "0", NOTE_ON_PENDING_OFF]])

    def test_other_options_never_listed(self):
        # A different option at 0 is not this check's business.
        self.assertEqual(run(0, name="default trace enabledx"), [["unknown", "unknown", NOTE_NO_OPT]])

    def test_missing_option_is_unknown(self):
        self.assertEqual(run(option=False), [["unknown", "unknown", NOTE_NO_OPT]])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(option=False)), S51, "master")
        self.assertEqual(res, {"error": S51["unjudged"]["error"]})
        rows = run(0)
        self.assertEqual(run_check(Conn(rows), S51, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            for r in run(in_use, cfg):
                self.assertIn(r[0], ("0", "1"))
                self.assertIn(r[1], ("0", "1"))

    def test_impact_line(self):
        text = IMPACT["S51"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("off or has a change waiting for RECONFIGURE", "may be absent now or later"):
            self.assertIn(phrase, text)
        for bad in ("is missing", "is not recording"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S51["fix"])
        order = ["Ask the instance owner why the default trace is off before changing it",
                 "deprecated", "Extended Events instead",
                 "leaving it off can be a valid decision",
                 "record the current values of 'default trace enabled' and 'show advanced options'",
                 "in an agreed change window",
                 "sp_configure 'default trace enabled', 1; RECONFIGURE",
                 "set 'show advanced options' back to its recorded value",
                 "without a restart", "check that folder has free space",
                 "waits for RECONFIGURE",
                 "it does not read sys.traces, so it does not prove the trace is running"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "sp_trace_setstatus", "KILL", "restart the service"):
            self.assertNotIn(bad, fix)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S51 |", readme)
        self.assertIn("Lab proof 25 (`lab/seed-dtrace.sql`, `lab/assert-dtrace.py`)", readme)
        self.assertIn("default-trace-enabled-server-configuration-option", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 55)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)
        self.assertIn("The sample report shows the lab result: with the default trace turned off, S51 lists one row", readme)

    def test_sample_has_real_s51_result(self):
        # Lab run 2026-12-05: default trace turned off on the throwaway container, one S51 row.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s51 = json.load(f)["results"]["server"]["S51"]
        self.assertNotIn("error", s51)
        self.assertEqual([r[:2] for r in s51["rows"]], [["0", "0"]])

    def test_compare_singleton(self):
        def res(s51):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S51"] = s51
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return [x["status"] for x in compare(before, after)["items"] if x["check"] == "S51"]
        off = ["0", "0", NOTE_OFF]
        pending = ["0", "1", NOTE_OFF_PENDING_ON]
        self.assertEqual(st(res({"rows": [off]}), res({"rows": [pending]})), ["changed"])
        self.assertEqual(st(res({"rows": [off]}), res({"rows": []})), ["fixed"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [off]})), ["new"])
        self.assertEqual(st(res({"rows": [off]}), res({"error": S51["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
