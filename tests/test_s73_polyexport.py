"""S73: allow polybase export on (data can be written out of the server), or legacy hadoop connectivity set.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake sys.configurations table
(attached as schema "sys"). This proves the row filter, the range read from each row's own minimum and
maximum, the concern, pending and note columns and the fail-closed unknown row, not SQL Server execution.
Lab proof 47 checks the reader's rows against sa's own read on a real container.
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

S73 = next(c for c in SERVER_CHECKS if c["id"] == "S73")
EXPORT, HADOOP = "allow polybase export", "hadoop connectivity"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_EXPORT_OFF = "off (0) in use; configured on, not in use yet"
NOTE_EXPORT_ON = ("on: PolyBase export is allowed, a path for data to leave this server; on SQL Server 2022 and "
                  "later, CREATE EXTERNAL TABLE AS SELECT (CETAS) can write query results to CSV or Parquet files "
                  "at an external data source, and on SQL Server 2019 and earlier, data can be exported to Hadoop "
                  "or Azure Blob Storage through external tables; callers also need the documented CETAS "
                  "permissions; may be deliberate")
NOTE_HADOOP_OFF = "off (0) in use; a configured value is not in use yet"


def note_hadoop(n):
    return ("hadoop connectivity " + str(n) + " in use (default 0): the value selects which Hadoop or Azure Blob "
            "Storage data source types PolyBase may connect to, so a Hadoop-type external data source was likely "
            "set up; Microsoft says Hadoop is no longer supported in PolyBase from SQL Server 2022, and that a "
            "change needs RECONFIGURE and then a SQL Server service restart before the run value is accurate; "
            "may be deliberate")


NOTE_UNK = ("unknown: allow polybase export has no single sys.configurations row, or hadoop connectivity has more "
            "than one, or a value is outside the minimum and maximum on its own row, or no is_dynamic 0 or 1")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", NOTE_UNK]
# Ranges as the Learn server configuration options table gives them; the check reads them from the row.
# Learn's sp_configure page also lists value 8 (SQL Server 2019 CU11+), so a build's row may say 8.
EXPORT_RANGE, HADOOP_RANGE = (0, 1), (0, 7)


def run(export=(0, 0), hadoop=(0, 0), export_dyn=1, hadoop_dyn=0, export_range=EXPORT_RANGE,
        hadoop_range=HADOOP_RANGE, skip=(), extra=()):
    """Each option is (value_in_use, value). skip leaves an option out; extra adds raw rows
    (name, value, value_in_use, is_dynamic, minimum, maximum)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)")
        # Neighbouring options other checks own (S57's polybase enabled); S73 must never read them.
        con.execute("INSERT INTO sys.configurations VALUES ('polybase enabled', 1, 1, 0, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('polybase network encryption', 0, 0, 1, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('external scripts enabled', 1, 1, 1, 0, 1)")
        for name, (iu, cfg), dyn, (lo, hi) in ((EXPORT, export, export_dyn, export_range),
                                               (HADOOP, hadoop, hadoop_dyn, hadoop_range)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", (name, cfg, iu, dyn, lo, hi))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", row)
        rows = [[str(v) for v in r] for r in con.execute(S73["sql"]).fetchall()]
    return sorted(rows, key=lambda r: r[0].lower())


def erow(iu, cfg, pending, note):
    return [EXPORT, str(iu), str(cfg), "0", "medium", pending, note]


def hrow(iu, cfg, pending, note):
    return [HADOOP, str(iu), str(cfg), "0", "low", pending, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        # SQL Server 2022 and later may have no hadoop connectivity row: optional, so nothing listed.
        self.assertEqual(run(skip=(HADOOP,)), [])
        # A lookalike name is not the option.
        self.assertEqual(run(extra=[("allow polybase export ", 1, 1, 1, 0, 1)]), [])
        self.assertEqual(run(extra=[("hadoop", 7, 7, 0, 0, 7)]), [])

    def test_polybase_enabled_is_not_read(self):
        # S57 owns polybase enabled: on in the fake table, never listed by S73.
        self.assertEqual(run(export=(1, 1)), [erow(1, 1, "none", NOTE_EXPORT_ON)])

    def test_lab_fixture(self):
        # Lab proof 47: allow polybase export 1, hadoop connectivity 0 (or absent).
        self.assertEqual(run(export=(1, 1)), [erow(1, 1, "none", NOTE_EXPORT_ON)])
        self.assertEqual(run(export=(1, 1), skip=(HADOOP,)), [erow(1, 1, "none", NOTE_EXPORT_ON)])

    def test_hadoop_values(self):
        for n in (1, 4, 7):
            self.assertEqual(run(hadoop=(n, n)), [hrow(n, n, "none", note_hadoop(n))], n)
        # A build whose row allows 8 (SQL Server 2019 CU11+) lists 8; the range comes from the row.
        self.assertEqual(run(hadoop=(8, 8), hadoop_range=(0, 8)), [hrow(8, 8, "none", note_hadoop(8))])
        self.assertEqual(run(hadoop=(8, 8)), [UNKNOWN])

    def test_both_listed_in_order(self):
        rows = run(export=(1, 1), hadoop=(7, 7))
        self.assertEqual(rows, [erow(1, 1, "none", NOTE_EXPORT_ON), hrow(7, 7, "none", note_hadoop(7))])

    def test_pending_both_ways(self):
        self.assertEqual(run(export=(0, 1)), [erow(0, 1, RECONF, NOTE_EXPORT_OFF)])
        self.assertEqual(run(export=(1, 0)), [erow(1, 0, RECONF, NOTE_EXPORT_ON)])
        self.assertEqual(run(export=(0, 1), export_dyn=0), [erow(0, 1, RESTART, NOTE_EXPORT_OFF)])
        # hadoop connectivity: Learn says a change needs a restart; the column follows is_dynamic.
        self.assertEqual(run(hadoop=(0, 7)), [hrow(0, 7, RESTART, NOTE_HADOOP_OFF)])
        self.assertEqual(run(hadoop=(7, 0)), [hrow(7, 0, RESTART, note_hadoop(7))])
        self.assertEqual(run(hadoop=(0, 7), hadoop_dyn=1), [hrow(0, 7, RECONF, NOTE_HADOOP_OFF)])

    def test_range_comes_from_the_row(self):
        self.assertEqual(run(export=(2, 2)), [UNKNOWN])
        self.assertEqual(run(export=(2, 2), export_range=(0, 2)), [erow(2, 2, "none", NOTE_EXPORT_ON)])
        self.assertEqual(run(hadoop=(-1, -1)), [UNKNOWN])
        self.assertEqual(run(export=(1, 1), export_range=(None, 1)), [UNKNOWN])
        self.assertEqual(run(export=(1, 1), export_range=(0, None)), [UNKNOWN])
        self.assertEqual(run(hadoop=(7, 7), hadoop_range=(0, None)), [UNKNOWN])
        # An out-of-range hadoop row with an in-range export row: the export row is still listed.
        self.assertEqual(run(export=(1, 1), hadoop=(9, 9)), [UNKNOWN, erow(1, 1, "none", NOTE_EXPORT_ON)])

    def test_unknown_when_is_dynamic_null_or_odd(self):
        for dyn in (None, 2, -1):
            self.assertEqual(run(export_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(hadoop_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(export=(0, 1), export_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(export=(1, 1), hadoop_dyn=dyn), [UNKNOWN, erow(1, 1, "none", NOTE_EXPORT_ON)],
                             dyn)
        for kw in ({"export_dyn": None}, {"hadoop_dyn": None}):
            res = run_check(Conn(run(**kw)), S73, "master")
            self.assertEqual(res, {"error": S73["unjudged"]["error"]}, kw)

    def test_unknown_when_export_missing(self):
        self.assertEqual(run(skip=(EXPORT,)), [UNKNOWN])
        self.assertEqual(run(skip=(EXPORT, HADOOP)), [UNKNOWN])
        self.assertEqual(run(skip=(EXPORT,), hadoop=(7, 7)), [UNKNOWN, hrow(7, 7, "none", note_hadoop(7))])

    def test_unknown_when_duplicate_or_null(self):
        # A valid row plus an out-of-range, NULL or second valid duplicate must not pass clean.
        for extra in ([(EXPORT, 2, 2, 1, 0, 1)], [(EXPORT, None, None, 1, 0, 1)], [(EXPORT, 0, 0, 1, 0, 1)],
                      [(HADOOP, 9, 9, 0, 0, 7)], [(HADOOP, None, None, 0, 0, 7)], [(HADOOP, 0, 0, 0, 0, 7)]):
            self.assertIn(UNKNOWN, run(extra=extra), extra)
        # The only hadoop row NULL (no valid one): not judged.
        self.assertEqual(run(skip=(HADOOP,), extra=[(HADOOP, None, None, 0, 0, 7)]), [UNKNOWN])
        self.assertEqual(run(skip=(EXPORT,), extra=[(EXPORT, None, None, 1, 0, 1)]), [UNKNOWN])

    def test_run_check_turns_unknown_into_not_judged(self):
        res = run_check(Conn(run(skip=(EXPORT,))), S73, "master")
        self.assertEqual(res, {"error": S73["unjudged"]["error"]})
        res = run_check(Conn(run(export=(1, 1))), S73, "master")
        self.assertNotIn("error", res)
        self.assertEqual(len(res["rows"]), 1)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(S73["cols"], ["option", "value_in_use", "configured", "default_value", "concern",
                                       "pending", "note"])
        self.assertEqual(S73["severity"], "medium")
        self.assertEqual(S73["area"], "Security")
        self.assertIn(S73["area"], AREA_RANK)
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S72") + 1], "S73")
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        guard(S73["sql"])

    def test_reads_only_configurations(self):
        sources = set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S73["sql"]))
        self.assertEqual(sources, {"sys.configurations"})
        # Notes mention RECONFIGURE in text; check the SQL with every string literal blanked.
        code = re.sub(r"'[^']*'", "''", S73["sql"])
        for word in ("sp_configure", "RECONFIGURE", "EXEC", "INSERT", "ALTER", "dm_", "external_"):
            self.assertNotIn(word, code)
        for bound in re.findall(r"BETWEEN (\S+) AND (\S+)", S73["sql"]):
            self.assertTrue(all("lo" in b or "hi" in b or "minimum" in b or "maximum" in b for b in bound), bound)

    def test_options_not_repeated_from_other_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S73":
                for name in ("allow polybase export", "hadoop connectivity"):
                    self.assertNotIn(name, c["sql"], c["id"])
        self.assertNotIn("polybase enabled", S73["sql"])
        self.assertNotIn("polybase network encryption", S73["sql"])

    def test_compare_key_and_impact(self):
        self.assertEqual(KEY_COLS["S73"], ["option"])
        self.assertNotIn("S73", CAPPED)
        text = IMPACT["S73"]
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 220)
        self.assertIn("check each with its owner", text)
        # IMPACT describes the settings, so it stays true for pending, in-use and unknown rows.
        for word in ("is on", "was exported", "leaked", "breach"):
            self.assertNotIn(word, text, word)

    def test_compare_change_is_changed(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S73"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-07 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(res(before), res(after))["items"] if x["check"] == "S73")
        pend = erow(0, 1, RECONF, NOTE_EXPORT_OFF)
        done = erow(1, 1, "none", NOTE_EXPORT_ON)
        h = hrow(7, 7, "none", note_hadoop(7))
        self.assertEqual(st([pend], [done]), ["changed"])
        self.assertEqual(st([pend, h], [done]), ["changed", "fixed"])
        self.assertEqual(st([], [h]), ["new"])

    def test_fix_is_conservative(self):
        fix = re.sub(r"\s+", " ", S73["fix"])
        for phrase in ("ask the server owner why", "do not turn one off only because it is listed",
                       "path for data to leave this server", "sys.external_data_sources",
                       "sys.external_tables", "ADMINISTER BULK OPERATIONS", "ALTER ANY EXTERNAL DATA SOURCE",
                       "agree that with their owners first", "Hadoop is no longer supported in PolyBase from SQL "
                       "Server 2022", "TYPE = HADOOP", "service restart", "started again by hand",
                       "record the current value and value in use first", "agreed window",
                       "change one option at a time", "S57 lists polybase enabled"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner why"), fix.index("sp_configure '<option>'"))
        self.assertLess(fix.index("record the current value and value in use first"),
                        fix.index("sp_configure '<option>'"))
        for bad in ("WITH OVERRIDE", "SHUTDOWN", "restart now", "immediately", "DROP ", "Remove ",
                    "polybase enabled', 0"):
            self.assertNotIn(bad, fix, bad)

    def test_readme(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S73 | `allow polybase export` on", readme)
        for phrase in ("S73 (medium) reads the server options", "Lab proof 47", "lab/seed-polyexport.sql",
                       "lab/assert-polyexport.py", f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks",
                       "stored as a check error (not judged)", "The sample report shows the lab result: S73 lists"):
            self.assertIn(phrase, readme, phrase)

    def test_sample_has_real_s73_result(self):
        # Lab run 2026-12-07 (proof 47): allow polybase export 1; hadoop connectivity 0, not listed.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s73 = json.load(f)["results"]["server"]["S73"]
        self.assertNotIn("error", s73)
        self.assertEqual([(r[0], r[1], r[2]) for r in s73["rows"]], [('allow polybase export', '1', '1')])

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("S73", text)
        self.assertNotIn("polybase", text.lower())
        self.assertNotIn("hadoop", text.lower())


if __name__ == "__main__":
    unittest.main()
