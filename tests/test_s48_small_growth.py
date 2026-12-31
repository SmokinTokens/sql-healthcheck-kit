"""Offline relational controls for S48; not SQL Server execution proof."""
import json
import os
import sqlite3
import unittest
from contextlib import closing

from sqlhc.checks import DB_CHECKS, SERVER_CHECKS
from sqlhc.runner import guard

MB = 128          # 8 KB pages per MB
GB = 1024 * MB


def check():
    return next(c for c in SERVER_CHECKS if c["id"] == "S48")


def run(files):
    """files: (database_id, name, type, type_desc, size, max_size, growth, is_percent_growth)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.master_files (database_id INTEGER, name TEXT, type INTEGER, "
                    "type_desc TEXT, size INTEGER, max_size INTEGER, growth INTEGER, "
                    "is_percent_growth INTEGER)")
        con.executemany("INSERT INTO sys.master_files VALUES (?,?,?,?,?,?,?,?)", files)
        names = {1: "master", 2: "tempdb", 3: "model", 4: "msdb", 5: "Sales", 6: "Hr"}
        con.create_function("DB_NAME", 1, lambda i: names.get(i))
        sql = check()["sql"].replace("CAST(growth AS bigint)", "growth").replace("CAST(size AS bigint)", "size")
        return [list(r) for r in con.execute(sql)]


def f(db=5, name="f", kind=0, size=10 * GB, max_size=-1, growth=MB, pct=0):
    return (db, name, kind, "ROWS" if kind == 0 else "LOG" if kind == 1 else "FILESTREAM",
            size, max_size, growth, pct)


class S48Tests(unittest.TestCase):
    def test_registered_once_as_server_check(self):
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S48"), 1)
        self.assertNotIn("S48", [c["id"] for c in DB_CHECKS])
        from sqlhc.compare import CAPPED, KEY_COLS, STATE_FREE_CHECKS
        from sqlhc.summary import IMPACT
        self.assertEqual(KEY_COLS["S48"], ["database", "file"])
        self.assertNotIn("S48", CAPPED)
        self.assertIn("S48", STATE_FREE_CHECKS)
        self.assertLessEqual(len(IMPACT["S48"]), 220)
        self.assertEqual(check()["severity"], "low")
        self.assertEqual(len(check()["cols"]), 5)
        guard(check()["sql"])

    def test_tiny_growth_on_large_data_and_log(self):
        rows = run([f(name="data1"), f(name="log1", kind=1, growth=10 * MB)])
        self.assertEqual(rows, [["Sales", "data1", "ROWS", 8 * MB, 10 * 1024],
                                ["Sales", "log1", "LOG", 80 * MB, 10 * 1024]])

    def test_growth_kb_is_exact_for_odd_pages(self):
        self.assertEqual(run([f(growth=1)])[0][3], 8)

    def test_thresholds(self):
        cases = [
            (dict(growth=8191), True),          # one page under 64 MB
            (dict(growth=8192), False),         # exactly 64 MB: the default, not flagged
            (dict(size=GB), True),              # exactly 1 GB is large
            (dict(size=GB - 1), False),         # just under 1 GB
            (dict(growth=0), False),            # no autogrow: not this check
            (dict(growth=10, pct=1), False),    # percent growth belongs to S06
            (dict(db=2), False),                # tempdb belongs to S38
            (dict(kind=2), False),              # FILESTREAM not judged
            (dict(max_size=10 * GB), False),    # already at max size: cannot grow
            (dict(max_size=20 * GB), True),     # capped but can still grow
            (dict(db=3), True),                 # model/msdb files are reported too
            # Logs stop at 2 TB (268435456 pages) even when max_size shows -1 (unlimited).
            (dict(kind=1, size=268435456, max_size=-1), False),
            (dict(kind=1, size=268435456, max_size=268435456), False),
            (dict(kind=1, size=268435455, max_size=-1), True),
            (dict(kind=0, size=268435456, max_size=-1), True),   # data files have no 2 TB cap
        ]
        for kw, flagged in cases:
            with self.subTest(**kw):
                self.assertEqual(len(run([f(**kw)])), 1 if flagged else 0)

    def test_order_is_database_then_file(self):
        rows = run([f(db=6, name="b"), f(db=5, name="z"), f(db=5, name="a")])
        self.assertEqual([r[:2] for r in rows], [["Hr", "b"], ["Sales", "a"], ["Sales", "z"]])

    def test_reads_only_master_files_and_no_paths(self):
        import re
        sql = check()["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.master_files"})
        self.assertNotIn("physical_name", sql)

    def test_advice_is_conservative_and_cited(self):
        fix = check()["fix"]
        for phrase in ("Review with the database owner before changing anything",
                       "one-eighth", "not a fixed rule", "instant file initialization",
                       "free disk space", "approved change window",
                       "does not move data, shrink the file or remove existing VLFs",
                       "does not measure how often a file grew", "SQL Server 2022 and later",
                       "up to 64 MB", "rather than assuming larger is better"):
            self.assertIn(phrase, fix)
        from sqlhc.summary import IMPACT
        self.assertIn("can cause repeated growth pauses", IMPACT["S48"])
        self.assertIn("if substantial extra space is needed", IMPACT["S48"])
        self.assertIn("can cause repeated", fix)
        for claim in ("grow many times", "means many small growth events"):
            self.assertNotIn(claim, IMPACT["S48"] + fix)
        self.assertLess(fix.index("Review with the database owner"), fix.index("ALTER DATABASE"))
        self.assertNotIn("SHRINK", fix.upper().replace("SHRINK THE FILE", ""))

    def test_compare_fixed_and_state_free(self):
        from sqlhc.compare import compare
        row = ["model", "modeldev", "ROWS", "1024", "2048"]

        def result(rows):
            return {"tool": "sqlhc", "version": "x", "server": "lab", "dbs": [], "skipped_dbs": [],
                    "results": {"server": {"S48": {"rows": rows}}, "db": {}}}
        st = [x["status"] for x in compare(result([row]), result([]))["items"] if x["check"] == "S48"]
        self.assertEqual(st, ["fixed"])
        changed = list(row)
        changed[3] = "4096"
        st = [x["status"] for x in compare(result([row]), result([changed]))["items"] if x["check"] == "S48"]
        self.assertEqual(st, ["changed"])

    def test_sample_shows_s48_lab_rows(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "docs", "sample-results.json"), encoding="utf-8") as fh:
            s48 = json.load(fh)["results"]["server"]["S48"]
        self.assertNotIn("error", s48)
        self.assertEqual(s48["rows"], [
            ["GrowthSmall", "GrowthSmall", "ROWS", "1024", "1024"],
            ["GrowthSmall", "GrowthSmall_log", "LOG", "1024", "1024"],
            ["GrowthSmall", "gs_63mb", "ROWS", "64512", "1024"],
        ])


if __name__ == "__main__":
    unittest.main()
