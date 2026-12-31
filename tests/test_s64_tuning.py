"""S64: server tuning options away from their defaults (packet size, query governor, memory, connections).

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the per-option
defaults, the concern, pending and note columns and the fail-closed unknown row, not SQL Server
execution. Lab proof 37 checks the reader's rows against sa's own read on a real container.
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

S64 = next(c for c in SERVER_CHECKS if c["id"] == "S64")
# Documented defaults (Microsoft Learn, Server configuration options).
DEFAULTS = {"network packet size (B)": 4096, "query governor cost limit": 0, "query wait (s)": -1,
            "min memory per query (KB)": 1024, "index create memory (KB)": 0, "user connections": 0}
OPTS = list(DEFAULTS)
# is_dynamic as SQL Server reports it (user connections is static, RR); the check reads the column.
DYN = {"network packet size (B)": 1, "query governor cost limit": 1, "query wait (s)": 1,
       "min memory per query (KB)": 1, "index create memory (KB)": 1, "user connections": 0}
NOTE_DEFAULT = "default in use; the configured value is not in use yet"
NOTE_PACKET = ("packet size differs from the default 4096 bytes; Microsoft says the default is best for most "
               "applications, and clients can request their own size")
NOTE_GOVERNOR = ("query governor on: a query whose estimated cost is above this value is not allowed to run "
                 "(SET QUERY_GOVERNOR_COST_LIMIT changes it for one connection)")
NOTE_WAIT = ("fixed wait in seconds for query memory instead of the default -1 (25 times the estimated query "
             "cost); Microsoft does not recommend changing it")
NOTE_MINMEM = ("minimum memory grant differs from the default 1024 KB; Microsoft warns that too high a value, "
               "especially on a busy server, can make queries wait for memory")
NOTE_INDEX = ("fixed initial memory for index-creation sorts instead of the default 0 (self-configuring); "
              "Microsoft says the default usually works")
NOTE_CONN = ("connection cap: once this many user connections are open, new connections get an error until "
             "one closes; the default 0 allows the maximum 32,767")
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown",
           "unknown: network packet size, query governor cost limit, query wait, min memory per query, "
           "index create memory or user connections has no sys.configurations row"]


def run(values=None, missing=(), extra=()):
    """values: {name: (in_use, cfg)}; every other option is at its default. missing: names left out."""
    values = values or {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        # Neighbours S56/S58 own; never listed by S64.
        con.execute("INSERT INTO sys.configurations VALUES ('max worker threads', 512, 512, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('fill factor (%)', 90, 0, 0)")
        for name in OPTS:
            if name in missing:
                continue
            in_use, cfg = values.get(name, (DEFAULTS[name], DEFAULTS[name]))
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (name, cfg, in_use, DYN[name]))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S64["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S64CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S64["sql"])
        self.assertEqual(S64["severity"], "medium")
        self.assertEqual(S64["area"], "Configuration")
        self.assertIn(S64["area"], AREA_RANK)
        self.assertEqual(S64["cols"], ["option", "value_in_use", "configured", "default_value", "concern",
                                       "pending", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S64"), 1)
        self.assertNotIn("S64", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S64"], ["option"])
        self.assertNotIn("S64", CAPPED)
        self.assertEqual(S64["unjudged"]["col"], "value_in_use")
        self.assertEqual(S64["unjudged"]["value"], "unknown")
        self.assertTrue(S64["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S64["sql"])), {"configurations"})
        self.assertNotRegex(S64["sql"], r"SELECT\s+\*")
        self.assertNotIn("dm_", S64["sql"])

    def test_no_overlap_with_s56_s58(self):
        for name in ("priority boost", "lightweight pooling", "max worker threads", "affinity", "fill factor"):
            self.assertNotIn(f"'{name}", S64["sql"])

    def test_all_defaults_is_clean(self):
        self.assertEqual(run(), [])

    def test_each_option_listed_with_its_default(self):
        cases = {"network packet size (B)": (8192, NOTE_PACKET), "query governor cost limit": (300, NOTE_GOVERNOR),
                 "query wait (s)": (30, NOTE_WAIT), "min memory per query (KB)": (2048, NOTE_MINMEM),
                 "index create memory (KB)": (4096, NOTE_INDEX), "user connections": (500, NOTE_CONN)}
        for name, (v, note) in cases.items():
            concern = "medium" if name == "user connections" else "low"
            self.assertEqual(run({name: (v, v)}),
                             [[name, str(v), str(v), str(DEFAULTS[name]), concern, "none", note]], name)

    def test_query_wait_zero_is_not_default(self):
        # The default is -1, so 0 (no wait) is listed and -1 is not.
        self.assertEqual(run({"query wait (s)": (0, 0)})[0][:4], ["query wait (s)", "0", "0", "-1"])
        self.assertEqual(run({"query wait (s)": (-1, -1)}), [])

    def test_min_memory_1024_is_default_and_zero_like_values_listed(self):
        self.assertEqual(run({"min memory per query (KB)": (1024, 1024)}), [])
        self.assertEqual(run({"min memory per query (KB)": (512, 512)})[0][:4],
                         ["min memory per query (KB)", "512", "512", "1024"])

    def test_packet_size_4096_is_default_and_lower_listed(self):
        self.assertEqual(run({"network packet size (B)": (4096, 4096)}), [])
        self.assertEqual(run({"network packet size (B)": (512, 512)})[0][1], "512")

    def test_pending_reconfigure_and_restart(self):
        # The lab fixture: user connections 500 configured, 0 in use (static).
        self.assertEqual(run({"user connections": (0, 500)}),
                         [["user connections", "0", "500", "0", "medium", RESTART, NOTE_DEFAULT]])
        self.assertEqual(run({"network packet size (B)": (4096, 8192)}),
                         [["network packet size (B)", "4096", "8192", "4096", "low", RECONF, NOTE_DEFAULT]])
        # Set now, configured back to the default: the row stays and says what is still in use.
        self.assertEqual(run({"user connections": (500, 0)}),
                         [["user connections", "500", "0", "0", "medium", RESTART, NOTE_CONN]])
        self.assertEqual(run({"query wait (s)": (30, -1)}),
                         [["query wait (s)", "30", "-1", "-1", "low", RECONF, NOTE_WAIT]])

    def test_lab_fixture_rows_sorted(self):
        rows = run({"network packet size (B)": (8192, 8192), "user connections": (0, 500)})
        self.assertEqual([r[0] for r in rows], ["network packet size (B)", "user connections"])

    def test_other_options_never_listed(self):
        rows = run(extra=[("user connectionsx", 9, 9, 0), ("network packet size", 1, 1, 1),
                          ("query wait", 5, 5, 1)])
        self.assertEqual(rows, [])

    def test_missing_option_is_unknown(self):
        for name in OPTS:
            self.assertEqual(run(missing=[name]), [UNKNOWN], name)
        rows = run({"user connections": (500, 500)}, missing=["query wait (s)"])
        self.assertEqual(rows[0], UNKNOWN)
        self.assertEqual(len(rows), 2)

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(missing=["user connections"])), S64, "master")
        self.assertEqual(res, {"error": S64["unjudged"]["error"]})
        rows = run({"user connections": (500, 500)})
        self.assertEqual(run_check(Conn(rows), S64, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        rows = run({n: (7, 8) for n in OPTS})
        self.assertEqual(len(rows), 6)
        for r in rows:
            self.assertRegex(r[1], r"^-?\d+$")
            self.assertRegex(r[3], r"^-?\d+$")

    def test_impact_line(self):
        text = IMPACT["S64"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("These server tuning settings can", "often set on purpose", "check each with its owner"):
            self.assertIn(phrase, text)
        # IMPACT must stay true for every row branch, including pending-only rows and the unknown
        # sentinel alone (an option missing while the others sit at their defaults), so it describes
        # what the settings can do and never claims an observed deviation or a waiting change.
        for bad in ("must", "will fail", "is wrong", "differ", "change waiting", "are set", "is set"):
            self.assertNotIn(bad, text)

    def test_impact_branches_that_claim_no_deviation_exist(self):
        # The branches the neutral IMPACT wording has to cover.
        for name in OPTS:
            self.assertEqual(run(missing=[name]), [UNKNOWN], name)
        self.assertEqual(run({"user connections": (0, 500)})[0][1], "0")

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S64["fix"])
        order = ["usually changed on purpose",
                 "ask the server owner why each listed option was set before changing anything",
                 "The concern column ranks each row",
                 "peak number of user connections",
                 "do not set it too high",
                 "refuses queries by estimated cost",
                 "does not recommend changing query wait",
                 "RESOURCE_SEMAPHORE",
                 "self-configuring default usually works",
                 "default is best for most applications",
                 "16,383 bytes",
                 "record the current value and value in use first",
                 "test against the real workload",
                 "in an agreed window",
                 "RECONFIGURE",
                 "Change one option at a time",
                 "service restart",
                 "it does not read the workload"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "restart the service now", "always", "immediately"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S64"') - 2600:src.index('"id": "S64"')]
        for page in ("server-configuration-options-sql-server",
                     "configure-the-network-packet-size-server-configuration-option",
                     "configure-the-query-governor-cost-limit-server-configuration-option",
                     "configure-the-query-wait-server-configuration-option",
                     "configure-the-min-memory-per-query-server-configuration-option",
                     "configure-the-index-create-memory-server-configuration-option",
                     "configure-the-user-connections-server-configuration-option"):
            self.assertIn("learn.microsoft.com/sql/database-engine/configure-windows/" + page, block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S64 | Server tuning options away from their defaults", readme)
        s64 = readme[readme.index("S64 (medium) reads"):readme.index("S65 (medium) reads")]
        self.assertIn("(which the reader already reads; no new grant)", s64)
        self.assertIn("Lab proof 37 (`lab/seed-tuning.sql`, `lab/assert-tuning.py`)", s64)
        self.assertIn("(default `-1`, 25 times the estimated query cost)", s64)
        self.assertIn("The sample report shows the lab result: S64 lists `network packet size (B)` and `user connections` only.", s64)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 67)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S64 uses only sys.configurations, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S64", f.read())

    def test_sample_has_real_s64_result(self):
        # Lab run 2026-12-06: packet size 8192 in use; user connections 500 configured, pending a restart.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s64 = json.load(f)["results"]["server"]["S64"]
        self.assertNotIn("error", s64)
        self.assertEqual([r[:4] for r in s64["rows"]], [["network packet size (B)", "8192", "8192", "4096"],
                                                        ["user connections", "0", "500", "0"]])

    def test_compare_keys_on_option(self):
        def res(s64):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S64"] = s64
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S64")
        uc_pending = ["user connections", "0", "500", "0", "medium", RESTART, NOTE_DEFAULT]
        uc = ["user connections", "500", "500", "0", "medium", "none", NOTE_CONN]
        pk = ["network packet size (B)", "8192", "8192", "4096", "low", "none", NOTE_PACKET]
        self.assertEqual(st(res({"rows": [uc_pending]}), res({"rows": [uc]})), ["changed"])
        self.assertEqual(st(res({"rows": [uc, pk]}), res({"rows": [uc]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [pk]})), ["new"])
        self.assertEqual(st(res({"rows": [uc]}), res({"error": S64["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
