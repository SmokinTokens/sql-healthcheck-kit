"""S52: cross-database ownership chaining on for the instance, or for user databases.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake
sys.configurations, sys.databases and sys.master_files tables (attached as schema "sys").
This proves the row filter (master, tempdb and msdb skipped), the option notes (on, pending
RECONFIGURE both ways), the per-database notes and the fail-closed unknown rows, not SQL
Server execution. Lab proof 26 checks a DB_CHAINING ON database, an OFF control and the
system databases on a real container, with the server option left at 0.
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
from sqlhc.runner import guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S52 = next(c for c in SERVER_CHECKS if c["id"] == "S52")
OPT = "cross db ownership chaining"
NOTE_ON = ("on: every user database can take part in cross-database ownership chains, "
           "whatever its own setting")
NOTE_ON_PENDING_OFF = "on now; configured off, waits for RECONFIGURE"
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_DB_SERVER_ON = "DB_CHAINING on; the server option is on too, so this database takes part either way"
NOTE_DB = ("DB_CHAINING on: can be the source or target of an ownership chain with other databases "
           "that have it on (master, tempdb and msdb do by design)")
NOTE_NO_OPT = "unknown: no cross db ownership chaining value in sys.configurations"
# master, tempdb and msdb have chaining on by design; model is off.
SYSTEM = [("master", 1, 1), ("tempdb", 2, 1), ("model", 3, 0), ("msdb", 4, 1)]


def run(in_use=0, cfg=None, dbs=(), hidden=(), option=True, system=SYSTEM):
    """dbs: (name, database_id, is_db_chaining_on) rows added to the system databases.
    hidden: database_ids with files but no visible sys.databases row."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, is_db_chaining_on INTEGER)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 5, 5)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)",
                        (OPT, in_use if cfg is None else cfg, in_use))
        rows = list(system) + list(dbs)
        for name, dbid, on in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?)", (name, dbid, on))
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S52["sql"]).fetchall()]


SERVER_ON = ["(server option)", "(instance)", "1", "1", NOTE_ON]


def db_row(name, in_use="0", cfg="0", note=NOTE_DB):
    return [name, "database", in_use, cfg, note]


class S52CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S52["sql"])
        self.assertEqual(S52["severity"], "medium")
        self.assertEqual(S52["area"], "Security")
        self.assertIn(S52["area"], AREA_RANK)
        self.assertEqual(S52["cols"], ["name", "scope", "xdb_in_use", "xdb_configured", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S52"), 1)
        self.assertNotIn("S52", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S52"], ["name", "scope"])
        self.assertNotIn("S52", CAPPED)
        self.assertEqual(S52["unjudged"]["col"], "xdb_in_use")
        self.assertEqual(S52["unjudged"]["value"], "unknown")
        # Reads only what the reader already reads: no new grant needed.
        sql = S52["sql"].lower()
        for view in re.findall(r"\bsys\.\w+", sql):
            self.assertIn(view, ("sys.configurations", "sys.databases", "sys.master_files"))

    def test_default_is_clean_system_databases_skipped(self):
        self.assertEqual(run(0), [])
        self.assertEqual(run(0, dbs=[("Sales", 5, 0)]), [])

    def test_skip_is_by_database_id_not_name(self):
        # A user database named like a system one is still judged; model (3) is never skipped.
        self.assertEqual(run(0, dbs=[("msdb_copy", 7, 1)]), [db_row("msdb_copy")])
        self.assertEqual(run(0, system=[("master", 1, 1), ("tempdb", 2, 1), ("model", 3, 1), ("msdb", 4, 1)]),
                         [db_row("model")])

    def test_option_on_is_one_server_row(self):
        self.assertEqual(run(1), [SERVER_ON])
        self.assertEqual(run(1, dbs=[("Sales", 5, 0)]), [SERVER_ON])

    def test_pending_reconfigure_both_ways(self):
        self.assertEqual(run(1, cfg=0), [["(server option)", "(instance)", "1", "0", NOTE_ON_PENDING_OFF]])
        self.assertEqual(run(0, cfg=1), [["(server option)", "(instance)", "0", "1", NOTE_OFF_PENDING_ON]])

    def test_chaining_database_listed_off_control_not(self):
        self.assertEqual(run(0, dbs=[("ChainOn", 5, 1), ("ChainOff", 6, 0)]), [db_row("ChainOn")])

    def test_database_note_follows_server_option(self):
        self.assertEqual(run(1, dbs=[("ChainOn", 5, 1)]),
                         [SERVER_ON, db_row("ChainOn", "1", "1", NOTE_DB_SERVER_ON)])
        self.assertEqual(run(1, cfg=0, dbs=[("ChainOn", 5, 1)])[1],
                         db_row("ChainOn", "1", "0", NOTE_DB_SERVER_ON))
        self.assertEqual(run(0, cfg=1, dbs=[("ChainOn", 5, 1)])[1], db_row("ChainOn", "0", "1", NOTE_DB))

    def test_missing_option_is_unknown(self):
        got = run(option=False)
        self.assertEqual(got, [["(server option)", "(instance)", "unknown", "unknown", NOTE_NO_OPT]])
        got = run(option=False, dbs=[("Sales", 5, 1)])
        self.assertIn(["Sales", "database", "unknown", "unknown", NOTE_NO_OPT], got)
        self.assertEqual(len(got), 2)

    def test_hidden_databases_fail_closed(self):
        got = run(0, hidden=(7, 8))
        self.assertEqual(got, [["(not visible to this login)", "unknown", "unknown", "unknown",
                                "2 database(s) have files in sys.master_files but no sys.databases "
                                "row this login can see; chaining setting unknown"]])
        self.assertEqual(run(0, hidden=()), [])

    def test_unknown_rows_become_check_error(self):
        class Conn:
            def __init__(self, out):
                self.out = out

            def query(self, sql, db):
                return 0, self.out, ""
        sep = __import__("sqlhc.runner", fromlist=["SEP"]).SEP
        for rows in (run(option=False), run(0, hidden=(9,)), run(0, dbs=[("A", 5, 1)], hidden=(9,))):
            out = "\n".join(sep.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"
            res = run_check(Conn(out), S52, "master")
            self.assertEqual(res, {"error": S52["unjudged"]["error"]}, rows)
            self.assertTrue(S52["unjudged"]["error"].startswith("not judged:"))
        rows = run(1, dbs=[("A", 5, 1)])
        out = "\n".join(sep.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"
        self.assertEqual(run_check(Conn(out), S52, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            for r in run(in_use, cfg, dbs=[("S", 5, 1)]):
                self.assertIn(r[2], ("0", "1"))

    def test_impact_line(self):
        text = IMPACT["S52"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for phrase in ("is or will be on", "sysadmin"):
            self.assertIn(phrase, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S52["fix"])
        order = ["Change nothing until",
                 "Do not turn it off as a first step",
                 "fully test all applications, including third-party ones",
                 "First record the current values",
                 "potentially gain sysadmin",
                 "TRUSTWORTHY (S04)",
                 "If the server option row is listed",
                 "set DB_CHAINING ON for those databases first",
                 "sp_configure 'cross db ownership chaining', 0 and RECONFIGURE",
                 "SET DB_CHAINING OFF in an agreed window after testing",
                 "trusted, related databases",
                 "Leave master, tempdb and msdb as they are",
                 "does not list the objects or chains"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "DROP ", "KILL", "restart the service", "SET TRUSTWORTHY",
                    "ALTER AUTHORIZATION", "either setting needs sysadmin"):
            self.assertNotIn(bad, fix)

    def test_fix_names_each_settings_own_permission(self):
        # Learn: the server option needs sysadmin; ALTER DATABASE ... DB_CHAINING needs
        # ALTER ANY DATABASE. Do not send operators to sysadmin for the database option.
        fix = re.sub(r"\s+", " ", S52["fix"])
        self.assertIn("the server option needs a sysadmin member and DB_CHAINING needs "
                      "ALTER ANY DATABASE permission", fix)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S52 |", readme)
        self.assertIn("Lab proof 26 (`lab/seed-xdbchain.sql`, `lab/assert-xdbchain.py`)", readme)
        self.assertIn("cross-db-ownership-chaining-server-configuration-option", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 56)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)
        self.assertIn("The sample report shows the lab result: S52 lists `ChainOn` only.", readme)

    def test_sample_has_real_s52_result(self):
        # Lab run 2026-12-05: only ChainOn listed; ChainOff, system databases and the server option not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s52 = json.load(f)["results"]["server"]["S52"]
        self.assertNotIn("error", s52)
        self.assertEqual([r[0] for r in s52["rows"]], ["ChainOn"])

    def test_compare_keeps_server_row_and_database_apart(self):
        def res(s52):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S52"] = s52
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 09:00:00",
                    "secs": 1, "dbs": ["Sales"], "skipped_dbs": [],
                    "results": {"server": server, "db": {"Sales": {}}}, "full_query_text": False}

        def st(before, after):
            return sorted((x["status"], (x["after"] or x["before"])[0])
                          for x in compare(before, after)["items"] if x["check"] == "S52")
        on = db_row("Sales", "1", "1", NOTE_DB_SERVER_ON)
        pending = ["(server option)", "(instance)", "1", "0", NOTE_ON_PENDING_OFF]
        on_pending = db_row("Sales", "1", "0", NOTE_DB_SERVER_ON)
        # Same items, option values moved: changed, not fixed plus new.
        self.assertEqual(st(res({"rows": [SERVER_ON, on]}), res({"rows": [pending, on_pending]})),
                         [("changed", "(server option)"), ("changed", "Sales")])
        # Option and DB_CHAINING turned off: fixed.
        self.assertEqual(st(res({"rows": [SERVER_ON, on]}), res({"rows": []})),
                         [("fixed", "(server option)"), ("fixed", "Sales")])
        # A database that happens to be named '(server option)' never matches the server row. The
        # collector skips such a name, so its row is unknown, not new.
        odd = db_row("(server option)", "1", "1", NOTE_DB_SERVER_ON)
        self.assertEqual(st(res({"rows": [SERVER_ON]}), res({"rows": [SERVER_ON, odd]})),
                         [("unchanged", "(server option)"), ("unknown", "(server option)")])
        # A not-judged run (stored as an error) is unknown, never fixed.
        err = {"error": S52["unjudged"]["error"]}
        self.assertEqual([s for s, _ in st(res({"rows": [SERVER_ON]}), res(err))], ["unknown"])


if __name__ == "__main__":
    unittest.main()
