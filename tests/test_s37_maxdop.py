"""S37: MAXDOP above Microsoft's guidance for the CPU and NUMA layout.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake
sys.configurations and sys.dm_os_nodes tables (attached as schema "sys") and a fake
SERVERPROPERTY function. This proves the recommendation table, the row filter and the
unknown handling, not SQL Server execution. A lab run is still needed before the
sample shows S37 rows.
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

S37 = next(c for c in SERVER_CHECKS if c["id"] == "S37")
DAC = (64, "ONLINE DAC", 1)


def run(maxdop, nodes, major=16, cfg=None, setting=True):
    """maxdop: value_in_use; nodes: (node_id, node_state_desc, online_scheduler_count)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("SERVERPROPERTY", 1,
                            lambda name: major if name == "ProductMajorVersion" else None)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("CREATE TABLE sys.dm_os_nodes (node_id INTEGER, node_state_desc TEXT, "
                    "online_scheduler_count INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 5, 5)")
        if setting:
            con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', ?, ?)",
                        (maxdop if cfg is None else cfg, maxdop))
        con.executemany("INSERT INTO sys.dm_os_nodes VALUES (?, ?, ?)", nodes)
        return [list(r) for r in con.execute(S37["sql"]).fetchall()]


def layout(n_nodes, per_node, dac=True):
    rows = [(i, "ONLINE", per_node) for i in range(n_nodes)]
    return rows + ([DAC] if dac else [])


def recommended(rows):
    return rows[0][6]


class S37CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S37["sql"])
        self.assertEqual(S37["severity"], "low")
        self.assertEqual(S37["area"], "Configuration")
        self.assertIn(S37["area"], AREA_RANK)
        self.assertEqual(S37["cols"], ["maxdop_in_use", "maxdop_configured", "numa_nodes",
                                       "smallest_node_schedulers", "largest_node_schedulers",
                                       "schedulers", "recommended_max", "note"])
        self.assertNotIn("S37", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}),
                         len(SERVER_CHECKS + DB_CHECKS))

    def test_microsoft_table_2016_and_later(self):
        # (nodes, schedulers per node, recommended max) from the Learn Recommendations table.
        # MAXDOP 0 = all schedulers up to 64, which exceeds the guidance on these layouts.
        # (One node with 8 or fewer schedulers: 0 equals the guidance, see the zero test.)
        cases = [(1, 12, 8), (1, 64, 8),
                 (2, 8, 8), (2, 16, 16), (2, 20, 10), (2, 24, 12), (4, 32, 16),
                 (2, 40, 16), (2, 64, 16)]
        for nodes, per, want in cases:
            rows = run(0, layout(nodes, per))
            self.assertEqual(len(rows), 1, (nodes, per))
            self.assertEqual(recommended(rows), want, (nodes, per))
            self.assertEqual(rows[0][2:6], [nodes, per, per, nodes * per], (nodes, per))

    def test_microsoft_table_2014_and_earlier(self):
        cases = [(1, 12, 8), (2, 6, 6), (2, 8, 8), (2, 12, 8), (2, 40, 8)]
        for major in (10, 11, 12):
            for nodes, per, want in cases:
                rows = run(0, layout(nodes, per), major=major)
                self.assertEqual(recommended(rows), want, (major, nodes, per))
            # Older table: 9..16 per node is 8, where 2016+ allows the per-node count.
            self.assertEqual(recommended(run(12, layout(2, 12), major=major)), 8)
            self.assertEqual(run(8, layout(2, 12), major=major), [])
        self.assertEqual(run(12, layout(2, 12), major=13), [])
        # Unknown major (NULL) takes the stricter older table, never a looser value.
        self.assertEqual(recommended(run(0, layout(2, 24), major=None)), 8)

    def test_within_guidance_is_clean(self):
        for maxdop, nodes, per in ((8, 1, 16), (4, 1, 16), (1, 4, 32), (16, 4, 32), (12, 2, 24),
                                   (10, 2, 20), (8, 2, 8), (2, 1, 2)):
            self.assertEqual(run(maxdop, layout(nodes, per)), [], (maxdop, nodes, per))

    def test_above_guidance_fires(self):
        rows = run(16, layout(1, 16))
        self.assertEqual(rows, [["16", "16", 1, 16, 16, 16, 8,
                                 "above the recommended value for this layout"]])
        rows = run(16, layout(2, 20))
        self.assertEqual(recommended(rows), 10)
        self.assertEqual(rows[0][7], "above the recommended value for this layout")

    def test_zero_fires_only_when_all_schedulers_exceed_guidance(self):
        # Small box: 0 = 4 schedulers, which is at or under the guidance, so clean.
        self.assertEqual(run(0, layout(1, 4)), [])
        self.assertEqual(run(0, layout(1, 8)), [])
        rows = run(0, layout(1, 12))
        self.assertEqual(rows[0][0], "0")
        self.assertIn("every scheduler up to 64, across NUMA nodes", rows[0][7])

    def test_zero_is_capped_at_64(self):
        # Learn: 0 uses the available processors up to 64. The effective value is capped,
        # and a box with more than 64 schedulers still fires (64 > any recommended value).
        self.assertIn("THEN 64", S37["sql"])
        rows = run(0, layout(2, 64))
        self.assertEqual(rows[0][5:7], [128, 16])
        self.assertIn("up to 64", rows[0][7])
        rows = run(0, layout(4, 40))
        self.assertEqual(rows[0][5:7], [160, 16])

    def test_value_above_scheduler_count_acts_as_scheduler_count(self):
        # Learn: a value greater than the available processors uses the available count.
        self.assertEqual(run(64, layout(1, 6)), [])
        self.assertEqual(recommended(run(64, layout(1, 12))), 8)

    def test_dac_and_offline_nodes_left_out(self):
        nodes = [(0, "ONLINE", 8), (1, "OFFLINE", 64), (2, "IDLE", 0), DAC]
        rows = run(0, nodes)
        self.assertEqual(rows, [])  # one usable 8-scheduler node, 0 = 8 = guidance
        rows = run(0, [(0, "ONLINE", 12), (1, "OFFLINE", 12), DAC])
        self.assertEqual(rows[0][2:7], [1, 12, 12, 12, 8])
        # Idle and idle-ready nodes with schedulers still count.
        rows = run(0, [(0, "IDLE", 20), (1, "IDLE_READY, THREAD_RESOURCES_LOW", 20), DAC])
        self.assertEqual(rows[0][2:7], [2, 20, 20, 40, 10])

    def test_uneven_nodes_use_smallest_per_node_guidance(self):
        # Review r1: the guidance is applied to each node and the smallest result is used,
        # so a value that fits the largest node but not a smaller one is not clean.
        rows = run(12, [(0, "ONLINE", 24), (1, "ONLINE", 18), DAC])  # 12 and 9 -> 9
        self.assertEqual(rows[0][2:7], [2, 18, 24, 42, 9])
        self.assertEqual(run(9, [(0, "ONLINE", 24), (1, "ONLINE", 18), DAC]), [])
        rows = run(12, [(0, "ONLINE", 8), (1, "ONLINE", 16), DAC])  # 8 and 16 -> 8
        self.assertEqual(rows[0][2:7], [2, 8, 16, 24, 8])
        self.assertEqual(run(8, [(0, "ONLINE", 8), (1, "ONLINE", 16), DAC]), [])
        # Not MIN(schedulers) then the table: 16 and 17 schedulers give 16 and 8 -> 8,
        # while the table on MIN (16) would allow 16.
        rows = run(16, [(0, "ONLINE", 16), (1, "ONLINE", 17), DAC])
        self.assertEqual(recommended(rows), 8)

    def test_pending_reconfigure_shown(self):
        rows = run(0, layout(1, 16), cfg=8)
        self.assertEqual(rows[0][:2], ["0", "8"])
        # Judged on the value in use, so a configured-but-pending good value still fires,
        # and a pending bad value on a good in-use value does not.
        self.assertEqual(run(8, layout(1, 16), cfg=0), [])

    def test_unknowns_never_clean(self):
        rows = run(None, layout(1, 16), setting=False)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:2], ["unknown", "unknown"])
        self.assertIn("no max degree of parallelism value", rows[0][7])
        rows = run(None, layout(1, 16))  # row present, NULL value
        self.assertEqual(rows[0][0], "unknown")
        for nodes in ([], [DAC], [(0, "OFFLINE", 8)], [(0, "ONLINE", 0)]):
            rows = run(8, nodes)
            self.assertEqual(len(rows), 1, nodes)
            self.assertIsNone(rows[0][6], nodes)
            self.assertIn("no online node with schedulers", rows[0][7])

    def test_coalesce_not_isnull(self):
        self.assertNotIn("ISNULL", S37["sql"].upper())

    def test_reads_only_documented_sources(self):
        sql = S37["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.\w+", sql)), {"sys.configurations", "sys.dm_os_nodes"})
        self.assertIn("SERVERPROPERTY('ProductMajorVersion')", sql)
        self.assertIn("name = 'max degree of parallelism'", sql)

    def test_advice_owner_first_and_hedged(self):
        fix = re.sub(r"\s+", " ", S37["fix"])
        self.assertTrue(fix.startswith("Treat Microsoft's value as a starting point to test, not a rule"))
        for phrase in ("agree any change with the workload owner first", "measure before and after",
                       "applies the guidance to each node and uses the smallest result",
                       "database scoped configuration", "Resource Governor", "Query Store hints",
                       "cost threshold for parallelism (S07)", "record the current value",
                       "no restart is needed", "clears the plan cache", "DBCC CHECKDB",
                       "waiting for RECONFIGURE", "leaves out the DAC node",
                       "does not measure parallelism waits"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("workload owner first"), fix.index("If approved"))
        self.assertLess(fix.index("record the current value"), fix.index("sp_configure"))
        for bad in ("immediately", "always set", "set it to 1", "restart the"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S37"]
        self.assertLessEqual(len(text), 220)
        self.assertIn("may", text)
        self.assertIn("testing with the workload owner", text)
        for over in ("data loss", "will fail", "corrupt"):
            self.assertNotIn(over, text.lower())

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S37"], [])
        self.assertNotIn("S37", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S37"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-03 01:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        def as_text(rows):  # the runner stores every value as text; sqlcmd prints NULL
            return [["NULL" if v is None else str(v) for v in r] for r in rows]

        def statuses(before, after):
            items = compare(res(as_text(before)), res(as_text(after)))["items"]
            return [x["status"] for x in items if x["check"] == "S37"]

        zero = run(0, layout(1, 16))
        sixteen = run(16, layout(1, 16))
        unknown = run(None, layout(1, 16), setting=False)
        self.assertEqual(statuses(zero, []), ["fixed"])
        self.assertEqual(statuses([], zero), ["new"])
        for before, after in ((zero, sixteen), (zero, unknown), (unknown, zero)):
            self.assertEqual(statuses(before, after), ["changed"], (before, after))

    def test_readme_and_sources_cited(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S37 |", readme)
        self.assertNotIn("S37 has offline tests only so far", readme)
        self.assertIn("lab proof 14", readme)
        self.assertIn("proves only the branch the lab server is on", readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)
        for slug in ("configure-the-max-degree-of-parallelism-server-configuration-option",
                     "sys-dm-os-nodes-transact-sql"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)

    def test_sample_has_real_s37_result(self):
        # Lab run 2026-12-04: 2 NUMA nodes, 16 schedulers, MAXDOP 0 -> one row, recommended 8.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s37 = sample["results"]["server"]["S37"]
        self.assertNotIn("error", s37)
        self.assertEqual(len(s37["rows"]), 1)
        self.assertEqual(s37["rows"][0][3], "8")


if __name__ == "__main__":
    unittest.main()
