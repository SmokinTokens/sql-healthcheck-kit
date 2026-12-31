"""S65: blocked process threshold on (1-4 seconds medium, 5 or more low), or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the concern,
pending and note columns and the fail-closed unknown row, not SQL Server execution. Lab proof 39
checks the reader's row against sa's own read on a real container.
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

S65 = next(c for c in SERVER_CHECKS if c["id"] == "S65")
OPT = "blocked process threshold (s)"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_OFF = "off (0) in use; the configured value is not in use yet"
NOTE_LOWV = ("on below 5 seconds: blocked process reports for tasks blocked this long; Microsoft recommends "
             "0 (off) or 5 seconds or more, as low values can greatly increase the number of reports")
NOTE_ON = ("on: blocked process reports for tasks blocked at least this long; often set on purpose so an "
           "Extended Events session, trace or alert can collect them")
NOTE_UNK = "unknown: no blocked process threshold (s) value in sys.configurations, or a value outside 0-86400"
UNKNOWN = ["unknown", "unknown", "0", "unknown", "unknown", NOTE_UNK]


def run(in_use=0, cfg=None, dyn=1, option=True, name=OPT):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', 3, 3, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('fill factor (%)', 4, 4, 0)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)",
                        (name, in_use if cfg is None else cfg, in_use, dyn))
        return [[str(v) for v in r] for r in con.execute(S65["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S65CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S65["sql"])
        self.assertEqual(S65["severity"], "medium")
        self.assertEqual(S65["area"], "Configuration")
        self.assertIn(S65["area"], AREA_RANK)
        self.assertEqual(S65["cols"], ["bpt_in_use", "bpt_configured", "default_value", "concern",
                                       "pending", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S65"), 1)
        self.assertNotIn("S65", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S65"], [])
        self.assertNotIn("S65", CAPPED)
        self.assertEqual(S65["unjudged"]["col"], "bpt_in_use")
        self.assertEqual(S65["unjudged"]["value"], "unknown")
        self.assertTrue(S65["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S65["sql"])), {"configurations"})
        self.assertNotRegex(S65["sql"], r"SELECT\s+\*")

    def test_not_a_duplicate_of_other_option_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S65":
                self.assertNotIn("blocked process threshold", c["sql"], c["id"])

    def test_default_zero_is_clean(self):
        self.assertEqual(run(0, 0), [])
        self.assertEqual(run(0, 0, dyn=0), [])

    def test_under_five_is_medium(self):
        # The lab fixture: 3 seconds in use and configured.
        self.assertEqual(run(3), [["3", "3", "0", "medium", "none", NOTE_LOWV]])
        for v in (1, 2, 4):
            self.assertEqual(run(v), [[str(v), str(v), "0", "medium", "none", NOTE_LOWV]], v)

    def test_five_or_more_is_low(self):
        for v in (5, 20, 86400):
            self.assertEqual(run(v), [[str(v), str(v), "0", "low", "none", NOTE_ON]], v)

    def test_pending_changes(self):
        # Configured 2 waiting while off: medium, because applying it would give a value under 5.
        self.assertEqual(run(0, 2), [["0", "2", "0", "medium", RECONF, NOTE_OFF]])
        self.assertEqual(run(0, 10), [["0", "10", "0", "low", RECONF, NOTE_OFF]])
        # In use 3, configured back to 0 or up to 10: still medium while 3 is in use.
        self.assertEqual(run(3, 0), [["3", "0", "0", "medium", RECONF, NOTE_LOWV]])
        self.assertEqual(run(3, 10), [["3", "10", "0", "medium", RECONF, NOTE_LOWV]])
        # In use 20, configured 0 (turning off) is low; configured 4 waiting is medium.
        self.assertEqual(run(20, 0), [["20", "0", "0", "low", RECONF, NOTE_ON]])
        self.assertEqual(run(20, 4), [["20", "4", "0", "medium", RECONF, NOTE_ON]])

    def test_pending_reads_is_dynamic(self):
        # The option is dynamic on SQL Server; the column follows is_dynamic, not a hard-coded text.
        self.assertEqual(run(0, 10, dyn=0), [["0", "10", "0", "low", RESTART, NOTE_OFF]])

    def test_boundaries(self):
        self.assertEqual(run(4)[0][3], "medium")
        self.assertEqual(run(5)[0][3], "low")
        self.assertEqual(run(86400)[0][3], "low")

    def test_out_of_range_is_unknown(self):
        for in_use, cfg in ((86401, 86401), (-1, -1), (5, 86401), (86401, 5), (0, -1)):
            self.assertEqual(run(in_use, cfg), [UNKNOWN], (in_use, cfg))

    def test_near_name_never_matches(self):
        self.assertEqual(run(3, name="blocked process threshold"), [UNKNOWN])
        self.assertEqual(run(3, name="blocked process threshold (s)x"), [UNKNOWN])

    def test_missing_option_is_unknown(self):
        self.assertEqual(run(option=False), [UNKNOWN])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(option=False)), S65, "master")
        self.assertEqual(res, {"error": S65["unjudged"]["error"]})
        rows = run(3)
        self.assertEqual(run_check(Conn(rows), S65, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use in (0, 1, 4, 5, 300, 86400):
            for cfg in (0, 1, 4, 5, 300, 86400):
                for r in run(in_use, cfg):
                    self.assertTrue(r[0].isdigit() and r[1].isdigit(), r)
                    self.assertIn(r[3], ("medium", "low"))

    def test_impact_line(self):
        text = IMPACT["S65"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        # Describes the setting, not an observed state, so it stays true for every branch: on in use,
        # pending only (off in use), under 5, 5 or more, and the unknown row (option missing or a
        # value outside 0-86400), where nothing proves reporting is on or a change waits.
        for phrase in ("can aid monitoring", "best effort", "under 5 seconds may", "confirm the setting"):
            self.assertIn(phrase, text)
        for bad in ("is causing", "always", "will flood", "is on", "has a change waiting", "is enabled",
                    "are on"):
            self.assertNotIn(bad, text)
        # The unknown branches really exist, and they are exactly the rows this wording must cover.
        self.assertEqual(run(option=False), [UNKNOWN])
        self.assertEqual(run(86401, 86401), [UNKNOWN])

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S65["fix"])
        order = ["Ask the server owner why",
                 "on purpose",
                 "Find what collects them first",
                 "blocked_process_report",
                 "Under 5 seconds (medium)",
                 "0 (off) or 5 seconds or more",
                 "5 seconds or more (low)",
                 "no change is needed if the reports are wanted",
                 "only if the owner confirms nothing uses them",
                 "best effort",
                 "record the current value",
                 "in an agreed window",
                 "sp_configure 'blocked process threshold', <seconds>; RECONFIGURE;",
                 "without a restart",
                 "This check reads sys.configurations only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "KILL", "restart the service", "DROP", "always set it to 0"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S65"') - 1800:src.index('"id": "S65"')]
        self.assertIn("configure-windows/blocked-process-threshold-server-configuration-option", block)
        self.assertIn("policy-based-management/increase-or-disable-blocked-process-threshold", block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S65 |", readme)
        self.assertIn("Lab proof 39 (`lab/seed-bpt.sql`, `lab/assert-bpt.py`)", readme)
        self.assertIn("blocked-process-threshold-server-configuration-option", readme)
        self.assertIn("increase-or-disable-blocked-process-threshold", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("The sample report shows the lab result: S65 lists one row (3 seconds in use and configured).", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 69)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S65 uses only sys.configurations, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S65", f.read())

    def test_sample_has_real_s65_result(self):
        # Lab run 2026-12-06: blocked process threshold 3 s in use and configured (medium).
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s65 = json.load(f)["results"]["server"]["S65"]
        self.assertNotIn("error", s65)
        self.assertEqual([r[:4] for r in s65["rows"]], [["3", "3", "0", "medium"]])

    def test_compare_singleton(self):
        def res(s65):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S65"] = s65
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return [x["status"] for x in compare(before, after)["items"] if x["check"] == "S65"]
        low3 = ["3", "3", "0", "medium", "none", NOTE_LOWV]
        on20 = ["20", "20", "0", "low", "none", NOTE_ON]
        self.assertEqual(st(res({"rows": [low3]}), res({"rows": [on20]})), ["changed"])
        self.assertEqual(st(res({"rows": [on20]}), res({"rows": []})), ["fixed"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [low3]})), ["new"])
        self.assertEqual(st(res({"rows": [low3]}), res({"error": S65["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
