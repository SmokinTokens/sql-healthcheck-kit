"""S61: change data capture or replication (publication, merge publication, distribution) in user databases.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.databases
and sys.master_files tables (attached as schema "sys"). This proves the row filter (system
databases, snapshots and databases that are not ONLINE skipped), the feature/log_reuse_wait/note
columns and the fail-closed unknown rows, not SQL Server execution. Lab proof 38 checks a
CDC-enabled database and a default control database on a real container; publication, merge
publication and distribution database flags are offline only.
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

S61 = next(c for c in SERVER_CHECKS if c["id"] == "S61")
CDC, PUB, MERGE, DIST = "change data capture", "publication", "merge publication", "distribution database"
NOTE_CDC = ("CDC on: the log truncation point does not advance until the capture process has read the changes "
            "marked for capture (the CDC capture job, or the Log Reader Agent when transactional replication "
            "also runs), so if that process stops, the log can keep growing; may be deliberate")
NOTE_PUB = ("transactional or snapshot publication: for transactional publications, log records marked for "
            "replication stay in the log until the Log Reader Agent has read them, so if it stops the log can "
            "keep growing; may be deliberate")
NOTE_MERGE = ("merge publication: changes are tracked in this database for merge agents; listed so the "
              "replication topology is visible; may be deliberate")
NOTE_DIST = ("distribution database: it stores replicated commands until distribution cleanup removes them, so "
             "it can keep growing if agents or cleanup jobs stop; may be deliberate")
# System databases with odd flags: they must never be listed.
SYSTEM = [("master", 1, 0, None, 1, 1, 1, 1, "NOTHING"), ("tempdb", 2, 0, None, None, None, None, None, None),
          ("model", 3, 0, None, 1, 0, 0, 0, "NOTHING"), ("msdb", 4, 0, None, 0, 1, 0, 1, "NOTHING")]


def run(dbs=(), hidden=(), system=SYSTEM):
    """dbs: (name, database_id, state, source_database_id, cdc, published, merge, distributor, wait)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, "
                    "source_database_id INTEGER, is_cdc_enabled INTEGER, is_published INTEGER, "
                    "is_merge_published INTEGER, is_distributor INTEGER, log_reuse_wait_desc TEXT)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        rows = list(system) + list(dbs)
        for r in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", r)
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S61["sql"]).fetchall()]


def db(name, dbid, cdc: "int | None" = 0, pub: "int | None" = 0, merge: "int | None" = 0,
       dist: "int | None" = 0, wait: "str | None" = "NOTHING", state: "int | None" = 0, src: "int | None" = None):
    return (name, dbid, state, src, cdc, pub, merge, dist, wait)


CDCON = ["CdcOn", CDC, "NOTHING", NOTE_CDC]
LAB = [db("CdcOn", 5, 1), db("CdcControl", 6)]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S61CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S61["sql"])
        self.assertEqual(S61["severity"], "low")
        self.assertEqual(S61["area"], "Configuration")
        self.assertIn(S61["area"], AREA_RANK)
        self.assertEqual(S61["cols"], ["database", "feature", "log_reuse_wait", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S61"), 1)
        self.assertNotIn("S61", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S61"], ["database", "feature"])
        self.assertNotIn("S61", CAPPED)
        self.assertEqual(S61["unjudged"]["col"], "feature")
        self.assertEqual(S61["unjudged"]["value"], "unknown")
        self.assertTrue(S61["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_databases_and_master_files_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S61["sql"])), {"databases", "master_files"})
        self.assertNotRegex(S61["sql"], r"SELECT\s+\*")
        # is_subscribed is documented as unused (always 0), so the check must not rely on it.
        self.assertNotIn("is_subscribed", S61["sql"])
        for bad in ("msdb", "sysjobs", "cdc.", "distribution.", "dm_"):
            self.assertNotIn(bad, S61["sql"])

    def test_lab_fixture(self):
        self.assertEqual(run(LAB), [CDCON])

    def test_defaults_are_clean(self):
        self.assertEqual(run([db("A", 5), db("B", 6), db("C", 7)]), [])
        self.assertEqual(run(), [])

    def test_each_flag_and_wait_shown(self):
        rows = run([db("Pub", 5, pub=1, wait="REPLICATION"), db("Merge", 6, merge=1, wait="LOG_BACKUP"),
                    db("distribution", 7, dist=1, wait="NOTHING"), db("Cdc", 8, 1, wait="REPLICATION")])
        self.assertEqual(rows, [["Cdc", CDC, "REPLICATION", NOTE_CDC],
                                ["Merge", MERGE, "LOG_BACKUP", NOTE_MERGE],
                                ["Pub", PUB, "REPLICATION", NOTE_PUB],
                                ["distribution", DIST, "NOTHING", NOTE_DIST]])

    def test_all_flags_on_one_database(self):
        self.assertEqual(run([db("All", 5, 1, 1, 1, 1, "REPLICATION")]),
                         [["All", CDC, "REPLICATION", NOTE_CDC], ["All", DIST, "REPLICATION", NOTE_DIST],
                          ["All", MERGE, "REPLICATION", NOTE_MERGE], ["All", PUB, "REPLICATION", NOTE_PUB]])

    def test_null_wait_is_not_recorded_not_unknown(self):
        self.assertEqual(run([db("Cdc", 5, 1, wait=None)]), [["Cdc", CDC, "(not recorded)", NOTE_CDC]])

    def test_system_databases_never_listed(self):
        self.assertEqual(run(), [])
        rows = run(system=[("master", 1, 0, None, 1, 1, 1, 1, "REPLICATION"),
                           ("tempdb", 2, 0, None, None, None, None, None, None)])
        self.assertEqual(rows, [])

    def test_snapshot_and_not_online_skipped(self):
        self.assertEqual(run([db("Snap", 5, 1, 1, 1, 1, src=9), db("Off", 6, 1, 1, 1, 1, state=6),
                              db("Rest", 7, 1, 1, 1, 1, state=1), db("NullState", 8, 1, 1, 1, 1, state=None)]),
                         [])
        # A snapshot or a non-ONLINE database with NULL flags is not a not-judged row either.
        self.assertEqual(run([db("Snap", 5, None, None, None, None, src=9),
                              db("Off", 6, None, None, None, None, state=6)]), [])

    def test_unreadable_online_flag_is_unknown(self):
        for flags in ((None, 0, 0, 0), (0, None, 0, 0), (0, 0, None, 0), (0, 0, 0, None), (2, 0, 0, 0),
                      (0, -1, 0, 0), (0, 0, 2, 0), (0, 0, 0, 3)):
            rows = run([db("Closed", 5, *flags), db("CdcOn", 6, 1)])
            self.assertEqual(rows[0][:3], ["(not readable)", "unknown", "(sys.databases)"], flags)
            self.assertTrue(rows[0][3].startswith("1 ONLINE user database(s)"), rows[0])
            self.assertIn(["CdcOn", CDC, "NOTHING", NOTE_CDC], rows)

    def test_hidden_database_is_unknown(self):
        rows = run(LAB, hidden=(40, 41))
        self.assertEqual(rows[0][:3], ["(not visible to this login)", "unknown", "(sys.databases)"])
        self.assertTrue(rows[0][3].startswith("2 database(s) have files"), rows[0])

    def test_unknown_row_becomes_check_error(self):
        for rows in (run(LAB, hidden=(40,)), run([db("Closed", 5, None, None, None, None)])):
            self.assertEqual(run_check(Conn(rows), S61, "master"), {"error": S61["unjudged"]["error"]})
        rows = run(LAB)
        self.assertEqual(run_check(Conn(rows), S61, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for flags in [(a, b, c, d) for a in (0, 1) for b in (0, 1) for c in (0, 1) for d in (0, 1)]:
            for wait in ("NOTHING", "REPLICATION", None, "unknown"):
                for r in run([db("X", 5, *flags, wait=wait)]):
                    self.assertIn(r[1], (CDC, PUB, MERGE, DIST), r)

    def test_impact_line(self):
        text = IMPACT["S61"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("marked for change data capture or replication", "often deliberately", "with its owner",
                       "capture, replication and cleanup processes"):
            self.assertIn(phrase, text)
        # Review r1: merge and snapshot replication do not hold the log like transactional
        # replication, so IMPACT must not claim log growth for every row.
        for bad in ("will", "always", "must", "log", "grow"):
            self.assertNotIn(bad, text)

    def test_cdc_note_names_the_capture_process(self):
        # Review r1: with transactional replication the Log Reader Agent replaces the capture job,
        # and enabling only the database creates no capture job.
        self.assertIn("capture process has read the changes marked for capture", NOTE_CDC)
        self.assertIn("Log Reader Agent when transactional replication", NOTE_CDC)
        self.assertNotIn("capture job stops", S61["sql"])

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S61["fix"])
        order = ["Change nothing until each listed database's owner",
                 "usually deliberate",
                 "Never disable change data capture or remove replication as routine cleanup",
                 "drops its change tables and the change data in them",
                 "breaks the subscribers",
                 "even in SIMPLE recovery",
                 "If tables are enabled for capture, confirm the applicable capture process is running",
                 "or the Log Reader Agent when transactional replication supplies capture",
                 "database-level CDC enablement alone need not create a capture job",
                 "sys.sp_cdc_help_jobs, run in that database by a db_owner member",
                 "not whether a job is running",
                 "Log Reader Agent is running",
                 "distribution cleanup job",
                 "reason recorded at the last checkpoint, not current pressure",
                 "a short REPLICATION wait is normal",
                 "restart it with the owner",
                 "D10",
                 "Never mark transactions as already replicated (sp_repldone) or switch the recovery model",
                 "S41 lists them",
                 "This check reads sys.databases and sys.master_files only",
                 "is_subscribed is not used and always returns 0"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("RECONFIGURE", "DROP ", "KILL", "SHRINK", "sp_cdc_disable_db;", "EXEC sp_repldone",
                    "SET RECOVERY SIMPLE", "kill_oldest_tran"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S61"') - 2500:src.index('"id": "S61"')]
        for page in ("system-catalog-views/sys-databases-transact-sql",
                     "track-changes/about-change-data-capture-sql-server",
                     "track-changes/change-data-capture-and-other-sql-server-features",
                     "system-stored-procedures/sys-sp-cdc-help-jobs-transact-sql",
                     "logs/the-transaction-log-sql-server"):
            self.assertIn(page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S61 |", readme)
        self.assertIn("Lab proof 38 (`lab/seed-cdc.sql`, `lab/assert-cdc.py`)", readme)
        self.assertIn("track-changes/about-change-data-capture-sql-server", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("is not used and always returns 0", readme)
        self.assertIn("merge and snapshot replication do not hold the log this way", readme)
        self.assertIn("listed for owner review and monitoring of the relevant processes | low |", readme)
        self.assertIn("the assert reports INCONCLUSIVE (exit 4, not evidence)", readme)
        self.assertIn("The sample report shows the lab result: S61 lists `CdcOn` only.", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 68)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S61 uses only sys.databases and sys.master_files, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S61", f.read())

    def test_sample_has_real_s61_result(self):
        # Lab run 2026-12-06: CdcOn listed (log_reuse_wait NOTHING); CdcControl and system databases not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s61 = json.load(f)["results"]["server"]["S61"]
        self.assertNotIn("error", s61)
        self.assertEqual([r[:3] for r in s61["rows"]], [["CdcOn", "change data capture", "NOTHING"]])

    def test_compare_keys_on_database_and_feature(self):
        def res(s61):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S61"] = s61
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": dbs, "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {} for d in dbs}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S61")
        dbs = ["X"]
        waiting = ["X", CDC, "REPLICATION", NOTE_CDC]
        clear = ["X", CDC, "NOTHING", NOTE_CDC]
        pub = ["X", PUB, "NOTHING", NOTE_PUB]
        self.assertEqual(st(res({"rows": [waiting]}), res({"rows": [clear]})), ["changed"])
        self.assertEqual(st(res({"rows": [pub, clear]}), res({"rows": [clear]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [pub]})), ["new"])
        self.assertEqual(st(res({"rows": [pub]}), res({"error": S61["unjudged"]["error"]})), ["unknown"])
        # A database the after run did not check (offline, no access) is unknown, never fixed.
        dbs = []
        self.assertEqual(st(res({"rows": [pub]}), res({"rows": []})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
