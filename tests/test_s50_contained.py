"""S50: contained database authentication on, or databases whose containment is not NONE.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake
sys.configurations, sys.databases and sys.master_files tables (attached as schema "sys").
This proves the row filter, the option notes (on, pending RECONFIGURE both ways), the
per-database notes and the fail-closed unknown rows, not SQL Server execution. Lab proof 24
checks the option on, a PARTIAL database and a NONE control on a real container.
"""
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
from sqlhc.runner import guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S50 = next(c for c in SERVER_CHECKS if c["id"] == "S50")
OPT = "contained database authentication"
NOTE_ON = ("on: contained databases can be created or attached, and their users with passwords "
           "can connect without a server login")
NOTE_ON_PENDING_OFF = "on now; configured off, waits for RECONFIGURE"
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_DB_ON = "contained users with passwords can connect to this database without a server login"
NOTE_DB_OFF = ("contained database authentication is off in use, so contained users cannot connect "
               "now; they can once it is on")
NOTE_NO_OPT = "unknown: no contained database authentication value in sys.configurations"
SYSTEM = [("master", 1, 0), ("tempdb", 2, 0), ("model", 3, 0), ("msdb", 4, 0)]


def run(in_use=1, cfg=None, dbs=(), hidden=(), option=True, desc=True):
    """dbs: (name, database_id, containment) rows added to the four system databases.
    hidden: database_ids with files but no visible sys.databases row."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, containment INTEGER, "
                    "containment_desc TEXT)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 5, 5)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)",
                        (OPT, in_use if cfg is None else cfg, in_use))
        rows = list(SYSTEM) + list(dbs)
        for name, dbid, cont in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?)",
                        (name, dbid, cont, {0: "NONE", 1: "PARTIAL"}.get(cont) if desc else None))
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S50["sql"]).fetchall()]


SERVER_ON = ["(server option)", "(instance)", "1", "1", NOTE_ON]


class S50CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S50["sql"])
        self.assertEqual(S50["severity"], "low")
        self.assertEqual(S50["area"], "Security")
        self.assertIn(S50["area"], AREA_RANK)
        self.assertEqual(S50["cols"], ["name", "containment", "cda_in_use", "cda_configured", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S50"), 1)
        self.assertNotIn("S50", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S50"], ["name", "containment"])
        self.assertNotIn("S50", CAPPED)
        self.assertEqual(S50["unjudged"]["col"], "cda_in_use")
        self.assertEqual(S50["unjudged"]["value"], "unknown")

    def test_default_off_no_contained_db_is_clean(self):
        self.assertEqual(run(0), [])
        self.assertEqual(run(0, dbs=[("Sales", 5, 0)]), [])

    def test_option_on_is_one_server_row(self):
        self.assertEqual(run(1), [SERVER_ON])
        self.assertEqual(run(1, dbs=[("Sales", 5, 0)]), [SERVER_ON])

    def test_pending_reconfigure_both_ways(self):
        self.assertEqual(run(1, cfg=0), [["(server option)", "(instance)", "1", "0", NOTE_ON_PENDING_OFF]])
        self.assertEqual(run(0, cfg=1), [["(server option)", "(instance)", "0", "1", NOTE_OFF_PENDING_ON]])

    def test_partial_database_listed_none_control_not(self):
        got = run(1, dbs=[("Sales", 5, 1), ("Hr", 6, 0)])
        self.assertEqual(got, [SERVER_ON, ["Sales", "PARTIAL", "1", "1", NOTE_DB_ON]])

    def test_partial_database_with_option_off_still_listed(self):
        # A contained database cannot be created or attached with the option off, but it can
        # remain after the option was set to 0 with RECONFIGURE WITH OVERRIDE.
        self.assertEqual(run(0, dbs=[("Sales", 5, 1)]), [["Sales", "PARTIAL", "0", "0", NOTE_DB_OFF]])
        self.assertEqual(run(0, cfg=1, dbs=[("Sales", 5, 1)]),
                         [["(server option)", "(instance)", "0", "1", NOTE_OFF_PENDING_ON],
                          ["Sales", "PARTIAL", "0", "1", NOTE_DB_OFF]])

    def test_unknown_containment_value_listed_with_number(self):
        # Any containment other than 0 (NONE) is listed; a missing desc shows the number.
        self.assertEqual(run(1, dbs=[("Odd", 5, 2)])[1], ["Odd", "containment 2", "1", "1", NOTE_DB_ON])
        self.assertEqual(run(1, dbs=[("Sales", 5, 1)], desc=False)[1],
                         ["Sales", "containment 1", "1", "1", NOTE_DB_ON])

    def test_system_databases_never_contained_rows(self):
        self.assertEqual(run(1), [SERVER_ON])

    def test_missing_option_is_unknown(self):
        got = run(option=False)
        self.assertEqual(got, [["(server option)", "(instance)", "unknown", "unknown", NOTE_NO_OPT]])
        got = run(option=False, dbs=[("Sales", 5, 1)])
        self.assertIn(["Sales", "PARTIAL", "unknown", "unknown", NOTE_NO_OPT], got)
        self.assertEqual(len(got), 2)

    def test_hidden_databases_fail_closed(self):
        got = run(0, hidden=(7, 8))
        self.assertEqual(got, [["(not visible to this login)", "unknown", "unknown", "unknown",
                                "2 database(s) have files in sys.master_files but no sys.databases "
                                "row this login can see; containment unknown"]])
        self.assertEqual(run(0, hidden=()), [])

    def test_unknown_rows_become_check_error(self):
        class Conn:
            def __init__(self, out):
                self.out = out

            def query(self, sql, db):
                return 0, self.out, ""
        sep = __import__("sqlhc.runner", fromlist=["SEP"]).SEP
        for rows in (run(option=False), run(0, hidden=(9,)), run(1, dbs=[("A", 5, 1)], hidden=(9,))):
            out = "\n".join(sep.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"
            res = run_check(Conn(out), S50, "master")
            self.assertEqual(res, {"error": S50["unjudged"]["error"]}, rows)
            self.assertTrue(S50["unjudged"]["error"].startswith("not judged:"))
        rows = run(1, dbs=[("A", 5, 1)])
        out = "\n".join(sep.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"
        self.assertEqual(run_check(Conn(out), S50, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            for r in run(in_use, cfg, dbs=[("S", 5, 1)]):
                self.assertIn(r[2], ("0", "1"))

    def test_impact_line(self):
        text = IMPACT["S50"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for phrase in ("without a server login", "once the option is on"):
            self.assertIn(phrase, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S50["fix"])
        order = ["Change nothing until", "Do not turn the server option off as a first step",
                 "disables contained database authentication for every contained database",
                 "do not drop contained users or change a database's containment",
                 "record its users with passwords", "ALTER ANY USER",
                 "If only the server option row is listed (no database is contained)",
                 "after recording the current value so it can be set back",
                 "While any database is still contained, a plain RECONFIGURE does not apply 0",
                 "RECONFIGURE WITH OVERRIDE", "cuts off every contained user on the instance",
                 "separate owner-approved, instance-wide authentication change", "never as routine cleanup",
                 "security best practices", "SUCCESSFUL_DATABASE_AUTHENTICATION_GROUP",
                 "FAILED_DATABASE_AUTHENTICATION_GROUP",
                 "does not list contained users or prove that anyone uses them"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("DROP USER", "SET CONTAINMENT = NONE", "KILL"):
            self.assertNotIn(bad, fix)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S50 |", readme)
        self.assertIn("Lab proof 24 (`lab/seed-contained.sql`, `lab/assert-contained.py`)", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)
        self.assertNotIn("S50 has offline tests only so far", readme)
        self.assertIn("The sample report shows the lab result: S50 lists the `(server option)` row", readme)

    def test_sample_has_real_s50_result(self):
        # Lab run 2026-12-05: the server option (on) and ContainPartial listed; ContainNone not.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s50 = json.load(f)["results"]["server"]["S50"]
        self.assertNotIn("error", s50)
        self.assertEqual(sorted((r[0], r[1], r[2], r[3]) for r in s50["rows"]),
                         [("(server option)", "(instance)", "1", "1"),
                          ("ContainPartial", "PARTIAL", "1", "1")])

    def test_compare_keeps_server_row_and_database_apart(self):
        def res(s50):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S50"] = s50
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 09:00:00",
                    "secs": 1, "dbs": ["Sales"], "skipped_dbs": [],
                    "results": {"server": server, "db": {"Sales": {}}}, "full_query_text": False}

        def st(before, after):
            return sorted((x["status"], (x["after"] or x["before"])[0])
                          for x in compare(before, after)["items"] if x["check"] == "S50")
        db_on = ["Sales", "PARTIAL", "1", "1", NOTE_DB_ON]
        pending = ["(server option)", "(instance)", "1", "0", NOTE_ON_PENDING_OFF]
        db_pending = ["Sales", "PARTIAL", "1", "0", NOTE_DB_ON]
        # Same items, option values moved: changed, not fixed plus new.
        self.assertEqual(st(res({"rows": [SERVER_ON, db_on]}), res({"rows": [pending, db_pending]})),
                         [("changed", "(server option)"), ("changed", "Sales")])
        # Option turned off and database no longer contained: fixed.
        self.assertEqual(st(res({"rows": [SERVER_ON, db_on]}), res({"rows": []})),
                         [("fixed", "(server option)"), ("fixed", "Sales")])
        # A database that happens to be named '(server option)' never matches the server row. The
        # collector skips such a name, so its row is unknown, not new.
        odd = ["(server option)", "PARTIAL", "1", "1", NOTE_DB_ON]
        self.assertEqual(st(res({"rows": [SERVER_ON]}), res({"rows": [SERVER_ON, odd]})),
                         [("unchanged", "(server option)"), ("unknown", "(server option)")])
        # A not-judged run (stored as an error) is unknown, never fixed.
        err = {"error": S50["unjudged"]["error"]}
        self.assertEqual([s for s, _ in st(res({"rows": [SERVER_ON]}), res(err))], ["unknown"])


if __name__ == "__main__":
    unittest.main()
