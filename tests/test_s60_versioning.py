"""S60: forced parameterization or row versioning (snapshot isolation, read committed snapshot) in user databases.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.databases
and sys.master_files tables (attached as schema "sys"). This proves the row filter (system
databases, snapshots and databases that are not ONLINE skipped), the value/note columns, the
PENDING states and the fail-closed unknown rows, not SQL Server execution. Lab proof 34 checks
FORCED, snapshot isolation ON, read committed snapshot ON and a default control database on a
real container.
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

S60 = next(c for c in SERVER_CHECKS if c["id"] == "S60")
PF, SI, RC = "parameterization", "allow snapshot isolation", "read committed snapshot"
NOTE_FORCED = ("FORCED: eligible literals in ad hoc queries become parameters (Microsoft lists exceptions), "
               "so queries that differ only in values can share one plan that may suit some values badly; "
               "may be deliberate")
NOTE_SI_ON = ("ON: transactions may use SNAPSHOT isolation, and changes keep row versions in the version "
              "store (tempdb, or this database when ADR is on); may be deliberate")
NOTE_SI_POFF = ("PENDING_OFF: being turned off; it waits for the transactions that were active when it was "
                "set to finish")
NOTE_SI_PON = ("PENDING_ON: being turned on; it waits for the transactions that were changing data when it "
               "was set to finish, and SNAPSHOT transactions cannot use this database until it is ON")
NOTE_RCSI = ("ON: READ COMMITTED reads use row versions instead of shared locks, so readers and writers block "
             "each other less, and changes keep row versions in the version store (tempdb, or this database "
             "when ADR is on); may be deliberate")
# System databases with odd values: they must never be listed (msdb has RCSI-like settings on some
# installs, and model's settings are copied to new databases).
SYSTEM = [("master", 1, 0, None, 0, 1, 0), ("tempdb", 2, 0, None, 1, 1, 1), ("model", 3, 0, None, 0, 0, 1),
          ("msdb", 4, 0, None, 0, 1, 1)]


def run(dbs=(), hidden=(), system=SYSTEM):
    """dbs: (name, database_id, state, source_database_id, pf, snapshot_isolation_state, rcsi)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, "
                    "source_database_id INTEGER, is_parameterization_forced INTEGER, "
                    "snapshot_isolation_state INTEGER, is_read_committed_snapshot_on INTEGER)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        rows = list(system) + list(dbs)
        for r in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?, ?)", r)
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S60["sql"]).fetchall()]


def db(name, dbid, pf: "int | None" = 0, si: "int | None" = 0, rc: "int | None" = 0,
       state: "int | None" = 0, src: "int | None" = None):
    return (name, dbid, state, src, pf, si, rc)


FORCED = ["ParamForced", PF, "FORCED", NOTE_FORCED]
SNAP = ["SnapAllow", SI, "ON", NOTE_SI_ON]
RCSI = ["RcsiOn", RC, "ON", NOTE_RCSI]
LAB = [db("ParamForced", 5, 1), db("SnapAllow", 6, si=1), db("RcsiOn", 7, rc=1), db("VerControl", 8)]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S60CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S60["sql"])
        self.assertEqual(S60["severity"], "low")
        self.assertEqual(S60["area"], "Performance")
        self.assertIn(S60["area"], AREA_RANK)
        self.assertEqual(S60["cols"], ["database", "setting", "value", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S60"), 1)
        self.assertNotIn("S60", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S60"], ["database", "setting"])
        self.assertNotIn("S60", CAPPED)
        self.assertEqual(S60["unjudged"]["col"], "value")
        self.assertEqual(S60["unjudged"]["value"], "unknown")
        self.assertTrue(S60["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_databases_and_master_files_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S60["sql"])), {"databases", "master_files"})
        self.assertNotRegex(S60["sql"], r"SELECT\s+\*")
        self.assertNotIn("configurations", S60["sql"])
        self.assertNotIn("dm_tran", S60["sql"])

    def test_lab_fixture(self):
        self.assertEqual(run(LAB), [FORCED, RCSI, SNAP])

    def test_defaults_are_clean(self):
        self.assertEqual(run([db("A", 5), db("B", 6), db("C", 7)]), [])
        self.assertEqual(run(), [])

    def test_all_settings_on_one_database(self):
        self.assertEqual(run([db("All", 5, 1, 1, 1)]),
                         [["All", SI, "ON", NOTE_SI_ON], ["All", PF, "FORCED", NOTE_FORCED],
                          ["All", RC, "ON", NOTE_RCSI]])

    def test_notes_do_not_overclaim(self):
        # Review r1: forced parameterization has documented exceptions, and PENDING_ON makes no
        # claim about when row versions start (Learn pages differ on it).
        self.assertIn("eligible literals", NOTE_FORCED)
        self.assertIn("Microsoft lists exceptions", NOTE_FORCED)
        self.assertNotIn("row versions start", S60["sql"])
        self.assertIn("SNAPSHOT transactions cannot use this database until it is ON", NOTE_SI_PON)

    def test_pending_states(self):
        self.assertEqual(run([db("Off", 5, si=2), db("On", 6, si=3)]),
                         [["Off", SI, "PENDING_OFF", NOTE_SI_POFF], ["On", SI, "PENDING_ON", NOTE_SI_PON]])

    def test_system_databases_never_listed(self):
        self.assertEqual(run(), [])
        rows = run(system=[("master", 1, 0, None, 1, 1, 1), ("tempdb", 2, 0, None, None, None, None)])
        self.assertEqual(rows, [])

    def test_snapshot_and_not_online_skipped(self):
        self.assertEqual(run([db("Snap", 5, 1, 1, 1, src=9), db("Off", 6, 1, 1, 1, state=6),
                              db("Rest", 7, 1, 1, 1, state=1), db("NullState", 8, 1, 1, 1, state=None)]), [])
        # A snapshot or a non-ONLINE database with NULL values is not a not-judged row either.
        self.assertEqual(run([db("Snap", 5, None, None, None, src=9),
                              db("Off", 6, None, None, None, state=6)]), [])

    def test_unreadable_online_value_is_unknown(self):
        for pf, si, rc in ((None, 0, 0), (0, None, 0), (0, 0, None), (2, 0, 0), (0, 4, 0), (0, -1, 0),
                           (0, 0, 2), (-1, 0, 0)):
            rows = run([db("Closed", 5, pf, si, rc), db("ParamForced", 6, 1)])
            self.assertEqual(rows[0][:3], ["(not readable)", "(sys.databases)", "unknown"], (pf, si, rc))
            self.assertTrue(rows[0][3].startswith("1 ONLINE user database(s)"), rows[0])
            self.assertIn(FORCED, rows)

    def test_hidden_database_is_unknown(self):
        rows = run(LAB, hidden=(40, 41))
        self.assertEqual(rows[0][:3], ["(not visible to this login)", "(sys.databases)", "unknown"])
        self.assertTrue(rows[0][3].startswith("2 database(s) have files"), rows[0])

    def test_unknown_row_becomes_check_error(self):
        for rows in (run(LAB, hidden=(40,)), run([db("Closed", 5, None, None, None)])):
            self.assertEqual(run_check(Conn(rows), S60, "master"), {"error": S60["unjudged"]["error"]})
        rows = run(LAB)
        self.assertEqual(run_check(Conn(rows), S60, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for pf in (0, 1):
            for si in (0, 1, 2, 3):
                for rc in (0, 1):
                    for r in run([db("X", 5, pf, si, rc)]):
                        self.assertIn(r[2], ("FORCED", "ON", "PENDING_ON", "PENDING_OFF"), r)

    def test_impact_line(self):
        text = IMPACT["S60"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("may be deliberate", "change query plans", "version store", "with its owner"):
            self.assertIn(phrase, text)
        for bad in ("will", "always", "must"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S60["fix"])
        order = ["Change nothing until each listed database's owner",
                 "often deliberate",
                 "Never turn a listed setting off as routine cleanup",
                 "can cut compilations",
                 "indexed views or indexes on computed columns",
                 "compare plans and timings",
                 "TEMPLATE plan guide with the PARAMETERIZATION SIMPLE hint",
                 "eligible statements across the database (Microsoft lists exceptions)",
                 "flushes that database's cached plans",
                 "record the current value",
                 "agreed window",
                 "in tempdb, or in the database itself when accelerated database recovery (ADR) is on",
                 "long-running transactions",
                 "transactions that ask for SNAPSHOT isolation fail",
                 "take shared locks again",
                 "must be the only connection in the database",
                 "tested application change with the owner",
                 "A PENDING row is a change still in progress",
                 "S41 lists them",
                 "This check reads sys.databases and sys.master_files only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("RECONFIGURE", "DROP", "KILL", "DBCC FREEPROCCACHE", "ROLLBACK IMMEDIATE",
                    "restart the service", "SET PARAMETERIZATION SIMPLE;", "= OFF;", "every ad hoc query"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S60"') - 2500:src.index('"id": "S60"')]
        for page in ("query-processing-architecture-guide#forced-parameterization",
                     "sql-server-transaction-locking-and-row-versioning-guide",
                     "statements/alter-database-transact-sql-set-options",
                     "system-catalog-views/sys-databases-transact-sql"):
            self.assertIn(page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S60 |", readme)
        self.assertIn("Lab proof 34 (`lab/seed-versioning.sql`, `lab/assert-versioning.py`)", readme)
        self.assertIn("sql-server-transaction-locking-and-row-versioning-guide", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("The sample report shows the lab result: S60 lists `ParamForced`, `RcsiOn` and `SnapAllow` only.", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 64)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S60 uses only sys.databases and sys.master_files, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S60", f.read())

    def test_sample_has_real_s60_result(self):
        # Lab run 2026-12-06: the three seeded databases listed; VerControl and system databases not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s60 = json.load(f)["results"]["server"]["S60"]
        self.assertNotIn("error", s60)
        self.assertEqual([r[:3] for r in s60["rows"]], [["ParamForced", "parameterization", "FORCED"],
                                                        ["RcsiOn", "read committed snapshot", "ON"],
                                                        ["SnapAllow", "allow snapshot isolation", "ON"]])

    def test_compare_keys_on_database_and_setting(self):
        def res(s60):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S60"] = s60
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": dbs, "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {} for d in dbs}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S60")
        dbs = ["X"]
        pending = ["X", SI, "PENDING_ON", NOTE_SI_PON]
        on = ["X", SI, "ON", NOTE_SI_ON]
        forced = ["X", PF, "FORCED", NOTE_FORCED]
        self.assertEqual(st(res({"rows": [pending]}), res({"rows": [on]})), ["changed"])
        self.assertEqual(st(res({"rows": [forced, on]}), res({"rows": [on]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [forced]})), ["new"])
        self.assertEqual(st(res({"rows": [forced]}), res({"error": S60["unjudged"]["error"]})), ["unknown"])
        # A database the after run did not check (offline, no access) is unknown, never fixed.
        dbs = []
        self.assertEqual(st(res({"rows": [forced]}), res({"rows": []})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
