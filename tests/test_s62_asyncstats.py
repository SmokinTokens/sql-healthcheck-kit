"""S62: asynchronous statistics update (AUTO_UPDATE_STATISTICS_ASYNC) on in user databases.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.databases
and sys.master_files tables (attached as schema "sys"). This proves the row filter (system
databases, snapshots and databases that are not ONLINE skipped), the value/note columns, the
no-effect case and the fail-closed unknown rows, not SQL Server execution. Lab proof 35 checks
async ON, async ON (no effect) and a control database on a real container.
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

S62 = next(c for c in SERVER_CHECKS if c["id"] == "S62")
NOTE_AS = ("ON: queries can compile with out-of-date statistics while a background request updates them, so a "
           "plan may suit the data badly until then; may be deliberate for more predictable response times")
NOTE_AS_NOEFF = ("ON (no effect): AUTO_UPDATE_STATISTICS is OFF, so this option does nothing until that is on "
                 "(D12 lists AUTO_UPDATE_STATISTICS OFF)")
# System databases with odd values: they must never be listed (model's settings are copied to
# new databases).
SYSTEM = [("master", 1, 0, None, 0, 1), ("tempdb", 2, 0, None, 1, 1), ("model", 3, 0, None, 1, 0),
          ("msdb", 4, 0, None, 1, 1)]


def run(dbs=(), hidden=(), system=SYSTEM):
    """dbs: (name, database_id, state, source_database_id, async, auto_update)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, "
                    "source_database_id INTEGER, is_auto_update_stats_async_on INTEGER, "
                    "is_auto_update_stats_on INTEGER)")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, file_id INTEGER)")
        rows = list(system) + list(dbs)
        for r in rows:
            con.execute("INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?)", r)
        for dbid in [r[1] for r in rows] + list(hidden):
            for fid in (1, 2):
                con.execute("INSERT INTO sys.master_files VALUES (?, ?)", (dbid, fid))
        return [[str(v) for v in r] for r in con.execute(S62["sql"]).fetchall()]


def db(name, dbid, asy: "int | None" = 0, au: "int | None" = 1,
       state: "int | None" = 0, src: "int | None" = None):
    return (name, dbid, state, src, asy, au)


ASYNC = ["StatsAsync", "ON", NOTE_AS]
NOEFF = ["AsyncNoEff", "ON (no effect)", NOTE_AS_NOEFF]
LAB = [db("StatsAsync", 5, asy=1), db("AsyncNoEff", 6, asy=1, au=0), db("AsyncControl", 7)]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S62CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S62["sql"])
        self.assertEqual(S62["severity"], "low")
        self.assertEqual(S62["area"], "Configuration")
        self.assertIn(S62["area"], AREA_RANK)
        self.assertEqual(S62["cols"], ["database", "value", "note"])
        self.assertIn("AUTO_UPDATE_STATISTICS_ASYNC", S62["title"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S62"), 1)
        self.assertNotIn("S62", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S62"], ["database"])
        self.assertNotIn("S62", CAPPED)
        self.assertEqual(S62["unjudged"]["col"], "value")
        self.assertEqual(S62["unjudged"]["value"], "unknown")
        self.assertTrue(S62["unjudged"]["error"].startswith("not judged:"))

    def test_service_broker_part_is_gone(self):
        # Lead 12-06: Service Broker is on by default for new databases, so listing it was noise.
        text = " ".join([S62["sql"], S62["fix"], S62["title"], IMPACT["S62"], S62["unjudged"]["error"]]).lower()
        for gone in ("broker", "service_queues", "transmission_queue", "sqldependency"):
            self.assertNotIn(gone, text)

    def test_reads_sys_databases_and_master_files_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S62["sql"])), {"databases", "master_files"})
        self.assertNotRegex(S62["sql"], r"SELECT\s+\*")
        for bad in ("dm_db_stats", "sys.stats", "configurations"):
            self.assertNotIn(bad, S62["sql"])

    def test_lab_fixture(self):
        self.assertEqual(run(LAB), [NOEFF, ASYNC])

    def test_defaults_are_clean(self):
        self.assertEqual(run([db("A", 5), db("B", 6), db("C", 7, au=0)]), [])
        self.assertEqual(run(), [])

    def test_no_effect_only_when_auto_update_off(self):
        self.assertEqual(run([db("X", 5, asy=1, au=1)]), [["X", "ON", NOTE_AS]])
        self.assertEqual(run([db("X", 5, asy=1, au=0)]), [["X", "ON (no effect)", NOTE_AS_NOEFF]])
        # AUTO_UPDATE_STATISTICS OFF with async OFF is D12's finding, not S62's.
        self.assertEqual(run([db("X", 5, asy=0, au=0)]), [])

    def test_notes_do_not_overclaim(self):
        self.assertIn("may be deliberate", NOTE_AS)
        for bad in ("always", "every query", "defect", "unsafe", "vulnerab"):
            self.assertNotIn(bad, S62["sql"])

    def test_system_databases_never_listed(self):
        self.assertEqual(run(), [])
        rows = run(system=[("master", 1, 0, None, 1, 1), ("msdb", 4, 0, None, None, None)])
        self.assertEqual(rows, [])

    def test_snapshot_and_not_online_skipped(self):
        self.assertEqual(run([db("Snap", 5, 1, src=9), db("Off", 6, 1, state=6),
                              db("Rest", 7, 1, state=1), db("NullState", 8, 1, state=None)]), [])
        self.assertEqual(run([db("Snap", 5, None, None, src=9),
                              db("Off", 6, None, None, state=6)]), [])

    def test_unreadable_online_value_is_unknown(self):
        for asy, au in ((None, 1), (0, None), (2, 1), (0, 2), (-1, 1), (1, -1)):
            rows = run([db("Closed", 5, asy, au), db("StatsAsync", 6, 1)])
            self.assertEqual(rows[0][:2], ["(not readable)", "unknown"], (asy, au))
            self.assertTrue(rows[0][2].startswith("1 ONLINE user database(s)"), rows[0])
            self.assertIn(ASYNC, rows)

    def test_hidden_database_is_unknown(self):
        rows = run(LAB, hidden=(40, 41))
        self.assertEqual(rows[0][:2], ["(not visible to this login)", "unknown"])
        self.assertTrue(rows[0][2].startswith("2 database(s) have files"), rows[0])

    def test_unknown_row_becomes_check_error(self):
        for rows in (run(LAB, hidden=(40,)), run([db("Closed", 5, None, None)])):
            self.assertEqual(run_check(Conn(rows), S62, "master"), {"error": S62["unjudged"]["error"]})
        rows = run(LAB)
        self.assertEqual(run_check(Conn(rows), S62, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for asy in (0, 1):
            for au in (0, 1):
                for r in run([db("X", 5, asy, au)]):
                    self.assertIn(r[1], ("ON", "ON (no effect)"), r)

    def test_impact_line(self):
        text = IMPACT["S62"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        # True for every row type, including ON (no effect) and the unknown sentinel, so it
        # describes the setting ("can"), never "is on".
        for phrase in ("async statistics setting", "can let", "no effect while AUTO_UPDATE_STATISTICS is OFF",
                       "may be deliberate", "with its owner"):
            self.assertIn(phrase, text)
        for bad in ("will", "always", "must", " is on "):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S62["fix"])
        order = ["Change nothing until each listed database's owner",
                 "often deliberate",
                 "Never turn it off as routine cleanup",
                 "compile with the existing statistics even when they are out of date",
                 "more predictable response times",
                 "update statistics after large data changes before changing the option",
                 "set it OFF before putting a database in SINGLE_USER mode",
                 "ASYNC_STATS_UPDATE_WAIT_AT_LOW_PRIORITY",
                 "An ON (no effect) row means AUTO_UPDATE_STATISTICS is OFF",
                 "Record the current value",
                 "agreed window",
                 "S41 lists them",
                 "This check reads sys.databases and sys.master_files only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("RECONFIGURE", "DROP", "KILL", "= OFF;", "restart the service"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S62"') - 2500:src.index('"id": "S62"')]
        for page in ("relational-databases/statistics/statistics",
                     "statements/alter-database-transact-sql-set-options",
                     "system-catalog-views/sys-databases-transact-sql"):
            self.assertIn(page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S62 | User databases with `AUTO_UPDATE_STATISTICS_ASYNC` ON", readme)
        self.assertIn("Lab proof 35 (`lab/seed-asyncstats.sql`, `lab/assert-asyncstats.py`)", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("The sample report shows the lab result: S62 lists `AsyncNoEff` and `StatsAsync` only.", readme)
        s62 = readme[readme.index("S62 (low) reads"):readme.index("The sample report shows the lab result: S62")]
        self.assertNotIn("broker", s62.lower())
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 65)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S62 uses only sys.databases and sys.master_files, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S62", f.read())

    def test_sample_has_real_s62_result(self):
        # Lab run 2026-12-06: the two seeded async-statistics databases listed; the control is not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s62 = json.load(f)["results"]["server"]["S62"]
        self.assertNotIn("error", s62)
        self.assertEqual([r[:2] for r in s62["rows"]], [["AsyncNoEff", "ON (no effect)"], ["StatsAsync", "ON"]])

    def test_compare_keys_on_database(self):
        def res(s62):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S62"] = s62
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": dbs, "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {} for d in dbs}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S62")
        dbs = ["X", "Y"]
        on = ["X", "ON", NOTE_AS]
        noeff = ["X", "ON (no effect)", NOTE_AS_NOEFF]
        other = ["Y", "ON", NOTE_AS]
        self.assertEqual(st(res({"rows": [on]}), res({"rows": [noeff]})), ["changed"])
        self.assertEqual(st(res({"rows": [on, other]}), res({"rows": [on]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [on]})), ["new"])
        self.assertEqual(st(res({"rows": [on]}), res({"error": S62["unjudged"]["error"]})), ["unknown"])
        dbs = []
        self.assertEqual(st(res({"rows": [on]}), res({"rows": []})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
