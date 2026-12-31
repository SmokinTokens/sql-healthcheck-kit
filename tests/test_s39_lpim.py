"""S39: lock pages in memory in use with max server memory at the default (or model unknown).

Offline proof only. The shipped SQL text is run on SQLite against fake sys.dm_os_sys_info and
sys.configurations tables (attached as schema "sys") and a fake SERVERPROPERTY function. This
proves the row filter, the edition gate and the unknown handling, not SQL Server execution.
The lab container runs CONVENTIONAL, so it proves only the no-row branch.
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
from sqlhc.runner import guard, render_markdown  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S39 = next(c for c in SERVER_CHECKS if c["id"] == "S39")
DEFAULT = 2147483647
PHYS_KB = 64 * 1024 * 1024  # 64 GB


def run(model, maxmem=DEFAULT, edition: object = 3, phys_kb=PHYS_KB, setting=True):
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("SERVERPROPERTY", 1, lambda name: edition if name == "EngineEdition" else None)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.dm_os_sys_info (sql_memory_model_desc TEXT, physical_memory_kb INTEGER)")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value_in_use INTEGER)")
        con.execute("INSERT INTO sys.dm_os_sys_info VALUES (?, ?)", (model, phys_kb))
        con.execute("INSERT INTO sys.configurations VALUES ('min server memory (MB)', 0)")
        if setting:
            con.execute("INSERT INTO sys.configurations VALUES ('max server memory (MB)', ?)", (maxmem,))
        return [[str(v) for v in r] for r in con.execute(S39["sql"]).fetchall()]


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
            for mx in (57344, 1024, DEFAULT - 1):
                self.assertEqual(run(model, mx), [], (model, mx))

    def test_locked_pages_at_default_is_one_row(self):
        for model in ("LOCK_PAGES", "LARGE_PAGES"):
            for edition in (2, 3, 4):
                rows = run(model, DEFAULT, edition)
                self.assertEqual(rows, [[model, str(DEFAULT), "65536",
                                         "locked pages in use with max server memory at the default"]])

    def test_locked_pages_cap_unreadable_is_listed(self):
        rows = run("LOCK_PAGES", setting=False)
        self.assertEqual(rows[0][:2], ["LOCK_PAGES", "unknown"])
        self.assertIn("could not be read", rows[0][3])

    def test_conventional_is_never_listed(self):
        # Microsoft: use LPIM only on signs of paging (error 17890), which S39 cannot read.
        for mx in (DEFAULT, 4096):
            for edition in (2, 3, 4):
                self.assertEqual(run("CONVENTIONAL", mx, edition), [])

    def test_null_or_unexpected_model_is_unknown_not_clean(self):
        for model in (None, "SOMETHING_NEW"):
            rows = run(model, 57344)
            self.assertEqual(len(rows), 1, model)
            self.assertEqual(rows[0][3], "unknown memory model")
        self.assertEqual(run(None)[0][0], "unknown")
        self.assertEqual(run("SOMETHING_NEW")[0][0], "SOMETHING_NEW")

    def test_provider_managed_editions_not_judged(self):
        # 5 Azure SQL Database, 6 Synapse, 8 Managed Instance, 9 Edge, 11 serverless pool; NULL unknown.
        for edition in (5, 6, 8, 9, 11, None):
            for model in ("LOCK_PAGES", None, "CONVENTIONAL"):
                self.assertEqual(run(model, DEFAULT, edition), [], (edition, model))

    def test_coalesce_not_isnull(self):
        self.assertNotIn("ISNULL", S39["sql"].upper())

    def test_reads_only_documented_sources(self):
        sql = S39["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.dm_os_sys_info", "sys.configurations"})
        self.assertIn("name = 'max server memory (MB)'", sql)
        self.assertIn("2147483647", sql)
        self.assertIn("CAST(SERVERPROPERTY('EngineEdition') AS int) IN (2, 3, 4)", sql)
        self.assertNotIn("@@VERSION", sql)

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S39["fix"])
        self.assertTrue(fix.startswith("Agree a max server memory value with the server owner first"))
        for phrase in ("Microsoft strongly recommends a specific max server memory",
                       "Do not set it too low either",
                       "out-of-memory errors",
                       "some SQL Server memory sits outside max server memory",
                       "Test the value with the workload owner",
                       "record the current value so it can be set back",
                       "no restart is needed",
                       "watch memory and performance afterwards",
                       "set the recorded value back if SQL Server comes under memory pressure",
                       "CONVENTIONAL) is not listed", "error 17890",
                       "does not measure paging or memory pressure"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("Do not set it too low"), fix.index("sp_configure"))
        self.assertLess(fix.index("record the current value"), fix.index("sp_configure"))
        for bad in ("immediately", "restart now", "always enable", "Administrators group", "trace flag 834",
                    "Local Security Policy"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S39"]
        self.assertLessEqual(len(text), 220)
        self.assertIn("may", text)
        for over in ("data loss", "will fail", "corrupt", "crash"):
            self.assertNotIn(over, text.lower())

    def test_report_lists_only_uncapped_locked_pages(self):
        # Report-level: a CONVENTIONAL server adds no S39 finding; uncapped locked pages do.
        import copy
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            base = json.load(f)

        def md_for(rows):
            data = copy.deepcopy(base)
            data["results"]["server"]["S39"] = {"rows": rows}
            md, _, _ = render_markdown(data, "t")
            return md

        self.assertNotIn(S39["title"], md_for(run("CONVENTIONAL")))
        self.assertIn(S39["title"], md_for(run("LOCK_PAGES")))

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S39"], [])
        self.assertNotIn("S39", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S39"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-04 22:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        lp = run("LOCK_PAGES")[0]
        unk = run(None)[0]
        nocfg = run("LOCK_PAGES", setting=False)[0]
        items = [x for x in compare(res([lp]), res([]))["items"] if x["check"] == "S39"]
        self.assertEqual([x["status"] for x in items], ["fixed"])
        for before, after in ((unk, lp), (lp, unk), (lp, nocfg)):
            items = [x for x in compare(res([before]), res([after]))["items"] if x["check"] == "S39"]
            self.assertEqual([x["status"] for x in items], ["changed"], (before, after))

    def test_readme_and_sources_cited(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S39 |", readme)
        self.assertIn("`CONVENTIONAL` is never listed", readme)
        self.assertIn("The sample report shows the lab result: no S39 row.", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for slug in ("enable-the-lock-pages-in-memory-option-windows",
                     "server-memory-server-configuration-options", "sys-dm-os-sys-info-transact-sql"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_has_real_s39_result(self):
        # Lab run 2026-12-04: the container runs CONVENTIONAL, so S39 lists no row.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s39 = sample["results"]["server"]["S39"]
        self.assertNotIn("error", s39)
        self.assertEqual(s39["rows"], [])


if __name__ == "__main__":
    unittest.main()
