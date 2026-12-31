"""S41: databases not ONLINE, or ONLINE but SINGLE_USER / RESTRICTED_USER.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake
sys.databases and sys.master_files tables (attached as schema "sys"). This proves the row
filter, the per-state notes, the RESTORING / availability group labels and the fail-closed
not-visible row, not SQL Server execution. Lab proof 18 checks OFFLINE, SINGLE_USER and an
ONLINE control on a real container.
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
from sqlhc.runner import guard  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S41 = next(c for c in SERVER_CHECKS if c["id"] == "S41")
STATES = {0: "ONLINE", 1: "RESTORING", 2: "RECOVERING", 3: "RECOVERY_PENDING", 4: "SUSPECT",
          5: "EMERGENCY", 6: "OFFLINE", 7: "COPYING", 10: "OFFLINE_SECONDARY"}
ACCESS = {0: "MULTI_USER", 1: "SINGLE_USER", 2: "RESTRICTED_USER"}
NOTE = {
    1: "RESTORING: can be normal (log shipping secondary, mirroring mirror or restore WITH NORECOVERY); "
       "confirm with the owner",
    2: "RECOVERING: recovery is running; check again later and read the error log if it stays",
    3: "RECOVERY_PENDING: recovery could not start (missing files or resources); read the error log",
    4: "SUSPECT: the primary filegroup may be damaged; read the error log and plan with the owner",
    5: "EMERGENCY: set by a sysadmin for troubleshooting; find out who set it and why",
    6: "OFFLINE: taken offline by a user action; confirm it is intended",
}
AG_NOTE = "RESTORING: availability group database; read sys.dm_hadr_database_replica_states before acting"
OTHER = "not ONLINE: state not described here; see the state column"
SINGLE = "ONLINE but SINGLE_USER: one connection at a time; confirm maintenance is over"
RESTRICTED = ("ONLINE but RESTRICTED_USER: only db_owner, dbcreator and sysadmin can connect; "
              "confirm it is intended")
HIDDEN = "(not visible to this login)"


def hidden_note(n):
    return f"{n} database(s) have files in sys.master_files but no sys.databases row this login can see; state unknown"


SYSTEM = [("master", 1, 0, 0, None), ("tempdb", 2, 0, 0, None), ("model", 3, 0, 0, None), ("msdb", 4, 0, 0, None)]


def run(dbs=(), hidden=(), files_per_db=2, desc=True):
    """dbs: (name, database_id, state, user_access, replica_id) rows visible in sys.databases,
    added to the four ONLINE system databases. hidden: database_ids with files but no visible row.
    desc=False leaves state_desc / user_access_desc NULL."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, state_desc TEXT, "
                    "user_access INTEGER, user_access_desc TEXT, replica_id TEXT)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        rows = list(SYSTEM) + list(dbs)
        for name, dbid, state, access, replica in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (name, dbid, state, STATES.get(state) if desc and state is not None else None,
                         access, ACCESS.get(access) if desc and access is not None else None, replica))
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in range(1, files_per_db + 1):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S41["sql"]).fetchall()]


class S41CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S41["sql"])
        self.assertEqual(S41["severity"], "medium")
        self.assertEqual(S41["area"], "Recoverability")
        self.assertIn(S41["area"], AREA_RANK)
        self.assertEqual(S41["cols"], ["database", "state", "user_access", "note"])
        self.assertNotIn("S41", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))

    def test_all_online_multi_user_is_clean(self):
        self.assertEqual(run([("App", 5, 0, 0, None), ("Sales", 6, 0, 0, None)]), [])

    def test_each_documented_state_has_its_note(self):
        for state, note in NOTE.items():
            rows = run([("App", 5, state, 0, None), ("Ok", 6, 0, 0, None)])
            self.assertEqual(rows, [["App", STATES[state], "MULTI_USER", note]], state)

    def test_restoring_is_never_called_broken(self):
        for note in (NOTE[1], AG_NOTE):
            for word in ("broken", "damaged", "corrupt", "fail"):
                self.assertNotIn(word, note.lower())
        self.assertIn("can be normal", NOTE[1])

    def test_availability_group_restoring_label(self):
        rows = run([("AgDb", 5, 1, 0, "6F9619FF-8B86-D011-B42D-00C04FC964FF")])
        self.assertEqual(rows, [["AgDb", "RESTORING", "MULTI_USER", AG_NOTE]])
        # A replica_id only changes the RESTORING note; other states keep theirs.
        rows = run([("AgDb", 5, 3, 0, "6F9619FF-8B86-D011-B42D-00C04FC964FF")])
        self.assertEqual(rows, [["AgDb", "RECOVERY_PENDING", "MULTI_USER", NOTE[3]]])

    def test_undescribed_states_still_listed(self):
        for state in (7, 10, 99):
            rows = run([("Geo", 5, state, 0, None)])
            self.assertEqual(len(rows), 1, state)
            self.assertEqual(rows[0][0], "Geo")
            self.assertEqual(rows[0][3], OTHER, state)

    def test_user_access(self):
        self.assertEqual(run([("Maint", 5, 0, 1, None)]), [["Maint", "ONLINE", "SINGLE_USER", SINGLE]])
        self.assertEqual(run([("Locked", 5, 0, 2, None)]), [["Locked", "ONLINE", "RESTRICTED_USER", RESTRICTED]])

    def test_state_note_wins_over_access(self):
        # OFFLINE + SINGLE_USER: the state note leads; the access column still shows SINGLE_USER.
        self.assertEqual(run([("Both", 5, 6, 1, None)]), [["Both", "OFFLINE", "SINGLE_USER", NOTE[6]]])

    def test_null_values_are_unknown_not_clean(self):
        rows = run([("Odd", 5, None, None, None)], desc=False)
        self.assertEqual(rows, [["Odd", "unknown", "unknown", OTHER]])
        rows = run([("Odd", 5, 0, None, None)], desc=False)
        self.assertEqual(rows, [["Odd", "unknown", "unknown", "ONLINE but user access unknown"]])

    def test_system_databases_included(self):
        dbs = [("msdb", 4, 4, 0, None)]
        con_rows = run([("App", 5, 0, 0, None)] + [])
        self.assertEqual(con_rows, [])
        # Replace msdb's ONLINE row with SUSPECT through a custom system list.
        global SYSTEM
        saved = SYSTEM
        try:
            SYSTEM = [r for r in saved if r[0] != "msdb"]
            self.assertEqual(run(dbs), [["msdb", "SUSPECT", "MULTI_USER", NOTE[4]]])
        finally:
            SYSTEM = saved
        self.assertNotIn("database_id > 4", S41["sql"])

    def test_hidden_rows_fail_closed(self):
        self.assertEqual(run([("App", 5, 0, 0, None)], hidden=[9]),
                         [[HIDDEN, "unknown", "unknown", hidden_note(1)]])
        # Counted per database, not per file.
        self.assertEqual(run(hidden=[9, 11, 12], files_per_db=5),
                         [[HIDDEN, "unknown", "unknown", hidden_note(3)]])
        # Hidden plus a visible finding: both rows, ordered by name ('(' sorts first).
        rows = run([("Zed", 5, 6, 0, None)], hidden=[9])
        self.assertEqual(rows, [[HIDDEN, "unknown", "unknown", hidden_note(1)], ["Zed", "OFFLINE", "MULTI_USER", NOTE[6]]])

    def test_one_row_per_database(self):
        rows = run([("A", 5, 6, 0, None), ("B", 6, 0, 1, None), ("C", 7, 0, 0, None)], files_per_db=4)
        self.assertEqual([r[0] for r in rows], ["A", "B"])

    def test_coalesce_not_isnull(self):
        self.assertNotIn("ISNULL", S41["sql"].upper())

    def test_reads_only_documented_sources(self):
        sql = S41["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.(?!dm_hadr)\w+", sql)), {"sys.databases", "sys.master_files"})
        self.assertNotIn("FROM sys.dm_hadr", sql)


class S41AdviceTests(unittest.TestCase):
    def norm(self, s):
        return re.sub(r"\s+", " ", s)

    def test_fix_is_conservative_and_ordered(self):
        fix = self.norm(S41["fix"])
        self.assertTrue(fix.startswith("Change nothing until the database's owner says"))
        for phrase in ("log shipping secondary", "availability group", "sys.dm_hadr_database_replica_states",
                       "read the SQL Server error log", "restore from a known good backup",
                       "Do not run DBCC CHECKDB with REPAIR_ALLOW_DATA_LOSS or set the database to EMERGENCY "
                       "as a first step", "last resort", "do not force other connections off",
                       "VIEW ANY DATABASE", "does not read the error log"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("error log"), fix.index("REPAIR_ALLOW_DATA_LOSS"))
        self.assertLess(fix.index("known good backup"), fix.index("REPAIR_ALLOW_DATA_LOSS"))
        for bad in ("ROLLBACK IMMEDIATE", "KILL", "DETACH", "SET EMERGENCY;", "SET ONLINE"):
            self.assertNotIn(bad, fix.upper() if bad.isupper() else fix)

    def test_impact(self):
        text = IMPACT["S41"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for word in ("not ONLINE", "normal", "unknown"):
            self.assertIn(word, text)

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S41"], ["database"])
        self.assertNotIn("S41", CAPPED)

    def test_compare(self):
        def res(rows, dbs=()):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S41"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 09:00:00",
                    "secs": 1, "dbs": list(dbs), "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {c["id"]: {"rows": []} for c in DB_CHECKS}
                                                         for d in dbs}},
                    "full_query_text": False}

        def st(before, after):
            return [x["status"] for x in compare(before, after)["items"] if x["check"] == "S41"]
        pending = ["App", "RECOVERY_PENDING", "MULTI_USER", NOTE[3]]
        suspect = ["App", "SUSPECT", "MULTI_USER", NOTE[4]]
        # Same database, new state: changed, not fixed plus new.
        self.assertEqual(st(res([pending]), res([suspect])), ["changed"])
        # Back ONLINE and checked by the after run: fixed.
        self.assertEqual(st(res([pending]), res([], dbs=["App"])), ["fixed"])
        # Gone from the list but not checked after (dropped, or hidden): unknown, never fixed.
        self.assertEqual(st(res([pending]), res([])), ["unknown"])
        hidden = [HIDDEN, "unknown", "unknown", hidden_note(1)]
        self.assertEqual(st(res([hidden]), res([])), ["unknown"])

    def test_readme(self):
        readme = self.norm(kit_docs())
        self.assertIn("| S41 |", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for phrase in ("(not visible to this login)", "Lab proof 18", "offline tests only",
                       "learn.microsoft.com/sql/relational-databases/databases/database-states",
                       "The run still refuses on any other failed probe",
                       "a read from `master` made after the failure still shows as `ONLINE` and `RESTRICTED_USER`",
                       "a `RESTRICTED_USER` database and an `ONLINE` `MULTI_USER` control",
                       "`restricted_dbs` in `results.json`"):
            self.assertIn(phrase, readme)
        self.assertNotIn("`RESTRICTED_USER`, `RESTORING`, `RECOVERING`", readme)

    def test_sample_has_real_s41_result(self):
        # Lab run 2026-12-05: OFFLINE and SINGLE_USER databases listed, ONLINE control not.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s41 = sample["results"]["server"]["S41"]
        self.assertNotIn("error", s41)
        self.assertEqual(sorted(r[0] for r in s41["rows"]), ["StateOffline", "StateRestricted", "StateSingle"])


if __name__ == "__main__":
    unittest.main()
