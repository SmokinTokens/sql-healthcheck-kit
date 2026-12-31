"""S38: tempdb data files differ in size or growth, percent growth, or autogrow off.

Offline proof only. The shipped SQL text is run on SQLite against a fake
tempdb.sys.database_files (attached as schema "sys" with the "tempdb." prefix
removed, because SQLite has no three-part names) and a small CONCAT function.
This proves the row filter, the issue labels and the formatting, not SQL Server
execution. A lab run is still needed before the sample shows S38 rows.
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

S38 = next(c for c in SERVER_CHECKS if c["id"] == "S38")
MB = 128  # 8-KB pages per MB


def _concat(*parts):
    return "".join("" if p is None else str(p) for p in parts)


def run(files):
    """files: (file_id, type, name, size_pages, growth, is_percent, max_size)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("CONCAT", -1, _concat)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.database_files (file_id INTEGER, type INTEGER, name TEXT, "
                    "size INTEGER, growth INTEGER, is_percent_growth INTEGER, max_size INTEGER)")
        con.executemany("INSERT INTO sys.database_files VALUES (?, ?, ?, ?, ?, ?, ?)", files)
        sql = S38["sql"].replace("tempdb.sys.", "sys.")
        # SQLite integer division and bigint casts match T-SQL for these values.
        return [list(r) for r in con.execute(sql).fetchall()]


def f(fid, name, size_mb, growth=64 * MB, pct=0, max_size=-1, typ=0):
    return (fid, typ, name, size_mb * MB, growth, pct, max_size)


LOG = f(2, "templog", 8, typ=1, growth=10, pct=1)  # the log is never judged


class S38CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S38["sql"])
        self.assertEqual(S38["severity"], "low")
        self.assertEqual(S38["area"], "Configuration")
        self.assertIn(S38["area"], AREA_RANK)
        self.assertEqual(S38["cols"], ["file", "size_kb", "growth", "max_size", "issues"])
        self.assertNotIn("S38", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}),
                         len(SERVER_CHECKS + DB_CHECKS))
        self.assertIn("S38", IMPACT)
        self.assertEqual(KEY_COLS["S38"], ["file"])
        self.assertNotIn("S38", CAPPED)

    def test_equal_files_are_clean(self):
        files = [f(1, "tempdev", 1024), LOG, f(3, "temp2", 1024), f(4, "temp3", 1024)]
        self.assertEqual(run(files), [])

    def test_single_data_file_fixed_growth_is_clean(self):
        # File count is S11's job; one file with fixed growth has nothing to compare.
        self.assertEqual(run([f(1, "tempdev", 8), LOG]), [])

    def test_size_mismatch_lists_every_data_file(self):
        rows = run([f(1, "tempdev", 4096), LOG, f(3, "temp2", 1024), f(4, "temp3", 1024)])
        self.assertEqual([r[0] for r in rows], ["tempdev", "temp2", "temp3"])
        self.assertEqual([r[1] for r in rows], [4096 * 1024, 1024 * 1024, 1024 * 1024])
        for r in rows:
            self.assertEqual(r[2], "64 MB")
            self.assertEqual(r[3], "unlimited")
            self.assertEqual(r[4], "sizes differ; ")

    def test_one_page_difference_counts(self):
        rows = run([(1, 0, "tempdev", 1024, 8192, 0, -1), (3, 0, "temp2", 1025, 8192, 0, -1)])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][4], "sizes differ; ")
        self.assertEqual([r[1] for r in rows], [8192, 8200])  # one page = 8 KB, visible

    def test_max_size_zero_is_no_growth(self):
        # Microsoft: max_size 0 means no growth is allowed, even with a positive increment.
        files = [f(1, "tempdev", 512, max_size=0), f(3, "temp2", 512, max_size=0)]
        rows = run(files)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][2], "none")
        self.assertEqual(rows[0][4], "autogrow off on some file; ")
        rows = run([f(1, "tempdev", 8, max_size=0)])  # single file too
        self.assertEqual(rows[0][4], "autogrow off on some file; ")

    def test_growth_mismatch(self):
        rows = run([f(1, "tempdev", 512, growth=64 * MB), f(3, "temp2", 512, growth=256 * MB)])
        self.assertEqual([r[2] for r in rows], ["64 MB", "256 MB"])
        self.assertTrue(all(r[4] == "growth settings differ (increment or max size); " for r in rows))

    def test_max_size_mismatch_is_a_growth_difference(self):
        rows = run([f(1, "tempdev", 512), f(3, "temp2", 512, max_size=2048 * MB)])
        self.assertEqual([r[3] for r in rows], ["unlimited", "2097152 KB"])
        self.assertIn("growth settings differ", rows[0][4])

    def test_percent_growth_flagged_even_when_equal(self):
        rows = run([f(1, "tempdev", 512, growth=10, pct=1), f(3, "temp2", 512, growth=10, pct=1)])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][2], "10%")
        self.assertEqual(rows[0][4], "percent growth; ")

    def test_percent_vs_pages_with_same_number_differ(self):
        # growth 10 with is_percent_growth=1 is 10%, with 0 it is 10 pages (80 KB).
        rows = run([f(1, "tempdev", 512, growth=10, pct=1), f(3, "temp2", 512, growth=10, pct=0)])
        self.assertEqual([r[2] for r in rows], ["10%", "80 KB"])
        self.assertIn("growth settings differ", rows[0][4])
        self.assertIn("percent growth", rows[0][4])

    def test_autogrow_off(self):
        rows = run([f(1, "tempdev", 512, growth=0), f(3, "temp2", 512, growth=0)])
        self.assertEqual(rows[0][2], "none")
        self.assertEqual(rows[0][4], "autogrow off on some file; ")

    def test_all_issues_combine_in_fixed_order(self):
        rows = run([f(1, "tempdev", 1024, growth=0), f(3, "temp2", 512, growth=25, pct=1)])
        self.assertEqual(rows[0][4], "sizes differ; growth settings differ (increment or max size); "
                                     "percent growth; autogrow off on some file; ")

    def test_log_file_never_judged(self):
        rows = run([f(1, "tempdev", 512), f(2, "templog", 4096, growth=0, typ=1)])
        self.assertEqual(rows, [])

    def test_sql_reads_only_tempdb_database_files(self):
        sql = S38["sql"]
        self.assertEqual(set(re.findall(r"\b\w+\.sys\.\w+", sql)), {"tempdb.sys.database_files"})
        self.assertNotIn("ISNULL", sql.upper())
        self.assertIn("type = 0", sql)

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S38["fix"])
        self.assertTrue(fix.startswith("Plan this with the server owner"))
        for phrase in ("same initial size and the same fixed growth increment",
                       "set to autogrow", "in proportion to their free space",
                       "can include autogrowth since the last start",
                       "sys.master_files (database_id 2)",
                       "grow the smaller files to match the largest",
                       "checking free disk space on each volume",
                       "Do not shrink tempdb files as routine cleanup",
                       "does not measure tempdb contention or use"):
            self.assertIn(phrase, fix)
        # Grow before any shrink talk; shrink is never the default.
        self.assertLess(fix.index("grow the smaller files"), fix.index("Do not shrink"))
        self.assertNotRegex(fix, r"(?i)\bDBCC SHRINK|\bREMOVE FILE\b|restart")

    def test_impact_hedged(self):
        text = IMPACT["S38"]
        self.assertLessEqual(len(text), 220)
        self.assertIn("may", text)
        for over in ("data loss", "will fail", "corrupt"):
            self.assertNotIn(over, text.lower())

    def test_compare_regrown_file_is_changed_not_fixed_plus_new(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            # The runner writes every value as a string.
            server["S38"] = {"rows": [[str(v) for v in r] for r in rows]}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-04 01:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        def items(a, b):
            return sorted((x["status"], x.get("key")) for x in compare(res(a), res(b))["items"]
                          if x["check"] == "S38")

        before = run([f(1, "tempdev", 4096), f(3, "temp2", 1024)])
        regrown = run([f(1, "tempdev", 4096), f(3, "temp2", 4096, growth=256 * MB)])
        statuses = [s for s, _ in items(before, regrown)]
        self.assertNotIn("new", statuses)
        self.assertIn("changed", statuses)
        self.assertNotIn("new", [s for s, _ in items(before, before)])
        fixed = [s for s, _ in items(before, [])]
        self.assertEqual(fixed, ["fixed", "fixed"])

    def test_readme_and_sources_cited(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn("| S38 |", readme)
        self.assertIn("The sample report shows S38 from the lab run", readme)
        for slug in ("sys-database-files-transact-sql", "databases/tempdb-database"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_has_real_s38_result(self):
        # Lab run 2026-12-04: tempdb files incl. the seeded lab_s38_pct (10% growth) are listed.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as fh:
            sample = json.load(fh)
        s38 = sample["results"]["server"]["S38"]
        self.assertNotIn("error", s38)
        self.assertIn("lab_s38_pct", [r[0] for r in s38["rows"]])

if __name__ == "__main__":
    unittest.main()
