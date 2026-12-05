"""S40: cost threshold for parallelism at the default 5 where parallel plans are possible.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake
sys.configurations and sys.dm_os_schedulers tables (attached as schema "sys") and a fake
SERVERPROPERTY function. This proves the row filter, the ignore conditions (one scheduler,
MAXDOP 1), the edition gate and the unknown handling, not SQL Server execution. Lab proof 17
compares the reader's S40 result with sa's own read on a real container.
"""
import copy
import json
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import guard, render_markdown  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S40 = next(c for c in SERVER_CHECKS if c["id"] == "S40")
SCHED_ROWS = ("VISIBLE ONLINE", "HIDDEN ONLINE", "VISIBLE ONLINE (DAC)", "VISIBLE OFFLINE", "HIDDEN OFFLINE")


def run(ct=5, ct_cfg=None, maxdop=0, sched=4, edition: object = 3, setting=True, md_setting=True,
        extra=SCHED_ROWS[1:]):
    """ct: CTFP value_in_use (ct_cfg defaults to it); sched: VISIBLE ONLINE scheduler count;
    extra: other scheduler statuses that must never be counted."""
    con = sqlite3.connect(":memory:")
    con.create_function("SERVERPROPERTY", 1, lambda name: edition if name == "EngineEdition" else None)
    con.execute("ATTACH DATABASE ':memory:' AS sys")
    con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
    con.execute("CREATE TABLE sys.dm_os_schedulers (scheduler_id INTEGER, status TEXT)")
    con.execute("INSERT INTO sys.configurations VALUES ('max server memory (MB)', 2147483647, 2147483647)")
    if setting:
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', ?, ?)",
                    (ct if ct_cfg is None else ct_cfg, ct))
    if md_setting:
        con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', ?, ?)",
                    (maxdop, maxdop))
    rows = [(i, "VISIBLE ONLINE") for i in range(sched)]
    rows += [(1000 + i, s) for i, s in enumerate(extra)]
    con.executemany("INSERT INTO sys.dm_os_schedulers VALUES (?, ?)", rows)
    return [[str(v) for v in r] for r in con.execute(S40["sql"]).fetchall()]


class S40CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S40["sql"])
        self.assertEqual(S40["severity"], "low")
        self.assertEqual(S40["area"], "Configuration")
        self.assertIn(S40["area"], AREA_RANK)
        self.assertEqual(S40["cols"], ["ctfp_in_use", "ctfp_configured", "maxdop_in_use",
                                       "visible_online_schedulers", "note"])
        self.assertNotIn("S40", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        self.assertIn("S40", [c["id"] for c in SERVER_CHECKS])

    def test_default_on_parallel_server_is_one_row(self):
        for sched in (2, 4, 64):
            for md in (0, 2, 8):
                self.assertEqual(run(5, maxdop=md, sched=sched),
                                 [["5", "5", str(md), str(sched), "default 5 in use"]], (sched, md))

    def test_raised_value_is_clean(self):
        for ct in (0, 4, 6, 25, 50, 32767):
            self.assertEqual(run(ct), [], ct)

    def test_ignored_conditions_not_listed(self):
        # Microsoft: CTFP is ignored with one logical processor, one left by affinity, or MAXDOP 1.
        self.assertEqual(run(5, sched=1), [])
        self.assertEqual(run(5, maxdop=1, sched=16), [])
        self.assertEqual(run(5, ct_cfg=50, maxdop=1), [])

    def test_only_visible_online_schedulers_count(self):
        # Hidden, DAC and offline schedulers are not user-query schedulers left by affinity.
        self.assertEqual(run(5, sched=1, extra=SCHED_ROWS[1:] * 8), [])
        self.assertIn("VISIBLE ONLINE", S40["sql"])
        self.assertIn("status = 'VISIBLE ONLINE'", S40["sql"])

    def test_pending_reconfigure_both_ways(self):
        self.assertEqual(run(5, ct_cfg=50),
                         [["5", "50", "0", "4", "default 5 in use; the configured value waits for RECONFIGURE"]])
        self.assertEqual(run(50, ct_cfg=5),
                         [["50", "5", "0", "4", "configured back to the default 5; waits for RECONFIGURE"]])

    def test_unknowns_are_rows_not_clean(self):
        rows = run(setting=False)
        self.assertEqual(rows, [["unknown", "unknown", "0", "4",
                                 "unknown: no cost threshold for parallelism value in sys.configurations"]])
        rows = run(5, sched=0)
        self.assertEqual(rows, [["5", "5", "0", "0",
                                 "unknown: sys.dm_os_schedulers shows no visible online scheduler"]])
        # No scheduler rows but a raised CTFP: nothing to judge, so no row.
        self.assertEqual(run(50, sched=0), [])

    def test_missing_maxdop_counts_as_parallel_possible(self):
        self.assertEqual(run(5, md_setting=False), [["5", "5", "unknown", "4", "default 5 in use"]])

    def test_editions(self):
        for edition in (2, 3, 4, 8):
            self.assertEqual(len(run(5, edition=edition)), 1, edition)
        # 5 Azure SQL Database (cannot set CTFP), 6 Synapse, 9 Edge, 11 serverless; NULL unknown.
        for edition in (5, 6, 9, 11, None):
            self.assertEqual(run(5, edition=edition), [], edition)
            self.assertEqual(run(setting=False, edition=edition), [], edition)

    def test_coalesce_not_isnull(self):
        self.assertNotIn("ISNULL", S40["sql"].upper())

    def test_reads_only_documented_sources(self):
        sql = S40["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.configurations", "sys.dm_os_schedulers"})
        self.assertIn("name = 'cost threshold for parallelism'", sql)
        self.assertIn("name = 'max degree of parallelism'", sql)
        self.assertIn("CAST(SERVERPROPERTY('EngineEdition') AS int) IN (2, 3, 4, 8)", sql)

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S40["fix"])
        self.assertTrue(fix.startswith("Treat this as a tuning question for the workload owner"))
        for phrase in ("starting point, not a recommendation", "There is no single right value",
                       "not seconds", "Agree a test with the owner first", "measure before and after",
                       "can also slow larger queries", "Record the current value so it can be set back",
                       "small steps", "no restart is needed", "clears the plan cache",
                       "Observe a full business cycle", "set the recorded value back",
                       "(S37)", "waiting for RECONFIGURE", "database scoped MAXDOP",
                       "does not measure parallelism waits or plan costs"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("Agree a test"), fix.index("sp_configure"))
        self.assertLess(fix.index("Record the current value"), fix.index("sp_configure"))
        for bad in ("set it to 50", "always", "immediately", "restart now", "best practice is 50",
                    "DBCC FREEPROCCACHE"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S40"]
        self.assertLessEqual(len(text), 220)
        self.assertIn("may", text)
        for over in ("data loss", "will fail", "corrupt", "crash"):
            self.assertNotIn(over, text.lower())

    def test_report_lists_only_default_on_parallel_server(self):
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            base = json.load(f)

        def md_for(rows):
            data = copy.deepcopy(base)
            data["results"]["server"]["S40"] = {"rows": rows}
            md, _, _ = render_markdown(data, "t")
            return md

        self.assertNotIn(S40["title"], md_for(run(50)))
        self.assertIn(S40["title"], md_for(run(5)))

    def test_impact_covers_every_listed_branch(self):
        # Rows come from default in use, default pending RECONFIGURE (either way) and unknowns;
        # IMPACT must not claim the default is in use for all of them.
        text = IMPACT["S40"]
        self.assertNotIn("still the default", text)
        for phrase in ("in use or waiting for RECONFIGURE", "could not be read"):
            self.assertIn(phrase, text)
        for rows in (run(50, ct_cfg=5), run(setting=False), run(5, sched=0)):
            self.assertEqual(len(rows), 1, rows)

    def test_readme_scopes_unknown_scheduler_row(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        self.assertIn("no visible online scheduler when either value is 5", readme)
        self.assertEqual(run(50, sched=0), [])

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S40"], [])
        self.assertNotIn("S40", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S40"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 07:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        dflt = run(5)[0]
        pend = run(5, ct_cfg=50)[0]
        unk = run(setting=False)[0]
        items = [x for x in compare(res([dflt]), res([]))["items"] if x["check"] == "S40"]
        self.assertEqual([x["status"] for x in items], ["fixed"])
        for before, after in ((dflt, pend), (unk, dflt), (dflt, unk)):
            items = [x for x in compare(res([before]), res([after]))["items"] if x["check"] == "S40"]
            self.assertEqual([x["status"] for x in items], ["changed"], (before, after))

    def test_readme_and_sources_cited(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S40 |", readme)
        self.assertIn("lab proof 17", readme)
        self.assertIn("starting point, not a recommendation", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for slug in ("configure-the-cost-threshold-for-parallelism-server-configuration-option",
                     "sys-dm-os-schedulers-transact-sql", "dbcc-freeproccache-transact-sql"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_has_real_s40_result(self):
        # Lab run 2026-12-05: fresh container keeps the default 5 -> one 'default 5 in use' row.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s40 = sample["results"]["server"]["S40"]
        self.assertNotIn("error", s40)
        self.assertEqual([r[-1] for r in s40["rows"]], ["default 5 in use"])


if __name__ == "__main__":
    unittest.main()
