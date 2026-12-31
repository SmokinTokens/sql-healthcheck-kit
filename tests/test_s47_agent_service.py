"""S47: SQL Server Agent service not running or not set to start automatically.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.dm_server_services (attached as schema "sys") and a fake SERVERPROPERTY function.
This proves the row filter, the Agent-row match, the edition gate, the clustered
exception and the not-judged handling, not SQL Server execution.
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

S47 = next(c for c in SERVER_CHECKS if c["id"] == "S47")
ENGINE = ("SQL Server (MSSQLSERVER)", r"C:\Program Files\MSSQL\Binn\sqlservr.exe")
AGENT = ("SQL Server Agent (MSSQLSERVER)", r"C:\Program Files\MSSQL\Binn\SQLAGENT.EXE")
FTS = ("SQL Full-text Filter Daemon Launcher (MSSQLSERVER)", r"C:\Program Files\MSSQL\Binn\fdlauncher.exe")


def svc(base, status="Running", start="Automatic", clustered="N"):
    return (base[0], base[1], status, start, clustered)


def run(services, edition: "int | None" = 3):
    """services: (servicename, filename, status_desc, startup_type_desc, is_clustered)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("SERVERPROPERTY", 1, lambda n: edition if n == "EngineEdition" else None)
        con.create_function("UPPER", 1, lambda s: None if s is None else s.upper())
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.dm_server_services (servicename TEXT, filename TEXT, "
                    "status_desc TEXT, startup_type_desc TEXT, is_clustered TEXT)")
        con.executemany("INSERT INTO sys.dm_server_services VALUES (?, ?, ?, ?, ?)", services)
        return [list(r) for r in con.execute(S47["sql"]).fetchall()]


class S47CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S47["sql"])
        self.assertEqual((S47["severity"], S47["area"]), ("medium", "Recoverability"))
        self.assertIn(S47["area"], AREA_RANK)
        self.assertEqual(S47["cols"], ["service", "status", "start_mode", "note"])
        self.assertNotIn("S47", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}),
                         len(SERVER_CHECKS + DB_CHECKS))

    def test_running_automatic_is_clean(self):
        self.assertEqual(run([svc(ENGINE), svc(AGENT), svc(FTS, "Stopped", "Manual")]), [])

    def test_stopped_is_one_row(self):
        rows = run([svc(ENGINE), svc(AGENT, "Stopped", "Automatic")])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:3], [AGENT[0], "Stopped", "Automatic"])
        self.assertIn("reported state is not Running: scheduled jobs", rows[0][3])
        self.assertIn("may not run until it is", rows[0][3])

    def test_manual_but_running_is_one_row(self):
        for mode in ("Manual", "Disabled", "Other"):
            rows = run([svc(ENGINE), svc(AGENT, "Running", mode)])
            self.assertEqual(rows[0][:3], [AGENT[0], "Running", mode], mode)
            self.assertIn("running now, but start mode is not Automatic", rows[0][3])
            self.assertIn("after a restart", rows[0][3])
            self.assertNotIn("do not run", rows[0][3])

    def test_stopped_and_manual(self):
        rows = run([svc(AGENT, "Stopped", "Manual")])
        self.assertIn("reported state is not Running and start mode is not Automatic", rows[0][3])

    def test_pending_and_paused_states_flagged(self):
        for st in ("Paused", "Other (start operation pending)", "Other (stop operation pending)"):
            row = run([svc(AGENT, st, "Automatic")])[0]
            self.assertEqual(row[1], st)
            # A transition is reported as seen; no claim that it is stopped or jobs failed.
            self.assertNotIn("stopped", row[3].lower())
            self.assertNotIn("do not run", row[3])

    def test_clustered_manual_running_is_clean_but_stopped_is_not(self):
        self.assertEqual(run([svc(AGENT, "Running", "Manual", "Y")]), [])
        rows = run([svc(AGENT, "Stopped", "Manual", "Y")])
        self.assertEqual(rows[0][1], "Stopped")
        self.assertIn("reported state is not Running", rows[0][3])

    def test_named_instance_matched_by_executable(self):
        named = ("SQL Server Agent (SALES)", r"D:\SQL\Binn\sqlagent.exe")
        self.assertEqual(run([svc(named, "Stopped")])[0][0], named[0])
        localized = ("Agent SQL Server (SALES)", r"D:\SQL\Binn\SQLAGENT.EXE")
        self.assertEqual(run([svc(localized, "Stopped")])[0][0], localized[0])

    def test_other_services_never_judged(self):
        self.assertEqual(run([svc(AGENT), svc(ENGINE, "Stopped", "Manual"), svc(FTS, "Stopped", "Disabled")]), [])

    def test_missing_agent_row_is_not_judged(self):
        for services in ([], [svc(ENGINE)], [svc(ENGINE), svc(FTS)]):
            rows = run(services)
            self.assertEqual(len(rows), 1, services)
            self.assertEqual(rows[0][:3], ["(Agent service row not found)", "unknown", "unknown"])
            self.assertIn("not judged", rows[0][3])
            self.assertIn("mssql-conf", rows[0][3])

    def test_null_status_is_not_judged(self):
        rows = run([(AGENT[0], AGENT[1], None, "Automatic", "N")])
        self.assertEqual(rows[0][1], "unknown")
        self.assertIn("not judged", rows[0][3])

    def test_null_start_mode_with_running_flags_unknown_mode(self):
        rows = run([(AGENT[0], AGENT[1], "Running", None, "N")])
        self.assertEqual(rows[0][1:3], ["Running", "unknown"])

    def test_edition_gate(self):
        stopped = [svc(AGENT, "Stopped", "Manual")]
        for ed in (2, 3):
            self.assertEqual(len(run(stopped, ed)), 1, ed)
        for ed in (1, 4, 5, 6, 8, 9, 11, None):  # Express (4), Azure and others: nothing
            self.assertEqual(run(stopped, ed), [], ed)
            self.assertEqual(run([], ed), [], ed)

    def test_never_returns_path_or_account(self):
        sql = S47["sql"]
        select = sql[:sql.index("FROM")]
        self.assertNotIn("filename", select)
        self.assertNotIn("service_account", sql)
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.dm_server_services"})
        for row in run([svc(AGENT, "Stopped")]):
            self.assertFalse(any("\\" in v or ".exe" in v.lower() for v in row), row)

    def test_coalesce_not_isnull(self):
        self.assertNotIn("ISNULL", S47["sql"].upper())

    def test_unjudged_becomes_check_error(self):
        from sqlhc.runner import SEP

        class Conn:
            """Prints rows the way sqlcmd does (SEP-joined, then the row count line)."""

            def __init__(self, row):
                self.out = SEP.join(row) + "\n(1 rows affected)\n"

            def query(self, sql, db):
                return 0, self.out, ""

        missing = run([])[0]
        res = run_check(Conn(missing), S47, None)
        self.assertIn("error", res)
        self.assertIn("not judged", res["error"])
        stopped = run([svc(AGENT, "Stopped")])[0]
        res = run_check(Conn(stopped), S47, None)
        self.assertEqual(res, {"rows": [stopped]})

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S47["fix"])
        self.assertTrue(fix.startswith("Confirm with the server owner that Agent is meant to run here"))
        for phrase in ("find out why it stopped first", "SQL Server Configuration Manager",
                       "(not the Windows Services tool)", "Start Mode to Automatic",
                       "starting Agent does not restart the Database Engine",
                       "failover cluster instance, leave the start mode alone",
                       "check S24", "take any missed backups", "Auto restart SQL Server Agent",
                       "mssql-conf (sqlagent.enabled)", "also restarts the Database Engine",
                       "only in an agreed window", "does not prove that jobs ran or succeeded"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("meant to run"), fix.index("find out why"))
        self.assertLess(fix.index("find out why"), fix.index("Start Mode to Automatic"))
        for bad in ("immediately", "restart now", "net stop", "services.msc"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S47"]
        self.assertLessEqual(len(text), 220)
        self.assertIn("may not run now or after a restart", text)
        self.assertIn("not reported Running", text)
        for over in ("data loss", "will fail", "corrupt"):
            self.assertNotIn(over, text.lower())

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S47"], [])
        self.assertNotIn("S47", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S47"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 01:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        stopped = run([svc(AGENT, "Stopped")])[0]
        manual = run([svc(AGENT, "Running", "Manual")])[0]
        items = [x for x in compare(res([stopped]), res([]))["items"] if x["check"] == "S47"]
        self.assertEqual([x["status"] for x in items], ["fixed"])
        items = [x for x in compare(res([stopped]), res([manual]))["items"] if x["check"] == "S47"]
        self.assertEqual([x["status"] for x in items], ["changed"])
        # A run holding the not-judged row is unknown, never a basis for 'fixed'.
        missing = run([])[0]
        items = [x for x in compare(res([stopped]), res([missing]))["items"] if x["check"] == "S47"]
        self.assertNotIn("fixed", [x["status"] for x in items])

    def test_readme_and_sources_cited(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S47 |", readme)
        self.assertIn("The sample report shows the lab result: in the Linux container Agent is not started", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for slug in ("sys-dm-server-services-transact-sql",
                     "start-stop-pause-resume-restart-sql-server-services",
                     "sql-server-linux-setup-sql-agent"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_has_real_s47_result(self):
        # Lab run 2026-12-05 (Linux container): Agent is not started, so S47 lists it as Stopped.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s47 = json.load(f)["results"]["server"]["S47"]
        self.assertNotIn("error", s47)
        self.assertEqual([r[1] for r in s47["rows"]], ["Stopped"])


if __name__ == "__main__":
    unittest.main()
