"""S69: remote login timeout 0, or access check cache bucket count or quota not 0, or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake sys.configurations
table (attached as schema "sys"). This proves the row filter, the pending and note columns and the
fail-closed unknown row, not SQL Server execution. Lab proof 43 checks the reader's rows against sa's
own read on a real container.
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

S69 = next(c for c in SERVER_CHECKS if c["id"] == "S69")
TIMEOUT, BUCKETS, QUOTA = "remote login timeout (s)", "access check cache bucket count", "access check cache quota"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_CACHE_DEFAULT = "0 (SQL Server manages it) in use; the configured value is not in use yet"
NOTE_BUCKETS = ("number of hash buckets of the access check result cache set by hand (0 lets SQL Server manage "
                "it; on SQL Server 2016 and later that means 256); Microsoft recommends changing it only when "
                "Microsoft support directs, with bucket count to quota at 1:4; may be deliberate")
NOTE_QUOTA = ("number of entries the access check result cache holds set by hand (0 lets SQL Server manage it; "
              "on SQL Server 2016 and later that means 1,024); Microsoft recommends changing it only when "
              "Microsoft support directs, with bucket count to quota at 1:4; may be deliberate")
NOTE_ZERO = ("remote login timeout 0: logins this server makes to linked servers wait without a time-out, unless "
             "a linked server sets its own connect timeout, so an unreachable remote server can hold the "
             "session; the default is 10 seconds; may be deliberate")
NOTE_TIMEOUT_PENDING = "time-out in use; the configured 0 (no time-out) is not in use yet"
NOTE_UNK = ("unknown: remote login timeout (s), access check cache bucket count or access check cache quota has "
            "no single sys.configurations row, or a value outside the minimum and maximum on its own row")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", NOTE_UNK]
MAXINT = 2147483647
# (minimum, maximum) as a current SQL Server reports them in sys.configurations. The check reads the
# row's own columns, so tests vary them through run(ranges=...).
RANGES = {TIMEOUT: (0, MAXINT), BUCKETS: (0, 65536), QUOTA: (0, MAXINT)}


def run(timeout=(10, 10), buckets=(0, 0), quota=(0, 0), dyn=1, skip=(), extra=(), ranges=None):
    """Each option is (value_in_use, value). skip leaves an option out; extra adds raw rows
    (name, value, value_in_use, is_dynamic[, minimum, maximum]); ranges overrides (minimum, maximum)."""
    rng = dict(RANGES, **(ranges or {}))
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)")
        # Neighbouring options other checks own; S69 must never read them.
        con.execute("INSERT INTO sys.configurations VALUES ('remote query timeout (s)', 0, 0, 1, 0, 2147483647)")
        con.execute("INSERT INTO sys.configurations VALUES ('remote access', 1, 1, 0, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('remote proc trans', 1, 1, 1, 0, 1)")
        for name, (iu, cfg) in ((TIMEOUT, timeout), (BUCKETS, buckets), (QUOTA, quota)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)",
                            (name, cfg, iu, dyn) + tuple(rng[name]))
        for row in extra:
            if len(row) == 4:
                row = tuple(row) + tuple(rng.get(row[0], (0, MAXINT)))
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S69["sql"]).fetchall()]


def trow(iu, cfg, pending, note):
    return [TIMEOUT, str(iu), str(cfg), "10", pending, note]


def brow(iu, cfg, pending, note):
    return [BUCKETS, str(iu), str(cfg), "0", pending, note]


def qrow(iu, cfg, pending, note):
    return [QUOTA, str(iu), str(cfg), "0", pending, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        # Other timeouts (remote query timeout 0) are S67's and never listed here.
        self.assertEqual(run(extra=[("remote login timeout ", 0, 0, 1)]), [])

    def test_lab_fixture(self):
        # Lab proof 43: remote login timeout 0, bucket count 256, quota 1024.
        self.assertEqual(run(timeout=(0, 0), buckets=(256, 256), quota=(1024, 1024)), [
            brow(256, 256, "none", NOTE_BUCKETS),
            qrow(1024, 1024, "none", NOTE_QUOTA),
            trow(0, 0, "none", NOTE_ZERO),
        ])

    def test_timeout_only_and_non_default_nonzero_not_listed(self):
        self.assertEqual(run(timeout=(0, 0)), [trow(0, 0, "none", NOTE_ZERO)])
        # A non-zero value other than 10 is a time-out; S69 lists only 0.
        for v in (1, 5, 20, 600, MAXINT):
            self.assertEqual(run(timeout=(v, v)), [], v)

    def test_timeout_pending_both_ways(self):
        self.assertEqual(run(timeout=(10, 0)), [trow(10, 0, RECONF, NOTE_TIMEOUT_PENDING)])
        self.assertEqual(run(timeout=(0, 10)), [trow(0, 10, RECONF, NOTE_ZERO)])
        self.assertEqual(run(timeout=(10, 0), dyn=0), [trow(10, 0, RESTART, NOTE_TIMEOUT_PENDING)])

    def test_cache_options_alone_and_boundaries(self):
        self.assertEqual(run(buckets=(512, 512)), [brow(512, 512, "none", NOTE_BUCKETS)])
        self.assertEqual(run(buckets=(16384, 16384)), [brow(16384, 16384, "none", NOTE_BUCKETS)])
        self.assertEqual(run(buckets=(16385, 16385)), [brow(16385, 16385, "none", NOTE_BUCKETS)])
        self.assertEqual(run(buckets=(65536, 65536)), [brow(65536, 65536, "none", NOTE_BUCKETS)])
        self.assertEqual(run(quota=(2048, 2048)), [qrow(2048, 2048, "none", NOTE_QUOTA)])
        self.assertEqual(run(quota=(MAXINT, MAXINT)), [qrow(MAXINT, MAXINT, "none", NOTE_QUOTA)])
        self.assertEqual(run(quota=(1, 1)), [qrow(1, 1, "none", NOTE_QUOTA)])

    def test_cache_pending_both_ways(self):
        self.assertEqual(run(buckets=(0, 256)), [brow(0, 256, RECONF, NOTE_CACHE_DEFAULT)])
        self.assertEqual(run(buckets=(256, 0)), [brow(256, 0, RECONF, NOTE_BUCKETS)])
        self.assertEqual(run(quota=(0, 1024)), [qrow(0, 1024, RECONF, NOTE_CACHE_DEFAULT)])
        self.assertEqual(run(quota=(1024, 0)), [qrow(1024, 0, RECONF, NOTE_QUOTA)])
        self.assertEqual(run(quota=(0, 1024), dyn=0), [qrow(0, 1024, RESTART, NOTE_CACHE_DEFAULT)])

    def test_unknown_when_missing(self):
        for name in (TIMEOUT, BUCKETS, QUOTA):
            self.assertEqual(run(skip=(name,)), [UNKNOWN], name)
        self.assertEqual(run(skip=(TIMEOUT, BUCKETS, QUOTA)), [UNKNOWN])
        # Valid rows of the other options are still listed next to the unknown row.
        self.assertEqual(run(skip=(BUCKETS,), timeout=(0, 0)), [UNKNOWN, trow(0, 0, "none", NOTE_ZERO)])

    def test_range_comes_from_the_row(self):
        # No hard-coded maximum: the same value is judged or not judged by the row's own maximum.
        self.assertNotIn("16384", S69["sql"])
        self.assertNotIn("65536", S69["sql"])
        self.assertNotIn(str(MAXINT), S69["sql"])
        self.assertIn("BETWEEN b.lo AND b.hi", S69["sql"])
        small = {BUCKETS: (0, 16384)}
        self.assertEqual(run(buckets=(16384, 16384), ranges=small), [brow(16384, 16384, "none", NOTE_BUCKETS)])
        for v in ((16385, 16385), (0, 16385), (16385, 0)):
            self.assertEqual(run(buckets=v, ranges=small), [UNKNOWN], v)
        self.assertEqual(run(buckets=(65537, 65537)), [UNKNOWN])
        self.assertEqual(run(quota=(1024, 1024), ranges={QUOTA: (0, 1023)}), [UNKNOWN])
        self.assertEqual(run(timeout=(0, 0), ranges={TIMEOUT: (1, MAXINT)}), [UNKNOWN])
        self.assertEqual(run(timeout=(600, 600), ranges={TIMEOUT: (0, 599)}), [UNKNOWN])
        # A NULL minimum or maximum is never a pass.
        for name, kw in ((BUCKETS, {"buckets": (256, 256)}), (QUOTA, {}), (TIMEOUT, {"timeout": (0, 0)})):
            for r in ((None, 65536), (0, None)):
                self.assertEqual(run(ranges={name: r}, **kw), [UNKNOWN], (name, r))
        res = run_check(Conn(run(buckets=(16385, 16385), ranges=small)), S69, "master")
        self.assertEqual(res, {"error": S69["unjudged"]["error"]})
        res = run_check(Conn(run(buckets=(65536, 65536))), S69, "master")
        self.assertEqual(res["rows"], [brow(65536, 65536, "none", NOTE_BUCKETS)])

    def test_unknown_when_out_of_range(self):
        for kw in ({"timeout": (-1, 10)}, {"timeout": (10, MAXINT + 1)}, {"buckets": (65537, 0)},
                   {"buckets": (0, -1)}, {"quota": (MAXINT + 1, 0)}, {"quota": (0, -5)}):
            rows = run(**kw)
            self.assertIn(UNKNOWN, rows, kw)
            # The out-of-range option itself is never listed as a judged row.
            self.assertEqual([r for r in rows if r != UNKNOWN], [], kw)

    def test_unknown_when_duplicate_or_null(self):
        # A valid row plus an out-of-range, NULL or second valid duplicate must not pass clean.
        for extra in ([(TIMEOUT, -1, -1, 1)], [(TIMEOUT, None, None, 1)], [(TIMEOUT, 10, 10, 1)],
                      [(BUCKETS, 99999, 99999, 1)], [(BUCKETS, None, None, 1)], [(BUCKETS, 0, 0, 1)],
                      [(QUOTA, -1, -1, 1)], [(QUOTA, None, None, 1)], [(QUOTA, 0, 0, 1)]):
            self.assertIn(UNKNOWN, run(extra=extra), extra)
        self.assertEqual(run(skip=(QUOTA,), extra=[(QUOTA, None, None, 1)]), [UNKNOWN])

    def test_ordered_by_option(self):
        rows = run(timeout=(0, 0), buckets=(256, 256), quota=(1024, 1024))
        self.assertEqual([r[0] for r in rows], [BUCKETS, QUOTA, TIMEOUT])

    def test_run_check_turns_unknown_into_not_judged(self):
        res = run_check(Conn(run(skip=(TIMEOUT,))), S69, "master")
        self.assertEqual(res, {"error": S69["unjudged"]["error"]})
        res = run_check(Conn(run(timeout=(0, 0))), S69, "master")
        self.assertNotIn("error", res)
        self.assertEqual(len(res["rows"]), 1)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(S69["cols"], ["option", "value_in_use", "configured", "default_value", "pending", "note"])
        self.assertEqual(S69["severity"], "low")
        self.assertEqual(S69["area"], "Configuration")
        self.assertIn(S69["area"], AREA_RANK)
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S69") + 1], "S70")
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        guard(S69["sql"])

    def test_reads_only_configurations(self):
        sources = set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S69["sql"]))
        self.assertEqual(sources, {"sys.configurations"})
        for word in ("sp_configure", "RECONFIGURE ", "EXEC", "INSERT", "UPDATE", "sys.servers"):
            self.assertNotIn(word, S69["sql"].replace("RECONFIGURE'", ""))

    def test_options_not_repeated_from_other_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S69":
                for name in ("remote login timeout", "access check cache"):
                    self.assertNotIn(name, c["sql"], c["id"])
        for other in ("remote query timeout", "remote access", "remote proc trans", "user options"):
            self.assertNotIn(other, S69["sql"], other)

    def test_compare_key_and_impact(self):
        self.assertEqual(KEY_COLS["S69"], ["option"])
        self.assertNotIn("S69", CAPPED)
        text = IMPACT["S69"]
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 220)
        self.assertIn("check each with its owner", text)

    def test_compare_pending_change_is_changed(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S69"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(res(before), res(after))["items"] if x["check"] == "S69")
        pend = trow(10, 0, RECONF, NOTE_TIMEOUT_PENDING)
        done = trow(0, 0, "none", NOTE_ZERO)
        b = brow(256, 256, "none", NOTE_BUCKETS)
        self.assertEqual(st([pend], [done]), ["changed"])
        self.assertEqual(st([pend, b], [done]), ["changed", "fixed"])
        self.assertEqual(st([], [b]), ["new"])

    def test_fix_is_conservative(self):
        fix = re.sub(r"\s+", " ", S69["fix"])
        for phrase in ("ask the server owner why", "record the current value and value in use first",
                       "agreed window", "only when Microsoft support directs", "1:4",
                       "connect timeout", "longer than the slowest expected remote login",
                       "advanced options", "without a restart", "Change one option at a time"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner why"), fix.index("sp_configure '<option>'"))
        self.assertNotIn("WITH OVERRIDE", fix)

    def test_readme(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S69 | `remote login timeout (s)` 0", readme)
        for phrase in ("S69 (low) reads the server options", "Lab proof 43", "lab/seed-loginacc.sql",
                       "lab/assert-loginacc.py", "The sample report shows the lab result: S69 lists",
                       f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", "stored as a check error (not judged)"):
            self.assertIn(phrase, readme, phrase)

    def test_sample_has_real_s69_result(self):
        # Lab run 2026-12-06 (proof 43): remote login timeout 0, access check cache 256 / 1024.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s69 = json.load(f)["results"]["server"]["S69"]
        self.assertNotIn("error", s69)
        self.assertEqual([(r[0], r[1], r[2]) for r in s69["rows"]], [('access check cache bucket count', '256', '256'), ('access check cache quota', '1024', '1024'), ('remote login timeout (s)', '0', '0')])

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("S69", text)
        self.assertNotIn("access check cache", text)


if __name__ == "__main__":
    unittest.main()
