"""S63: AUTO_CREATE_STATISTICS OFF or RECURSIVE_TRIGGERS ON in user databases.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.databases
and sys.master_files tables (attached as schema "sys"). This proves the row filter (system
databases, snapshots and databases that are not ONLINE skipped), the setting/value/concern/note
columns, that defaults are never listed and the fail-closed unknown rows, not SQL Server
execution. Lab proof 36 checks auto create statistics OFF, recursive triggers ON and a control
database on a real container.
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

S63 = next(c for c in SERVER_CHECKS if c["id"] == "S63")
NOTE_ACS = ("OFF: the optimizer does not create the single-column statistics it would use at compile time, "
            "so estimates and query plans can be poor; the default is ON")
NOTE_RT = ("ON: an AFTER trigger can fire itself again through its own changes while the server nested "
           "triggers option allows nesting (up to 32 levels); the default is OFF; may be deliberate")
# System databases with odd values: they must never be listed.
SYSTEM = [("master", 1, 0, None, 0, 1), ("tempdb", 2, 0, None, 0, 1), ("model", 3, 0, None, 0, 1),
          ("msdb", 4, 0, None, 1, 1)]


def run(dbs=(), hidden=(), system=SYSTEM):
    """dbs: (name, database_id, state, source_database_id, auto_create, recursive)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, "
                    "source_database_id INTEGER, is_auto_create_stats_on INTEGER, "
                    "is_recursive_triggers_on INTEGER)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        rows = list(system) + list(dbs)
        for r in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?)", r)
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S63["sql"]).fetchall()]


def db(name, dbid, acs: "int | None" = 1, rt: "int | None" = 0,
       state: "int | None" = 0, src: "int | None" = None):
    return (name, dbid, state, src, acs, rt)


ACS = ["NoAutoCreate", "auto create statistics", "OFF", "medium", NOTE_ACS]
RT = ["RecTrig", "recursive triggers", "ON", "low", NOTE_RT]
LAB = [db("NoAutoCreate", 5, acs=0), db("RecTrig", 6, rt=1), db("AcsControl", 7)]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S63CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S63["sql"])
        self.assertEqual(S63["severity"], "medium")
        self.assertEqual(S63["area"], "Configuration")
        self.assertIn(S63["area"], AREA_RANK)
        self.assertEqual(S63["cols"], ["database", "setting", "value", "concern", "note"])
        self.assertIn("AUTO_CREATE_STATISTICS", S63["title"])
        self.assertIn("RECURSIVE_TRIGGERS", S63["title"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S63"), 1)
        self.assertNotIn("S63", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S63"], ["database", "setting"])
        self.assertNotIn("S63", CAPPED)
        self.assertEqual(S63["unjudged"]["col"], "concern")
        self.assertEqual(S63["unjudged"]["value"], "unknown")
        self.assertTrue(S63["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_databases_and_master_files_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S63["sql"])), {"databases", "master_files"})
        self.assertNotRegex(S63["sql"], r"SELECT\s+\*")
        for bad in ("sys.stats", "sys.triggers", "configurations", "dm_db_stats"):
            self.assertNotIn(bad, S63["sql"])

    def test_no_ansi_options(self):
        # Lead brief: no database-level ANSI_* options (noise).
        self.assertNotIn("ansi", S63["sql"].lower())

    def test_lab_fixture(self):
        self.assertEqual(run(LAB), [ACS, RT])

    def test_defaults_are_clean(self):
        self.assertEqual(run([db("A", 5), db("B", 6), db("C", 7)]), [])
        self.assertEqual(run(), [])

    def test_both_settings_on_one_database(self):
        rows = run([db("Both", 5, acs=0, rt=1)])
        self.assertEqual([r[:4] for r in rows], [["Both", "auto create statistics", "OFF", "medium"],
                                                 ["Both", "recursive triggers", "ON", "low"]])

    def test_notes_do_not_overclaim(self):
        self.assertIn("may be deliberate", NOTE_RT)
        self.assertIn("can be poor", NOTE_ACS)
        for bad in ("always", "every query", "defect", "unsafe", "vulnerab", "infinite"):
            self.assertNotIn(bad, S63["sql"])

    def test_system_databases_never_listed(self):
        self.assertEqual(run(), [])
        rows = run(system=[("master", 1, 0, None, 0, 1), ("msdb", 4, 0, None, None, None)])
        self.assertEqual(rows, [])

    def test_snapshot_and_not_online_skipped(self):
        self.assertEqual(run([db("Snap", 5, 0, 1, src=9), db("Off", 6, 0, 1, state=6),
                              db("Rest", 7, 0, 1, state=1), db("NullState", 8, 0, 1, state=None)]), [])
        self.assertEqual(run([db("Snap", 5, None, None, src=9),
                              db("Off", 6, None, None, state=6)]), [])

    def test_unreadable_online_value_is_unknown(self):
        for acs, rt in ((None, 0), (1, None), (2, 0), (1, 2), (-1, 0), (1, -1)):
            rows = run([db("Closed", 5, acs, rt), db("RecTrig", 6, rt=1)])
            self.assertEqual(rows[0][:4], ["(not readable)", "(sys.databases)", "unknown", "unknown"], (acs, rt))
            self.assertTrue(rows[0][4].startswith("1 ONLINE user database(s)"), rows[0])
            self.assertIn(RT, rows)

    def test_hidden_database_is_unknown(self):
        rows = run(LAB, hidden=(40, 41))
        self.assertEqual(rows[0][:4], ["(not visible to this login)", "(sys.databases)", "unknown", "unknown"])
        self.assertTrue(rows[0][4].startswith("2 database(s) have files"), rows[0])

    def test_unknown_row_becomes_check_error(self):
        for rows in (run(LAB, hidden=(40,)), run([db("Closed", 5, None, None)])):
            self.assertEqual(run_check(Conn(rows), S63, "master"), {"error": S63["unjudged"]["error"]})
        rows = run(LAB)
        self.assertEqual(run_check(Conn(rows), S63, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for acs in (0, 1):
            for rt in (0, 1):
                for r in run([db("X", 5, acs, rt)]):
                    self.assertIn(r[3], ("medium", "low"), r)

    def test_impact_line(self):
        text = IMPACT["S63"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("automatic statistics creation", "can give poor query plans", "recursive triggers",
                       "may be deliberate", "with its owner"):
            self.assertIn(phrase, text)
        for bad in ("will", "always", "must", " is off", " is on "):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S63["fix"])
        order = ["Change nothing until each listed database's owner",
                 "Record the current value first",
                 "AUTO_CREATE_STATISTICS OFF (medium)",
                 "recommends the default ON for most databases",
                 "suboptimal query plans and degraded query performance",
                 "manage statistics themselves",
                 "agreed window",
                 "RECURSIVE_TRIGGERS ON (low)",
                 "some designs rely on",
                 "Never turn it off as routine cleanup",
                 "review each AFTER trigger",
                 "prevents only direct recursion of AFTER triggers",
                 "nested triggers option set to 0",
                 "separate instance-wide change",
                 "S41 lists them",
                 "This check reads sys.databases and sys.master_files only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("RECONFIGURE", "DROP", "KILL", "DISABLE TRIGGER", "restart the service", "sp_configure"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S63"') - 2500:src.index('"id": "S63"')]
        for page in ("statements/alter-database-transact-sql-set-options",
                     "relational-databases/statistics/statistics",
                     "triggers/create-nested-triggers",
                     "system-catalog-views/sys-databases-transact-sql"):
            self.assertIn(page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S63 | User databases with `AUTO_CREATE_STATISTICS` OFF (medium concern) or "
                      "`RECURSIVE_TRIGGERS` ON (low concern)", readme)
        self.assertIn("Lab proof 36 (`lab/seed-autostats.sql`, `lab/assert-autostats.py`)", readme)
        s63 = readme[readme.index("S63 (medium) reads"):readme.index("S64 (medium) reads")]
        self.assertIn("(which the reader already reads; no new grant)", s63)
        self.assertIn("The sample report shows the lab result: S63 lists `NoAutoCreate` and `RecTrig` only.", s63)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 66)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S63 uses only sys.databases and sys.master_files, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S63", f.read())

    def test_sample_has_real_s63_result(self):
        # Lab run 2026-12-06: the two seeded databases listed; AcsControl and system databases not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s63 = json.load(f)["results"]["server"]["S63"]
        self.assertNotIn("error", s63)
        self.assertEqual([r[:3] for r in s63["rows"]], [["NoAutoCreate", "auto create statistics", "OFF"],
                                                        ["RecTrig", "recursive triggers", "ON"]])

    def test_compare_keys_on_database_and_setting(self):
        def res(s63):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S63"] = s63
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": dbs, "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {} for d in dbs}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S63")
        dbs = ["X", "Y"]
        acs = ["X", "auto create statistics", "OFF", "medium", NOTE_ACS]
        rt = ["X", "recursive triggers", "ON", "low", NOTE_RT]
        acs_changed = ["X", "auto create statistics", "OFF", "medium", NOTE_ACS + " (edited)"]
        self.assertEqual(st(res({"rows": [acs, rt]}), res({"rows": [acs]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": [acs]}), res({"rows": [acs_changed]})), ["changed"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [rt]})), ["new"])
        self.assertEqual(st(res({"rows": [acs]}), res({"error": S63["unjudged"]["error"]})), ["unknown"])
        dbs = []
        self.assertEqual(st(res({"rows": [acs]}), res({"rows": []})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
