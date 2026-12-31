"""S59: delayed durability forced or allowed, or legacy automatic checkpoints, in user databases.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.databases
and sys.master_files tables (attached as schema "sys"). This proves the row filter (system
databases, snapshots and databases that are not ONLINE skipped), the value/concern/note columns
and the fail-closed unknown rows, not SQL Server execution. Lab proof 33 checks FORCED, ALLOWED,
target-0 and a default control database on a real container.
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

S59 = next(c for c in SERVER_CHECKS if c["id"] == "S59")
DD, TRT = "delayed durability", "target recovery time"
NOTE_FORCED = ("FORCED: single-database commits are delayed durable (cross-database, distributed and "
               "change-tracked ones stay fully durable), so recent commits can be lost on a crash, "
               "restart or failover")
NOTE_ALLOWED = ("ALLOWED: a transaction that asks for delayed durability can be lost on a crash, "
                "restart or failover after its commit; other commits stay fully durable")
NOTE_LEGACY = ("legacy automatic checkpoints (paced by the server recovery interval option); indirect "
               "checkpoints with 60 seconds are the default for databases created on SQL Server 2016 "
               "and later")
# System databases with odd values: they must never be listed.
SYSTEM = [("master", 1, 0, None, 0, 0), ("tempdb", 2, 0, None, 2, 0), ("model", 3, 0, None, 1, 0),
          ("msdb", 4, 0, None, 0, 0)]


def run(dbs=(), hidden=(), system=SYSTEM):
    """dbs: (name, database_id, state, source_database_id, delayed_durability, target_recovery)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, "
                    "source_database_id INTEGER, delayed_durability INTEGER, "
                    "target_recovery_time_in_seconds INTEGER, is_auto_close_on INTEGER)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        rows = list(system) + list(dbs)
        for r in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?, ?)", (*r, 0))
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S59["sql"]).fetchall()]


def db(name, dbid, dd: "int | None" = 0, trt: "int | None" = 60, state: "int | None" = 0,
       src: "int | None" = None):
    return (name, dbid, state, src, dd, trt)


FORCED = ["DurForced", DD, "FORCED", "medium", NOTE_FORCED]
ALLOWED = ["DurAllowed", DD, "ALLOWED", "low", NOTE_ALLOWED]
LEGACY = ["LegacyCkpt", TRT, "0", "low", NOTE_LEGACY]
LAB = [db("DurForced", 5, 2), db("DurAllowed", 6, 1), db("LegacyCkpt", 7, 0, 0), db("DurControl", 8)]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S59CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S59["sql"])
        self.assertEqual(S59["severity"], "medium")
        self.assertEqual(S59["area"], "Recoverability")
        self.assertIn(S59["area"], AREA_RANK)
        self.assertEqual(S59["cols"], ["database", "setting", "value", "concern", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S59"), 1)
        self.assertNotIn("S59", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S59"], ["database", "setting"])
        self.assertNotIn("S59", CAPPED)
        self.assertEqual(S59["unjudged"]["col"], "concern")
        self.assertEqual(S59["unjudged"]["value"], "unknown")
        self.assertTrue(S59["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_databases_and_master_files_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S59["sql"])), {"databases", "master_files"})
        self.assertNotRegex(S59["sql"], r"SELECT\s+\*")
        self.assertNotIn("configurations", S59["sql"])

    def test_lab_fixture(self):
        self.assertEqual(run(LAB), [ALLOWED, FORCED, LEGACY])

    def test_defaults_are_clean(self):
        self.assertEqual(run([db("A", 5), db("B", 6, 0, 1), db("C", 7, 0, 300)]), [])
        self.assertEqual(run(), [])

    def test_both_settings_on_one_database(self):
        self.assertEqual(run([db("Both", 5, 2, 0)]),
                         [["Both", DD, "FORCED", "medium", NOTE_FORCED],
                          ["Both", TRT, "0", "low", NOTE_LEGACY]])

    def test_system_databases_never_listed(self):
        self.assertEqual(run(), [])
        rows = run(system=[("master", 1, 0, None, 2, 0), ("tempdb", 2, 0, None, None, None)])
        self.assertEqual(rows, [])

    def test_snapshot_and_not_online_skipped(self):
        self.assertEqual(run([db("Snap", 5, 2, 0, src=9), db("Off", 6, 2, 0, state=6),
                              db("Rest", 7, 1, 0, state=1), db("NullState", 8, 2, 0, state=None)]), [])
        # A snapshot or a non-ONLINE database with NULL values is not a not-judged row either.
        self.assertEqual(run([db("Snap", 5, None, None, src=9), db("Off", 6, None, None, state=6)]), [])

    def test_unreadable_online_value_is_unknown(self):
        for dd, trt in ((None, 60), (0, None), (3, 60), (-1, 60), (0, -5)):
            rows = run([db("Closed", 5, dd, trt), db("DurForced", 6, 2)])
            unknown = next(r for r in rows if r[3] == "unknown")
            self.assertEqual(unknown[:4], ["Closed", "(sys.databases)", "unknown", "unknown"], (dd, trt))
            self.assertIn("cause not established", unknown[4])
            self.assertIn(["DurForced", DD, "FORCED", "medium", NOTE_FORCED], rows)

    def test_hidden_database_is_unknown(self):
        rows = run(LAB, hidden=(40, 41))
        self.assertEqual(rows[0][:4], ["(not visible to this login)", "(sys.databases)", "unknown", "unknown"])
        self.assertTrue(rows[0][4].startswith("2 database(s) have files"), rows[0])

    def test_unknown_row_becomes_check_error(self):
        for rows in (run(LAB, hidden=(40,)), run([db("Closed", 5, None, None)])):
            got = run_check(Conn(rows), S59, "master")
            self.assertTrue(got["error"].startswith(S59["unjudged"]["error"]))
            self.assertEqual(got["rows"], [r for r in rows if r[3] != "unknown"])
        rows = run(LAB)
        self.assertEqual(run_check(Conn(rows), S59, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for dd in (0, 1, 2):
            for trt in (0, 1, 60):
                for r in run([db("X", 5, dd, trt)]):
                    self.assertIn(r[3], ("medium", "low"), r)

    def test_impact_line(self):
        text = IMPACT["S59"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("may let commits return before they are on disk", "can be lost",
                       "legacy automatic checkpoints", "with its owner"):
            self.assertIn(phrase, text)
        for bad in ("will lose", "always", "is losing"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S59["fix"])
        order = ["Change nothing until each listed database's owner",
                 "can be deliberate choices",
                 "except cross-database and distributed transactions and writes to change-tracked tables",
                 "lost on a crash and also on a planned shutdown or restart",
                 "no durability guarantee",
                 "log backups and log shipping carry only transactions already written to disk",
                 "Ask the owner how much recent work",
                 "record the current value",
                 "test the workload with full durability",
                 "SET DELAYED_DURABILITY = DISABLED",
                 "sys.sp_flush_log",
                 "later commits stay exposed until the next flush",
                 "a COMMIT that asks for full durability is still delayed",
                 "find that code with the owner before any change",
                 "SQL Server 2016 and later",
                 "performance degradation",
                 "SET TARGET_RECOVERY_TIME = 60 SECONDS",
                 "without a restart",
                 "set it back if it hurts",
                 "S41 lists them",
                 "This check reads sys.databases and sys.master_files only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        # Review r1: under FORCED a single-database write is still delayed, and not every commit is.
        for bad in ("RECONFIGURE", "recovery interval', ", "DROP", "KILL", "SET RECOVERY SIMPLE",
                    "restart the service", "fully durable write", "every commit is delayed",
                    "every commit returns", "or a small"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S59"') - 2500:src.index('"id": "S59"')]
        for page in ("logs/control-transaction-durability", "logs/database-checkpoints-sql-server",
                     "logs/change-the-target-recovery-time-of-a-database-sql-server",
                     "system-catalog-views/sys-databases-transact-sql"):
            self.assertIn(page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S59 |", readme)
        self.assertIn("Lab proof 33 (`lab/seed-durability.sql`, `lab/assert-durability.py`)", readme)
        self.assertIn("logs/control-transaction-durability", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("The sample report shows the lab result: S59 lists `DurAllowed`, `DurForced` and `LegacyCkpt` only.", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 63)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S59 uses only sys.databases and sys.master_files, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S59", f.read())

    def test_sample_has_real_s59_result(self):
        # Lab run 2026-12-06: the three seeded databases listed; DurControl and system databases not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s59 = json.load(f)["results"]["server"]["S59"]
        self.assertNotIn("error", s59)
        self.assertEqual([r[:3] for r in s59["rows"]], [["DurAllowed", "delayed durability", "ALLOWED"],
                                                        ["DurForced", "delayed durability", "FORCED"],
                                                        ["LegacyCkpt", "target recovery time", "0"]])

    def test_compare_keys_on_database_and_setting(self):
        def res(s59):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S59"] = s59
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": dbs, "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {} for d in dbs}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S59")
        dbs = ["X"]
        allowed = ["X", DD, "ALLOWED", "low", NOTE_ALLOWED]
        forced = ["X", DD, "FORCED", "medium", NOTE_FORCED]
        legacy = ["X", TRT, "0", "low", NOTE_LEGACY]
        self.assertEqual(st(res({"rows": [allowed]}), res({"rows": [forced]})), ["changed"])
        self.assertEqual(st(res({"rows": [forced, legacy]}), res({"rows": [forced]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [legacy]})), ["new"])
        self.assertEqual(st(res({"rows": [forced]}), res({"error": S59["unjudged"]["error"]})), ["unknown"])
        # A database the after run did not check (offline, no access) is unknown, never fixed.
        dbs = []
        self.assertEqual(st(res({"rows": [forced]}), res({"rows": []})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
