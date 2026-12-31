"""S36: instant file initialization off or unconfirmed (sys.dm_server_services).

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.dm_server_services (attached as schema "sys") and a fake SERVERPROPERTY function.
This proves the row filter, the engine-row match and the unknown handling, not SQL
Server execution. A lab run is still needed before the sample shows S36 rows.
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

S36 = next(c for c in SERVER_CHECKS if c["id"] == "S36")
ENGINE_PID = 4242
ENGINE = "SQL Server (MSSQLSERVER)"
AGENT = "SQL Server Agent (MSSQLSERVER)"
FTS = "SQL Full-text Filter Daemon Launcher (MSSQLSERVER)"


def run(services, pid=ENGINE_PID):
    """services: (servicename, process_id, ifi) tuples. Returns the S36 rows."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("SERVERPROPERTY", 1, lambda name: pid if name == "ProcessID" else None)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.dm_server_services (servicename TEXT, process_id INTEGER, "
                    "instant_file_initialization_enabled TEXT)")
        con.executemany("INSERT INTO sys.dm_server_services VALUES (?, ?, ?)", services)
        return [list(r) for r in con.execute(S36["sql"]).fetchall()]


class S36CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S36["sql"])
        self.assertEqual(S36["severity"], "low")
        self.assertEqual(S36["area"], "Performance")
        self.assertIn(S36["area"], AREA_RANK)
        self.assertEqual(S36["cols"], ["service", "ifi_enabled", "note"])
        self.assertNotIn("S36", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}),
                         len(SERVER_CHECKS + DB_CHECKS))

    def test_enabled_is_clean(self):
        self.assertEqual(run([(ENGINE, ENGINE_PID, "Y"), (AGENT, 77, None)]), [])

    def test_off_is_one_row(self):
        rows = run([(ENGINE, ENGINE_PID, "N"), (AGENT, 77, "N"), (FTS, 78, None)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:2], [ENGINE, "N"])
        self.assertIn("writes zeros first", rows[0][2])

    def test_other_services_never_judged(self):
        # Agent and Full-text report N/NULL by design (the column is engine-only).
        self.assertEqual(run([(ENGINE, ENGINE_PID, "Y"), (AGENT, 77, "N"), (FTS, 78, None)]), [])

    def test_match_by_process_id_not_name(self):
        # A localized or named-instance service name still matches by process id.
        rows = run([("SQL Server (SALES)", ENGINE_PID, "N")])
        self.assertEqual(rows[0][:2], ["SQL Server (SALES)", "N"])
        # A second instance's engine row on the same host is not this server.
        self.assertEqual(run([(ENGINE, ENGINE_PID, "Y"), ("SQL Server (OTHER)", 999, "N")]), [])

    def test_null_value_is_unknown_not_clean(self):
        rows = run([(ENGINE, ENGINE_PID, None)])
        self.assertEqual(rows[0][:2], [ENGINE, "unknown"])
        self.assertIn("does not report a value", rows[0][2])
        self.assertIn("error log startup line", rows[0][2])

    def test_missing_engine_row_is_unknown_not_clean(self):
        for services in ([], [(AGENT, 77, "N")], [(ENGINE, 1, "Y")]):
            rows = run(services)
            self.assertEqual(len(rows), 1, services)
            self.assertEqual(rows[0][:2], ["(engine service row not found)", "unknown"])
            self.assertIn("no row for this engine process", rows[0][2])
        # SERVERPROPERTY('ProcessID') NULL: still one unknown row, never clean.
        self.assertEqual(run([(ENGINE, ENGINE_PID, "Y")], pid=None)[0][1], "unknown")

    def test_coalesce_not_isnull(self):
        # T-SQL ISNULL returns the first argument's type: nvarchar(1) would cut 'unknown' to 'u'.
        self.assertNotIn("ISNULL", S36["sql"].upper())
        self.assertEqual(S36["sql"].count("COALESCE("), 2)

    def test_reads_only_documented_sources(self):
        sql = S36["sql"]
        self.assertIn("sys.dm_server_services", sql)
        self.assertIn("SERVERPROPERTY('ProcessID')", sql)
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.dm_server_services"})

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S36["fix"])
        self.assertTrue(fix.startswith("Decide with the server owner first"))
        for phrase in ("deleted disk content is overwritten only as new data is written",
                       "Microsoft recommends it because the benefit usually outweighs that risk",
                       "restrictive permissions on detached data and backup files",
                       "Perform volume maintenance tasks", "SE_MANAGE_VOLUME_NAME",
                       "service SID", "restart the Database Engine service in an agreed window",
                       "Database Instant File Initialization: enabled",
                       "transparent data encryption (TDE) cannot use it",
                       "log growths up to 64 MB", "These steps are for Windows",
                       "does not measure growth or restore times"):
            self.assertIn(phrase, fix)
        # Owner decision and security trade-off come before the how-to and the restart.
        self.assertLess(fix.index("old data on the volume"), fix.index("If approved"))
        self.assertLess(fix.index("If approved"), fix.index("restart the Database Engine"))
        for bad in ("immediately", "restart now", "Administrators group", "always enable"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S36"]
        self.assertLessEqual(len(text), 220)
        self.assertIn("may", text)
        self.assertIn("security trade-off for the owner to decide", text)
        for over in ("data loss", "will fail", "corrupt"):
            self.assertNotIn(over, text.lower())

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S36"], [])
        self.assertNotIn("S36", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S36"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-02 01:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        off = run([(ENGINE, ENGINE_PID, "N")])[0]
        unk = run([(ENGINE, ENGINE_PID, None)])[0]
        items = [x for x in compare(res([off]), res([]))["items"] if x["check"] == "S36"]
        self.assertEqual([x["status"] for x in items], ["fixed"])  # a live setting, not history
        items = [x for x in compare(res([off]), res([unk]))["items"] if x["check"] == "S36"]
        self.assertEqual([x["status"] for x in items], ["changed"])
        # Missing engine row (placeholder name) vs a real row: one 'changed' item either
        # way, never a false 'fixed' plus 'new'.
        missing = run([])[0]
        for before, after in ((off, missing), (missing, off)):
            items = [x for x in compare(res([before]), res([after]))["items"] if x["check"] == "S36"]
            self.assertEqual([x["status"] for x in items], ["changed"], (before, after))
        # A renamed engine service with the same value is the same finding.
        renamed = run([("SQL Server (SALES)", ENGINE_PID, "N")])[0]
        items = [x for x in compare(res([off]), res([renamed]))["items"] if x["check"] == "S36"]
        self.assertEqual([x["status"] for x in items], ["changed"])

    def test_readme_and_sources_cited(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S36 |", readme)
        self.assertIn("the sample report shows S36 as unknown", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for slug in ("sys-dm-server-services-transact-sql", "database-instant-file-initialization"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_has_real_s36_result(self):
        # Lab run 2026-12-04: the reader found no engine row in sys.dm_server_services -> unknown.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s36 = sample["results"]["server"]["S36"]
        self.assertNotIn("error", s36)
        self.assertEqual([r[1] for r in s36["rows"]], ["unknown"])


if __name__ == "__main__":
    unittest.main()
