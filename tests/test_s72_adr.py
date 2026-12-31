"""S72: ADR Cleaner Thread Count not 1, or ADR Preallocation Factor not 4, or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.configurations and
sys.databases tables (attached as schema "sys"). This proves the row filter, the range read from each
row's own minimum and maximum, the pending, adr_databases and note columns and the fail-closed unknown
row, not SQL Server execution. Lab proof 46 checks the reader's rows against sa's own read on a real
container.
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

S72 = next(c for c in SERVER_CHECKS if c["id"] == "S72")
CLEANER, PREALLOC = "ADR Cleaner Thread Count", "ADR Preallocation Factor"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_CLEANER_DEFAULT = "default 1 in use; the configured value is not in use yet"
NOTE_PREALLOC_DEFAULT = "default 4 in use; the configured value is not in use yet"
NOTE_PREALLOC_ZERO = ("ADR preallocation factor 0 in use; Microsoft documents 0 as a known issue on SQL Server 2019 "
                      "CU12 and earlier and recommends the designed default 4; matters only for databases with "
                      "accelerated database recovery on (adr_databases); may be deliberate")


def note_cleaner(n):
    return ("the ADR cleaner may use up to " + str(n) + " threads (default 1; never more than the logical CPUs) to "
            "remove page versions that are no longer needed from the persistent version store; more threads can "
            "clean faster but use more CPU; the setting is used from SQL Server 2022 and in Azure SQL Managed "
            "Instance, so on SQL Server 2019 cleanup stays single-threaded whatever the value; Microsoft advises "
            "small steps, and only after checking that cleanup is "
            "not slowed or blocked by the workload; matters only for databases with accelerated database recovery "
            "on (adr_databases); may be deliberate")


def note_prealloc(n):
    if n == 0:
        return NOTE_PREALLOC_ZERO
    if n < 4:
        return ("ADR preallocation factor " + str(n) + " in use, below the default 4: the background thread "
                "preallocates fewer persistent version store pages at a time (commonly " + str(n) + " chunks of "
                "512 pages), so user DML may allocate more of those pages itself, which can slow it; matters only "
                "for databases with accelerated database recovery on (adr_databases); may be deliberate")
    return ("ADR preallocation factor " + str(n) + " in use, above the default 4: the background thread "
            "preallocates more persistent version store pages at a time (commonly " + str(n) + " chunks of 512 "
            "pages); Microsoft warns that a value set too high can contend with other allocations and reduce "
            "overall performance; matters only for databases with accelerated database recovery on "
            "(adr_databases); may be deliberate")


NOTE_UNK = ("unknown: ADR Cleaner Thread Count or ADR Preallocation Factor has no single sys.configurations row, or "
            "a value outside the minimum and maximum on its own row, or no is_dynamic 0 or 1")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", NOTE_UNK]
# Ranges as the Learn server configuration options table gives them; the check reads them from the row.
CLEANER_RANGE, PREALLOC_RANGE = (1, 32767), (0, 32767)


def run(cleaner=(1, 1), prealloc=(4, 4), cleaner_dyn=1, prealloc_dyn=1, cleaner_range=CLEANER_RANGE,
        prealloc_range=PREALLOC_RANGE, adr=(), skip=(), extra=()):
    """Each option is (value_in_use, value). adr lists is_accelerated_database_recovery_on values of
    extra databases; skip leaves an option out; extra adds raw rows
    (name, value, value_in_use, is_dynamic, minimum, maximum)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("SERVERPROPERTY", 1, lambda name: "16" if name == "ProductMajorVersion" else None)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)")
        con.execute("CREATE TABLE sys.databases (name TEXT, is_accelerated_database_recovery_on INTEGER)")
        for db in ("master", "tempdb", "model", "msdb"):
            con.execute("INSERT INTO sys.databases VALUES (?, 0)", (db,))
        for i, flag in enumerate(adr):
            con.execute("INSERT INTO sys.databases VALUES (?, ?)", ("Db%d" % i, flag))
        # Neighbouring options other checks own (and the ADR retry timeout); S72 must never read them.
        con.execute("INSERT INTO sys.configurations VALUES ('ADR cleaner retry timeout (min)', 15, 15, 1, 0, 32767)")
        con.execute("INSERT INTO sys.configurations VALUES ('PH timeout (s)', 120, 120, 1, 1, 3600)")
        con.execute("INSERT INTO sys.configurations VALUES ('max worker threads', 512, 512, 0, 128, 65535)")
        for name, (iu, cfg), dyn, (lo, hi) in ((CLEANER, cleaner, cleaner_dyn, cleaner_range),
                                               (PREALLOC, prealloc, prealloc_dyn, prealloc_range)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", (name, cfg, iu, dyn, lo, hi))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", row)
        rows = [[str(v) for v in r] for r in con.execute(S72["sql"]).fetchall()]
    return sorted(rows, key=lambda r: r[0].lower())


def crow(iu, cfg, pending, note, n="0"):
    return [CLEANER, str(iu), str(cfg), "1", pending, n, note]


def prow(iu, cfg, pending, note, n="0"):
    return [PREALLOC, str(iu), str(cfg), "4", pending, n, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        self.assertEqual(run(adr=(1, 1, 0)), [])
        # A lookalike name is not the option.
        self.assertEqual(run(extra=[("ADR Cleaner Thread Count ", 2, 2, 1, 1, 32767)]), [])
        self.assertEqual(run(extra=[("ADR Preallocation", 8, 8, 1, 0, 32767)]), [])

    def test_lab_fixture(self):
        # Lab proof 46: ADR Cleaner Thread Count 2, ADR Preallocation Factor 8, no ADR database.
        self.assertEqual(run(cleaner=(2, 2), prealloc=(8, 8)), [
            crow(2, 2, "none", note_cleaner(2)),
            prow(8, 8, "none", note_prealloc(8)),
        ])

    def test_adr_database_count(self):
        # adr_databases counts only databases with the flag 1; a NULL or 0 flag is not counted.
        self.assertEqual(run(cleaner=(4, 4), adr=(1, 0, 1, None)), [crow(4, 4, "none", note_cleaner(4), "2")])
        self.assertEqual(run(prealloc=(8, 8), adr=(1,)), [prow(8, 8, "none", note_prealloc(8), "1")])

    def test_cleaner_notes_and_boundaries(self):
        self.assertEqual(run(cleaner=(2, 2)), [crow(2, 2, "none", note_cleaner(2))])
        self.assertEqual(run(cleaner=(32767, 32767)), [crow(32767, 32767, "none", note_cleaner(32767))])

    def test_prealloc_notes_and_boundaries(self):
        self.assertEqual(run(prealloc=(0, 0)), [prow(0, 0, "none", NOTE_PREALLOC_ZERO)])
        self.assertEqual(run(prealloc=(1, 1)), [prow(1, 1, "none", note_prealloc(1))])
        self.assertEqual(run(prealloc=(3, 3)), [prow(3, 3, "none", note_prealloc(3))])
        self.assertEqual(run(prealloc=(5, 5)), [prow(5, 5, "none", note_prealloc(5))])
        self.assertEqual(run(prealloc=(32767, 32767)), [prow(32767, 32767, "none", note_prealloc(32767))])

    def test_pending_both_ways(self):
        self.assertEqual(run(cleaner=(1, 2)), [crow(1, 2, RECONF, NOTE_CLEANER_DEFAULT)])
        self.assertEqual(run(cleaner=(2, 1)), [crow(2, 1, RECONF, note_cleaner(2))])
        self.assertEqual(run(prealloc=(4, 8)), [prow(4, 8, RECONF, NOTE_PREALLOC_DEFAULT)])
        self.assertEqual(run(prealloc=(8, 4)), [prow(8, 4, RECONF, note_prealloc(8))])
        # The column follows is_dynamic, never a fixed text.
        self.assertEqual(run(cleaner=(1, 2), cleaner_dyn=0), [crow(1, 2, RESTART, NOTE_CLEANER_DEFAULT)])
        self.assertEqual(run(prealloc=(4, 8), prealloc_dyn=0), [prow(4, 8, RESTART, NOTE_PREALLOC_DEFAULT)])

    def test_range_comes_from_the_row(self):
        # A wider maximum on the row is accepted; a value just past the row's own range is not judged.
        self.assertEqual(run(cleaner=(40000, 40000), cleaner_range=(1, 65535)),
                         [crow(40000, 40000, "none", note_cleaner(40000))])
        self.assertEqual(run(cleaner=(32768, 32768)), [UNKNOWN])
        self.assertEqual(run(cleaner=(0, 0)), [UNKNOWN])
        self.assertEqual(run(prealloc=(32768, 32768)), [UNKNOWN])
        self.assertEqual(run(prealloc=(-1, -1)), [UNKNOWN])
        # NULL minimum or maximum: not judged.
        self.assertEqual(run(cleaner=(2, 2), cleaner_range=(None, 32767)), [UNKNOWN])
        self.assertEqual(run(prealloc=(8, 8), prealloc_range=(0, None)), [UNKNOWN])

    def test_unknown_when_is_dynamic_null_or_odd(self):
        for dyn in (None, 2, -1):
            self.assertEqual(run(cleaner_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(prealloc_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(cleaner=(1, 2), cleaner_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(prealloc=(4, 8), prealloc_dyn=dyn), [UNKNOWN], dyn)
            # The other, valid option is still listed next to the unknown row.
            self.assertEqual(run(cleaner=(2, 2), prealloc=(8, 8), prealloc_dyn=dyn),
                             [UNKNOWN, crow(2, 2, "none", note_cleaner(2))], dyn)
        for kw in ({"cleaner_dyn": None}, {"prealloc_dyn": None}):
            res = run_check(Conn(run(**kw)), S72, "master")
            self.assertEqual(res, {"error": S72["unjudged"]["error"]}, kw)

    def test_unknown_when_missing(self):
        for name in (CLEANER, PREALLOC):
            self.assertEqual(run(skip=(name,)), [UNKNOWN], name)
        self.assertEqual(run(skip=(CLEANER, PREALLOC)), [UNKNOWN])
        self.assertEqual(run(skip=(CLEANER,), prealloc=(8, 8)), [UNKNOWN, prow(8, 8, "none", note_prealloc(8))])

    def test_unknown_when_out_of_range(self):
        for kw in ({"cleaner": (0, 1)}, {"cleaner": (1, 0)}, {"prealloc": (-1, 4)}, {"prealloc": (4, 32768)}):
            rows = run(**kw)
            self.assertIn(UNKNOWN, rows, kw)
            self.assertEqual([r for r in rows if r != UNKNOWN], [], kw)

    def test_unknown_when_duplicate_or_null(self):
        # A valid row plus an out-of-range, NULL or second valid duplicate must not pass clean.
        for extra in ([(CLEANER, 0, 0, 1, 1, 32767)], [(CLEANER, None, None, 1, 1, 32767)],
                      [(CLEANER, 1, 1, 1, 1, 32767)], [(PREALLOC, 40000, 40000, 1, 0, 32767)],
                      [(PREALLOC, None, None, 1, 0, 32767)], [(PREALLOC, 4, 4, 1, 0, 32767)]):
            self.assertIn(UNKNOWN, run(extra=extra), extra)
        self.assertEqual(run(skip=(PREALLOC,), extra=[(PREALLOC, None, None, 1, 0, 32767)]), [UNKNOWN])

    def test_ordered_by_option(self):
        rows = run(cleaner=(2, 2), prealloc=(8, 8))
        self.assertEqual([r[0] for r in rows], [CLEANER, PREALLOC])

    def test_run_check_turns_unknown_into_not_judged(self):
        res = run_check(Conn(run(skip=(PREALLOC,))), S72, "master")
        self.assertEqual(res, {"error": S72["unjudged"]["error"]})
        res = run_check(Conn(run(prealloc=(8, 8))), S72, "master")
        self.assertNotIn("error", res)
        self.assertEqual(len(res["rows"]), 1)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(S72["cols"], ["option", "value_in_use", "configured", "default_value", "pending",
                                       "adr_databases", "note"])
        self.assertEqual(S72["severity"], "low")
        self.assertEqual(S72["area"], "Configuration")
        self.assertIn(S72["area"], AREA_RANK)
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S72") + 1], "S73")
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        guard(S72["sql"])

    def test_reads_only_configurations_and_databases(self):
        sources = set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S72["sql"]))
        self.assertEqual(sources, {"sys.configurations", "sys.databases"})
        for word in ("sp_configure", "RECONFIGURE ", "EXEC", "INSERT INTO", "ALTER ", "dm_", "retry timeout"):
            self.assertNotIn(word, S72["sql"].replace("RECONFIGURE'", ""))
        for bound in re.findall(r"BETWEEN (\S+) AND (\S+)", S72["sql"]):
            self.assertTrue(all("lo" in b or "hi" in b or "minimum" in b or "maximum" in b for b in bound), bound)

    def test_options_not_repeated_from_other_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S72":
                for name in ("ADR Cleaner", "ADR Preallocation", "is_accelerated_database_recovery_on"):
                    self.assertNotIn(name, c["sql"], c["id"])
        for other in ("PH timeout", "max worker threads"):
            self.assertNotIn(other, S72["sql"], other)

    def test_compare_key_and_impact(self):
        self.assertEqual(KEY_COLS["S72"], ["option"])
        self.assertNotIn("S72", CAPPED)
        text = IMPACT["S72"]
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 220)
        self.assertIn("check each with its owner", text)
        # IMPACT describes the settings, so it stays true for pending, in-use and unknown rows.
        for word in ("fail", "slow", "contention", "too high", "is on"):
            self.assertNotIn(word, text, word)
        for phrase in ("ADR Cleaner Thread Count (used from SQL Server 2022) sets how many threads clean the "
                       "persistent version store", "ADR Preallocation Factor how much of it is allocated ahead"):
            self.assertIn(phrase, text, phrase)

    def test_compare_change_is_changed(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S72"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-07 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(res(before), res(after))["items"] if x["check"] == "S72")
        pend = crow(1, 2, RECONF, NOTE_CLEANER_DEFAULT)
        done = crow(2, 2, "none", note_cleaner(2))
        p = prow(8, 8, "none", note_prealloc(8))
        self.assertEqual(st([pend], [done]), ["changed"])
        self.assertEqual(st([done], [crow(2, 2, "none", note_cleaner(2), "3")]), ["changed"])
        self.assertEqual(st([pend, p], [done]), ["changed", "fixed"])
        self.assertEqual(st([], [p]), ["new"])

    def test_fix_is_conservative(self):
        fix = re.sub(r"\s+", " ", S72["fix"])
        for phrase in ("ask the server owner why", "adr_databases column counts them",
                       "Do not change an option only because it is listed", "small steps",
                       "not slowed or blocked by long transactions", "Monitor and troubleshoot accelerated database recovery",
                       "foreground_allocation_percent", "contend with other allocations",
                       "take a performance baseline first", "SQL Server 2019 CU12 and earlier",
                       "record the current value and value in use first", "agreed window",
                       "change one option at a time", "advanced options"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner why"), fix.index("sp_configure '<option>'"))
        self.assertLess(fix.index("record the current value and value in use first"), fix.index("sp_configure '<option>'"))
        self.assertLess(fix.index("take a performance baseline first"), fix.index("sp_configure '<option>'"))
        for bad in ("WITH OVERRIDE", "SHUTDOWN", "restart now", "immediately", "DROP ", "Remove ",
                    "ACCELERATED_DATABASE_RECOVERY = OFF", "turn off accelerated"):
            self.assertNotIn(bad, fix, bad)

    def test_cleaner_version_applicability_is_stated(self):
        # The option row exists on SQL Server 2019, but Learn says the setting is used from SQL Server 2022
        # and in Azure SQL Managed Instance: every place that describes cleaner threads must say so.
        note = note_cleaner(2)
        self.assertIn("the setting is used from SQL Server 2022 and in Azure SQL Managed Instance, so on SQL "
                      "Server 2019 cleanup stays single-threaded whatever the value", note)
        flat = S72["sql"]
        self.assertIn("on SQL Server 2019 cleanup stays single-threaded whatever the value", flat)
        fix = re.sub(r"\s+", " ", S72["fix"])
        self.assertIn("documents this setting for SQL Server 2022 and later and Azure SQL Managed Instance; on a "
                      "SQL Server 2019 build that has the option row, the cleaner stays single-threaded, so the "
                      "value has no effect there. Where it applies, Microsoft suggests raising it", fix)
        self.assertLess(fix.index("SQL Server 2019 build that has the option row"), fix.index("small steps"))
        self.assertIn("(used from SQL Server 2022)", IMPACT["S72"])
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("used from SQL Server 2022 and in Azure SQL Managed Instance, so it has no effect on SQL "
                      "Server 2019)", readme)
        self.assertIn("on a SQL Server 2019 build that has the option row, the cleaner stays single-threaded "
                      "whatever the value", readme)
        # A 2019 build can lack the row (CU32): no text may say that it is always there.
        for text in (fix, readme):
            self.assertNotIn("2019 the option row exists", text)

    def test_readme(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S72 | `ADR Cleaner Thread Count` not 1", readme)
        for phrase in ("S72 (low) reads the server options", "Lab proof 46", "lab/seed-adr.sql",
                       "lab/assert-adr.py", "The sample report shows the lab result: S72 lists",
                       f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", "stored as a check error (not judged)",
                       "Before SQL Server 2019 the options and the `sys.databases` column do not exist"):
            self.assertIn(phrase, readme, phrase)

    def test_sample_has_real_s72_result(self):
        # Lab run 2026-12-07 (proof 46): ADR cleaner threads 2, preallocation factor 8.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s72 = json.load(f)["results"]["server"]["S72"]
        self.assertNotIn("error", s72)
        self.assertEqual([(r[0], r[1], r[2]) for r in s72["rows"]], [('ADR Cleaner Thread Count', '2', '2'), ('ADR Preallocation Factor', '8', '8')])

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("S72", text)
        self.assertNotIn("ADR", text)
        self.assertNotIn("accelerated", text)


if __name__ == "__main__":
    unittest.main()
