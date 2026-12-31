"""S57: more surface-area options (external scripts, Database Mail XPs, remote access, PolyBase).

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the per-row
default, concern, pending and note columns and the fail-closed unknown row, not SQL Server
execution. Lab proof 31 checks the reader's rows against sa's own read on a real container.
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

S57 = next(c for c in SERVER_CHECKS if c["id"] == "S57")
S34 = next(c for c in SERVER_CHECKS if c["id"] == "S34")
CORE = ["Database Mail XPs", "remote access"]
OPTIONAL = ["external scripts enabled", "polybase enabled"]
# Defaults as SQL Server ships them: remote access 1, the others 0.
DEFAULTS = {"Database Mail XPs": (0, 0), "remote access": (1, 1), "external scripts enabled": (0, 0),
            "polybase enabled": (0, 0)}
# is_dynamic as SQL Server reports it; the check reads the column, so the values only need to
# cover both branches (remote access is static).
DYN = {"Database Mail XPs": 1, "remote access": 0, "external scripts enabled": 1, "polybase enabled": 1}
NOTE_OFF = "off in use; configured on, not in use yet"
NOTE_EXT = ("on: callers with permission can run R, Python or other language scripts from T-SQL "
            "(sp_execute_external_script) when Machine Learning Services or Language Extensions is installed")
NOTE_MAIL = "on: Database Mail can send mail from this server; Agent alerts and job notifications often use it"
NOTE_REMOTE = ("on (the default 1): deprecated remote stored procedure calls between SQL Server instances "
               "are allowed; linked servers and log shipping status reports can need it")
NOTE_POLYBASE = "on: PolyBase can query external data sources from T-SQL"
REMOTE_DEFAULT_ROW = ["remote access", "1", "1", "1", "low", "none", NOTE_REMOTE]
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown",
           "unknown: Database Mail XPs or remote access has no sys.configurations row"]
S34_NAMES = ["xp_cmdshell", "Ole Automation Procedures", "Ad Hoc Distributed Queries", "clr enabled",
             "remote admin connections"]


def run(values=None, missing=(), extra=()):
    """values: {name: (in_use, cfg)}; others take DEFAULTS. missing: names left out."""
    values = values or {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        for name in S34_NAMES:
            con.execute("INSERT INTO sys.configurations VALUES (?, 1, 1, 1)", (name,))
        for name in CORE + OPTIONAL:
            if name in missing:
                continue
            in_use, cfg = values.get(name, DEFAULTS[name])
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (name, cfg, in_use, DYN[name]))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S57["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S57CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S57["sql"])
        self.assertEqual(S57["severity"], "low")
        self.assertEqual(S57["area"], "Security")
        self.assertIn(S57["area"], AREA_RANK)
        self.assertEqual(S57["cols"], ["option", "value_in_use", "configured", "default_value", "concern",
                                       "pending", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S57"), 1)
        self.assertNotIn("S57", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S57"], ["option"])
        self.assertNotIn("S57", CAPPED)
        self.assertEqual(S57["unjudged"]["col"], "value_in_use")
        self.assertEqual(S57["unjudged"]["value"], "unknown")
        self.assertTrue(S57["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S57["sql"])), {"configurations"})
        self.assertNotRegex(S57["sql"], r"SELECT\s+\*")

    def test_does_not_duplicate_s34(self):
        # S34 already covers these; S57 must never read or list them.
        for name in S34_NAMES:
            self.assertNotIn(f"'{name}'", S57["sql"], name)
            self.assertIn(f"'{name}'", S34["sql"], name)
        for name in CORE + OPTIONAL:
            self.assertNotIn(f"'{name}'", S34["sql"], name)
        self.assertEqual(run(), [REMOTE_DEFAULT_ROW])

    def test_defaults_list_remote_access_only(self):
        # remote access is on by default (1): listed as-is, default_value 1, nothing pending.
        self.assertEqual(run(), [REMOTE_DEFAULT_ROW])
        self.assertEqual(run(missing=OPTIONAL), [REMOTE_DEFAULT_ROW])

    def test_all_off_is_clean(self):
        self.assertEqual(run({"remote access": (0, 0)}), [])

    def test_each_option_on(self):
        rows = run({"external scripts enabled": (1, 1), "Database Mail XPs": (1, 1), "polybase enabled": (1, 1)})
        self.assertEqual(rows, [
            ["Database Mail XPs", "1", "1", "0", "low", "none", NOTE_MAIL],
            ["external scripts enabled", "1", "1", "0", "medium", "none", NOTE_EXT],
            ["polybase enabled", "1", "1", "0", "low", "none", NOTE_POLYBASE],
            REMOTE_DEFAULT_ROW])

    def test_pending_reconfigure_and_restart(self):
        # dynamic, configured on, not in use yet: listed, waits for RECONFIGURE.
        self.assertEqual(run({"Database Mail XPs": (0, 1), "remote access": (0, 0)}),
                         [["Database Mail XPs", "0", "1", "0", "low", "configured value waits for RECONFIGURE",
                           NOTE_OFF]])
        # static remote access configured off but still on: listed, waits for a restart.
        self.assertEqual(run({"remote access": (1, 0)}),
                         [["remote access", "1", "0", "1", "low",
                           "configured value waits for a service restart (static option)", NOTE_REMOTE]])
        # static remote access configured on but not in use yet (after a 0 restart).
        self.assertEqual(run({"remote access": (0, 1)}),
                         [["remote access", "0", "1", "1", "low",
                           "configured value waits for a service restart (static option)", NOTE_OFF]])
        # on now, configured back to 0 (dynamic): still listed, says what is in use.
        self.assertEqual(run({"external scripts enabled": (1, 0), "remote access": (0, 0)}),
                         [["external scripts enabled", "1", "0", "0", "medium",
                           "configured value waits for RECONFIGURE", NOTE_EXT]])

    def test_other_options_never_listed(self):
        rows = run({"remote access": (0, 0)}, extra=[("remote accessx", 1, 1, 0), ("Agent XPs", 1, 1, 1),
                                                    ("allow polybase export", 1, 1, 1),
                                                    ("polybase network encryption", 1, 1, 1)])
        self.assertEqual(rows, [])

    def test_missing_core_option_is_unknown(self):
        for name in CORE:
            rows = run(missing=[name])
            self.assertIn(UNKNOWN, rows, name)
            self.assertEqual(rows[0], UNKNOWN, name)
        self.assertEqual(run({"remote access": (0, 0)}, missing=["Database Mail XPs"]), [UNKNOWN])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(missing=["remote access"])), S57, "master")
        self.assertEqual(res, {"error": S57["unjudged"]["error"]})
        rows = run({"Database Mail XPs": (1, 1)})
        self.assertEqual(run_check(Conn(rows), S57, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        rows = run({n: (1, 1) for n in CORE + OPTIONAL})
        self.assertEqual(len(rows), 4)
        for r in rows:
            self.assertNotEqual(r[1], "unknown")
            self.assertRegex(r[1], r"^-?\d+$")

    def test_impact_line(self):
        text = IMPACT["S57"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("on or configured on", "may be intended", "check who uses each before any change"):
            self.assertIn(phrase, text)
        for bad in ("must", "insecure", "attack"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S57["fix"])
        order = ["may be on by design",
                 "do not turn one off before you know who uses it",
                 "The concern column ranks each row",
                 "sp_execute_external_script",
                 "EXECUTE ANY EXTERNAL SCRIPT",
                 "Database Mail profiles and accounts in msdb",
                 "turning it off silences them",
                 "deprecated and will be removed in a future version",
                 "sp_addlinkedserver as well as sp_addserver",
                 "leave it on while linked servers",
                 "log shipping status reports or the LSAlert job",
                 "owner review, a workload test and a service restart",
                 "sys.external_data_sources",
                 "record the current value and value in use first",
                 "in an agreed window",
                 "RECONFIGURE",
                 "Change one option at a time",
                 "for a static option such as remote access, for a service restart",
                 "it does not read who calls these features"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "restart the service now", "always", "immediately", "DROP ",
                    "move remote stored procedure calls to linked servers"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S57"') - 2500:src.index('"id": "S57"')]
        for page in ("database-engine/configure-windows/external-scripts-enabled-server-configuration-option",
                     "database-engine/configure-windows/database-mail-xps-server-configuration-option",
                     "database-engine/configure-windows/configure-the-remote-access-server-configuration-option",
                     "relational-databases/polybase/polybase-installation"):
            self.assertIn("learn.microsoft.com/sql/" + page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S57 |", readme)
        self.assertIn("Lab proof 31 (`lab/seed-dbmailxps.sql`, `lab/assert-surface2.py`)", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("never turns on `external scripts enabled` or `polybase enabled`", readme)
        self.assertIn("The sample report shows the lab result: S57 lists `Database Mail XPs` and `remote access` only.", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 61)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S57 uses only sys.configurations, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S57", f.read())

    def test_sample_has_real_s57_result(self):
        # Lab run 2026-12-06: Database Mail XPs (seeded on) and remote access (container default 1) listed.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s57 = json.load(f)["results"]["server"]["S57"]
        self.assertNotIn("error", s57)
        self.assertEqual([r[:3] for r in s57["rows"]], [["Database Mail XPs", "1", "1"], ["remote access", "1", "1"]])

    def test_compare_keys_on_option(self):
        def res(s57):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S57"] = s57
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S57")
        mail = ["Database Mail XPs", "1", "1", "0", "low", "none", NOTE_MAIL]
        mail_pending = ["Database Mail XPs", "1", "0", "0", "low", "configured value waits for RECONFIGURE",
                        NOTE_MAIL]
        self.assertEqual(st(res({"rows": [mail]}), res({"rows": [mail_pending]})), ["changed"])
        self.assertEqual(st(res({"rows": [mail, REMOTE_DEFAULT_ROW]}), res({"rows": [REMOTE_DEFAULT_ROW]})),
                         ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [mail]})), ["new"])
        self.assertEqual(st(res({"rows": [mail]}), res({"error": S57["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
