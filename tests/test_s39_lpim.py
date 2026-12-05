"""S39: lock pages in memory in use without a max server memory cap, or not granted on Windows.

Offline proof only. The shipped SQL text is run on SQLite against fake sys.dm_os_sys_info and
sys.configurations tables (attached as schema "sys"), with two one-for-one swaps that each
must hit exactly as often as expected: @@VERSION -> a bound banner and N'..' -> '..'. This
proves the row filter, the Linux exclusion and the unknown handling, not SQL Server
execution. The lab (a Linux container) proves only the Linux branch.
"""
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import guard  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S39 = next(c for c in SERVER_CHECKS if c["id"] == "S39")
DEFAULT = 2147483647
WINDOWS = "Microsoft SQL Server 2022 (RTM-CU20) ... on Windows Server 2022 Standard 10.0 <X64>"
LINUX = "Microsoft SQL Server 2022 (RTM-CU20) ... on Linux (Ubuntu 22.04.5 LTS) <X64>"
PHYS_KB = 64 * 1024 * 1024  # 64 GB


def to_sqlite(sql):
    swaps = [(r"@@VERSION", ":version", 1), (r"N'", "'", 1)]
    for pat, rep, n in swaps:
        sql, hits = re.subn(pat, rep, sql)
        assert hits == n, (pat, hits)
    return sql


def run(model, maxmem=DEFAULT, banner=WINDOWS, phys_kb=PHYS_KB, setting=True):
    con = sqlite3.connect(":memory:")
    con.execute("ATTACH DATABASE ':memory:' AS sys")
    con.execute("CREATE TABLE sys.dm_os_sys_info (sql_memory_model_desc TEXT, physical_memory_kb INTEGER)")
    con.execute("CREATE TABLE sys.configurations (name TEXT, value_in_use INTEGER)")
    con.execute("INSERT INTO sys.dm_os_sys_info VALUES (?, ?)", (model, phys_kb))
    con.execute("INSERT INTO sys.configurations VALUES ('min server memory (MB)', 0)")
    if setting:
        con.execute("INSERT INTO sys.configurations VALUES ('max server memory (MB)', ?)", (maxmem,))
    rows = con.execute(to_sqlite(S39["sql"]), {"version": banner}).fetchall()
    return [[str(v) for v in r] for r in rows]


class S39CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S39["sql"])
        self.assertEqual(S39["severity"], "low")
        self.assertEqual(S39["area"], "Configuration")
        self.assertIn(S39["area"], AREA_RANK)
        self.assertEqual(S39["cols"], ["memory_model", "max_server_memory_mb", "physical_memory_mb", "note"])
        self.assertNotIn("S39", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))

    def test_locked_pages_with_cap_is_clean(self):
        for model in ("LOCK_PAGES", "LARGE_PAGES"):
            for banner in (WINDOWS, LINUX):
                self.assertEqual(run(model, 57344, banner), [], (model, banner))

    def test_locked_pages_at_default_is_one_row(self):
        for model in ("LOCK_PAGES", "LARGE_PAGES"):
            rows = run(model, DEFAULT)
            self.assertEqual(rows, [[model, str(DEFAULT), "65536",
                                     "locked pages in use with max server memory at the default"]])
            # Linux too: an uncapped locked-pages server is judged wherever it runs.
            self.assertEqual(len(run(model, DEFAULT, LINUX)), 1)

    def test_locked_pages_cap_unreadable_is_listed(self):
        rows = run("LOCK_PAGES", setting=False)
        self.assertEqual(rows[0][:2], ["LOCK_PAGES", "unknown"])
        self.assertIn("could not be read", rows[0][3])

    def test_conventional_windows_is_info_row(self):
        for maxmem in (DEFAULT, 57344):
            rows = run("CONVENTIONAL", maxmem)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][:3], ["CONVENTIONAL", str(maxmem), "65536"])
            self.assertIn("info", rows[0][3])
            self.assertIn("error 17890", rows[0][3])

    def test_conventional_linux_not_judged(self):
        self.assertEqual(run("CONVENTIONAL", DEFAULT, LINUX), [])
        self.assertEqual(run("CONVENTIONAL", 4096, LINUX), [])

    def test_null_or_unexpected_model_is_unknown_not_clean(self):
        for model in (None, "SOMETHING_NEW"):
            for banner in (WINDOWS, LINUX):
                rows = run(model, 57344, banner)
                self.assertEqual(len(rows), 1, (model, banner))
                self.assertEqual(rows[0][3], "unknown memory model")
        self.assertEqual(run(None)[0][0], "unknown")
        self.assertEqual(run("SOMETHING_NEW")[0][0], "SOMETHING_NEW")

    def test_coalesce_not_isnull(self):
        self.assertNotIn("ISNULL", S39["sql"].upper())

    def test_reads_only_documented_sources(self):
        sql = S39["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.dm_os_sys_info", "sys.configurations"})
        self.assertIn("name = 'max server memory (MB)'", sql)
        self.assertIn("2147483647", sql)

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S39["fix"])
        for phrase in ("agree a cap with the server owner first",
                       "Microsoft strongly recommends setting max server memory to a specific value",
                       "record the current value so it can be set back",
                       "no restart is needed",
                       "this is information, not a defect",
                       "error 17890",
                       "only with max server memory already set to a tested value",
                       "service SID", "restart the Database Engine service in an agreed window",
                       "These steps are for Windows; Linux is not judged",
                       "does not measure paging or memory pressure"):
            self.assertIn(phrase, fix)
        # The cap comes before any grant; the grant only after paging evidence.
        self.assertLess(fix.index("agree a cap"), fix.index("decide with the server owner whether to grant"))
        self.assertLess(fix.index("error 17890"), fix.index("decide with the server owner whether to grant"))
        for bad in ("immediately", "restart now", "always enable", "Administrators group", "trace flag 834"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S39"]
        self.assertLessEqual(len(text), 260)
        self.assertIn("may", text)
        for over in ("data loss", "will fail", "corrupt", "crash"):
            self.assertNotIn(over, text.lower())

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S39"], [])
        self.assertNotIn("S39", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S39"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-04 22:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        conv = run("CONVENTIONAL")[0]
        lp = run("LOCK_PAGES")[0]
        items = [x for x in compare(res([lp]), res([]))["items"] if x["check"] == "S39"]
        self.assertEqual([x["status"] for x in items], ["fixed"])
        for before, after in ((conv, lp), (lp, conv)):
            items = [x for x in compare(res([before]), res([after]))["items"] if x["check"] == "S39"]
            self.assertEqual([x["status"] for x in items], ["changed"], (before, after))

    def test_readme_and_sources_cited(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S39 |", readme)
        self.assertIn("the sample report shows S39 as not run", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for slug in ("enable-the-lock-pages-in-memory-option-windows",
                     "server-memory-server-configuration-options", "sys-dm-os-sys-info-transact-sql"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_marks_s39_not_run(self):
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        self.assertIn("not run", sample["results"]["server"]["S39"]["error"])


if __name__ == "__main__":
    unittest.main()
