"""S58: server default fill factor below 100 in use or configured, or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter (0 and 100 are
full pages), the pending and note columns and the fail-closed unknown row, not SQL Server
execution. Lab proof 32 checks the reader's row against sa's own read on a real container.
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

S58 = next(c for c in SERVER_CHECKS if c["id"] == "S58")
OPT = "fill factor (%)"
RESTART = "configured value waits for a service restart (static option)"
RECONF = "configured value waits for RECONFIGURE"
NOTE_FULL = "full pages (0 or 100) in use; the configured lower default is not in use yet"
NOTE_BACK = "below 100 in use; configured back to full pages (0 or 100), not in use yet"
NOTE_LOW = ("below 100 in use: a new index created without its own FILLFACTOR leaves free space on "
            "each leaf page, so it can need more pages, reads and memory")
NOTE_NO_OPT = "unknown: no fill factor (%) value in sys.configurations"
UNKNOWN = ["unknown", "unknown", "0", "unknown", NOTE_NO_OPT]


def run(in_use=0, cfg=None, dyn=0, option=True, name=OPT):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', 8, 8, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('backup checksum default', 0, 0, 1)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)",
                        (name, in_use if cfg is None else cfg, in_use, dyn))
        return [[str(v) for v in r] for r in con.execute(S58["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S58CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S58["sql"])
        self.assertEqual(S58["severity"], "low")
        self.assertEqual(S58["area"], "Configuration")
        self.assertIn(S58["area"], AREA_RANK)
        self.assertEqual(S58["cols"], ["ff_in_use", "ff_configured", "default_value", "pending", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S58"), 1)
        self.assertNotIn("S58", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S58"], [])
        self.assertNotIn("S58", CAPPED)
        self.assertEqual(S58["unjudged"]["col"], "ff_in_use")
        self.assertEqual(S58["unjudged"]["value"], "unknown")
        self.assertTrue(S58["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S58["sql"])), {"configurations"})
        self.assertNotRegex(S58["sql"], r"SELECT\s+\*")
        self.assertNotIn("sys.indexes", S58["sql"])

    def test_full_pages_are_clean(self):
        # Microsoft: 0 and 100 are the same in all respects, so no mix of them is listed.
        for in_use, cfg in ((0, 0), (100, 100), (0, 100), (100, 0)):
            self.assertEqual(run(in_use, cfg), [], (in_use, cfg))

    def test_pending_lower_default_is_one_row(self):
        # The lab fixture: 90 configured, the default 0 still in use (static option, no restart).
        self.assertEqual(run(0, 90), [["0", "90", "0", RESTART, NOTE_FULL]])
        self.assertEqual(run(100, 80), [["100", "80", "0", RESTART, NOTE_FULL]])

    def test_low_in_use(self):
        self.assertEqual(run(80), [["80", "80", "0", "none", NOTE_LOW]])
        self.assertEqual(run(80, 70), [["80", "70", "0", RESTART, NOTE_LOW]])
        self.assertEqual(run(1), [["1", "1", "0", "none", NOTE_LOW]])
        self.assertEqual(run(99), [["99", "99", "0", "none", NOTE_LOW]])

    def test_low_in_use_configured_back(self):
        self.assertEqual(run(80, 0), [["80", "0", "0", RESTART, NOTE_BACK]])
        self.assertEqual(run(80, 100), [["80", "100", "0", RESTART, NOTE_BACK]])

    def test_pending_reads_is_dynamic(self):
        # The option is static on SQL Server; the column follows is_dynamic, not a hard-coded text.
        self.assertEqual(run(0, 90, dyn=1), [["0", "90", "0", RECONF, NOTE_FULL]])

    def test_near_name_never_matches(self):
        self.assertEqual(run(80, name="fill factor"), [UNKNOWN])
        self.assertEqual(run(80, name="fill factor (%)x"), [UNKNOWN])

    def test_missing_option_is_unknown(self):
        self.assertEqual(run(option=False), [UNKNOWN])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(option=False)), S58, "master")
        self.assertEqual(res, {"error": S58["unjudged"]["error"]})
        rows = run(0, 90)
        self.assertEqual(run_check(Conn(rows), S58, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use in (0, 1, 50, 99, 100):
            for cfg in (0, 1, 50, 99, 100):
                for r in run(in_use, cfg):
                    self.assertTrue(r[0].isdigit() and r[1].isdigit(), r)

    def test_impact_line(self):
        text = IMPACT["S58"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        # True for every row branch: pending-lower (will be), low in use (is), configured back (is).
        for phrase in ("is or will be below 100", "without their own fill factor", "may leave free space"):
            self.assertIn(phrase, text)
        for bad in ("is wasting", "will cause", "always"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S58["fix"])
        order = ["Ask the server owner why",
                 "on purpose",
                 "Per-index FILLFACTOR",
                 "is the usual tool",
                 "experienced database professional",
                 "created without its own FILLFACTOR",
                 "keeps the index's stored fill factor",
                 "neither rewrites existing pages nor changes existing indexes",
                 "sys.indexes.fill_factor",
                 "record the current value",
                 "in an agreed window",
                 "sp_configure 'fill factor', 100; RECONFIGURE;",
                 "0 and 100 are the same",
                 "server must be restarted",
                 "plan the restart with the owner",
                 "explicit ALTER INDEX ... REBUILD WITH (FILLFACTOR = n)",
                 "separate, owner-approved maintenance",
                 "This check reads sys.configurations only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        # A rebuild without FILLFACTOR keeps the stored value (ALTER INDEX), so no text may say
        # the server default applies to rebuilds.
        for text in (fix, S58["sql"], IMPACT["S58"]):
            self.assertNotRegex(text, r"(?i)created or rebuilt|rebuilt without")
        for bad in ("WITH OVERRIDE", "REBUILD ALL", "restart the service now", "DROP"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S58"') - 1500:src.index('"id": "S58"')]
        self.assertIn("configure-windows/configure-the-fill-factor-server-configuration-option", block)
        self.assertIn("indexes/specify-fill-factor-for-an-index", block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S58 |", readme)
        self.assertIn("Lab proof 32 (`lab/seed-fillfactor.sql`, `lab/assert-fillfactor.py`)", readme)
        self.assertIn("configure-the-fill-factor-server-configuration-option", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("The sample report shows the lab result: S58 lists one row (0 in use, 90 configured, waiting for a restart).", readme)
        self.assertIn("A rebuild that does not name `FILLFACTOR` keeps the index's stored fill factor", readme)
        self.assertIn("statements/alter-index-transact-sql", readme)
        self.assertNotIn("created or rebuilt without its own `FILLFACTOR`", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 62)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S58 uses only sys.configurations, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S58", f.read())

    def test_sample_has_real_s58_result(self):
        # Lab run 2026-12-06: fill factor 90 configured, 0 in use until a restart; one row.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s58 = json.load(f)["results"]["server"]["S58"]
        self.assertNotIn("error", s58)
        self.assertEqual([r[:3] for r in s58["rows"]], [["0", "90", "0"]])

    def test_compare_singleton(self):
        def res(s58):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S58"] = s58
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return [x["status"] for x in compare(before, after)["items"] if x["check"] == "S58"]
        pending = ["0", "90", "0", RESTART, NOTE_FULL]
        low = ["90", "90", "0", "none", NOTE_LOW]
        self.assertEqual(st(res({"rows": [pending]}), res({"rows": [low]})), ["changed"])
        self.assertEqual(st(res({"rows": [low]}), res({"rows": []})), ["fixed"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [pending]})), ["new"])
        self.assertEqual(st(res({"rows": [low]}), res({"error": S58["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
