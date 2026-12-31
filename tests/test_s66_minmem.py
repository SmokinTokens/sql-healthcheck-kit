"""S66: min server memory set (equal to or within 10% of max server memory is medium), or cursor
threshold away from the default -1, or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the concern,
pending and note columns and the fail-closed unknown row, not SQL Server execution. Lab proof 40
checks the reader's rows against sa's own read on a real container.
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
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S66 = next(c for c in SERVER_CHECKS if c["id"] == "S66")
MIN, MAX, CT = "min server memory (MB)", "max server memory (MB)", "cursor threshold"
BIG = 2147483647
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_NEAR = ("minimum equal to or within 10% of max server memory (in use or configured): if applied and "
             "reached, SQL Server does not free memory below the minimum, so it can give back little memory; "
             "Microsoft does not recommend setting them the same or near the same; actual memory pressure is "
             "not checked")
NOTE_MIN_DEFAULT = ("configured value not in use yet; the value in use (0, 8 or 16) is the default or "
                    "a very small minimum")
NOTE_MIN_SET = ("minimum set: SQL Server is not guaranteed to reach it, but once reached it does not free memory "
                "below it unless the value is lowered; often set on purpose, for example on a virtual machine or "
                "with several instances")
NOTE_CT_DEFAULT = "default -1 in use; the configured value is not in use yet"
NOTE_CT_ZERO = ("cursor threshold 0: every API server cursor keyset is built asynchronously; Microsoft says small "
                "result sets are better built synchronously")
NOTE_CT_SET = ("API server cursor keysets estimated above this many rows are built asynchronously; Microsoft says "
               "not to set it too low, as small result sets are better built synchronously; may be deliberate")
NOTE_UNK = ("unknown: min server memory (MB), max server memory (MB) or cursor threshold has no "
            "sys.configurations row, or a value outside its documented range")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown",
           NOTE_UNK]


def run(mn=(0, 0), mx=(BIG, BIG), ct=(-1, -1), dyn=1, skip=(), names=None, extra=()):
    """mn/mx/ct are (value_in_use, value). skip leaves an option out; names renames options."""
    names = names or {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', 3, 3, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('blocked process threshold (s)', 4, 4, 1)")
        for name, (iu, cfg) in ((MIN, mn), (MAX, mx), (CT, ct)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (names.get(name, name), cfg, iu, dyn))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S66["sql"]).fetchall()]


def minrow(iu, cfg, mx_iu, mx_cfg, concern, pending, note):
    return [MIN, str(iu), str(cfg), "0", str(mx_iu), str(mx_cfg), concern, pending, note]


def ctrow(iu, cfg, pending, note):
    return [CT, str(iu), str(cfg), "-1", "n/a", "n/a", "low", pending, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S66CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S66["sql"])
        self.assertEqual(S66["severity"], "medium")
        self.assertEqual(S66["area"], "Configuration")
        self.assertIn(S66["area"], AREA_RANK)
        self.assertEqual(S66["cols"], ["option", "value_in_use", "configured", "default_value",
                                       "max_memory_in_use", "max_memory_configured", "concern", "pending",
                                       "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S66"), 1)
        self.assertNotIn("S66", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S66"], ["option"])
        self.assertNotIn("S66", CAPPED)
        self.assertEqual(S66["unjudged"]["col"], "value_in_use")
        self.assertEqual(S66["unjudged"]["value"], "unknown")
        self.assertTrue(S66["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S66["sql"])), {"configurations"})
        self.assertNotRegex(S66["sql"], r"SELECT\s+\*")

    def test_not_a_duplicate_of_other_option_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S66":
                self.assertNotIn("min server memory", c["sql"], c["id"])
                self.assertNotIn("cursor threshold", c["sql"], c["id"])

    def test_defaults_are_clean(self):
        self.assertEqual(run(), [])
        # The default configured 0 may show as 8 or 16 in value_in_use (Microsoft Learn).
        self.assertEqual(run(mn=(16, 0)), [])
        self.assertEqual(run(mn=(8, 0)), [])
        self.assertEqual(run(mn=(16, 0), mx=(4096, 4096)), [])

    def test_lab_fixture(self):
        # Lab proof 40: min 512 and cursor threshold 1000, both in use and configured; max at default.
        self.assertEqual(run(mn=(512, 512), ct=(1000, 1000)),
                         [ctrow(1000, 1000, "none", NOTE_CT_SET),
                          minrow(512, 512, BIG, BIG, "low", "none", NOTE_MIN_SET)])

    def test_min_near_max_is_medium(self):
        self.assertEqual(run(mn=(8192, 8192), mx=(8192, 8192)),
                         [minrow(8192, 8192, 8192, 8192, "medium", "none", NOTE_NEAR)])
        # Within 10%: 9000 of 10000 is medium; 8999 of 10000 is low.
        self.assertEqual(run(mn=(9000, 9000), mx=(10000, 10000))[0][6], "medium")
        self.assertEqual(run(mn=(8999, 8999), mx=(10000, 10000))[0][6], "low")
        self.assertEqual(run(mn=(8999, 8999), mx=(10000, 10000))[0][8], NOTE_MIN_SET)
        # Min above max (SQL Server refuses it, but judge what is read): medium.
        self.assertEqual(run(mn=(12000, 12000), mx=(10000, 10000))[0][6], "medium")

    def test_configured_near_max_is_medium(self):
        # A configured minimum waiting for RECONFIGURE that would be near max is medium already.
        self.assertEqual(run(mn=(0, 9500), mx=(10000, 10000)),
                         [minrow(0, 9500, 10000, 10000, "medium", RECONF, NOTE_NEAR)])
        # Max configured lower and waiting: near the configured max is medium too.
        self.assertEqual(run(mn=(4000, 4000), mx=(BIG, 4096))[0][6], "medium")
        # Max configured 0 means the default; never divide or compare against 0.
        self.assertEqual(run(mn=(4000, 4000), mx=(BIG, 0))[0][6], "low")

    def test_pending_changes(self):
        self.assertEqual(run(mn=(0, 512)), [minrow(0, 512, BIG, BIG, "low", RECONF, NOTE_MIN_DEFAULT)])
        self.assertEqual(run(mn=(16, 512)), [minrow(16, 512, BIG, BIG, "low", RECONF, NOTE_MIN_DEFAULT)])
        self.assertEqual(run(mn=(512, 0)), [minrow(512, 0, BIG, BIG, "low", RECONF, NOTE_MIN_SET)])
        self.assertEqual(run(ct=(-1, 1000)), [ctrow(-1, 1000, RECONF, NOTE_CT_DEFAULT)])
        self.assertEqual(run(ct=(1000, -1)), [ctrow(1000, -1, RECONF, NOTE_CT_SET)])
        self.assertEqual(run(ct=(0, 0)), [ctrow(0, 0, "none", NOTE_CT_ZERO)])

    def test_pending_reads_is_dynamic(self):
        self.assertEqual(run(ct=(-1, 1000), dyn=0), [ctrow(-1, 1000, RESTART, NOTE_CT_DEFAULT)])
        self.assertEqual(run(mn=(0, 512), dyn=0)[0][7], RESTART)

    def test_small_in_use_exempt_only_when_configured_zero(self):
        # Review r1: in use 16 or 8 counts as the default only when configured 0. In use 16 with
        # configured 8 and max 16 means the minimum in use equals the maximum: medium, not default.
        self.assertEqual(run(mn=(16, 8), mx=(16, 16)),
                         [minrow(16, 8, 16, 16, "medium", RECONF, NOTE_NEAR)])
        self.assertEqual(run(mn=(16, 16), mx=(16, 16))[0][6], "medium")
        # Small explicit minimum far from max: low, pending, the not-yet-in-use note.
        self.assertEqual(run(mn=(16, 8)), [minrow(16, 8, BIG, BIG, "low", RECONF, NOTE_MIN_DEFAULT)])
        # Configured 0 with each documented in-use form stays clean, even with max at its minimum 16.
        for iu in (0, 8, 16):
            self.assertEqual(run(mn=(iu, 0), mx=(16, 16)), [], iu)

    def test_near_note_is_conditional(self):
        # Review r1: the note must not claim the OS lacks room; it states the release limit if applied
        # and reached, and that memory pressure is not checked. Active and pending-only rows alike.
        for mn in ((9500, 9500), (0, 9500)):
            row = run(mn=mn, mx=(10000, 10000))[0]
            self.assertEqual(row[8], NOTE_NEAR, mn)
        self.assertIn("if applied and reached", NOTE_NEAR)
        self.assertIn("actual memory pressure is not checked", NOTE_NEAR)
        self.assertNotIn("little room", NOTE_NEAR)
        self.assertNotIn("little room", S66["fix"])
        self.assertNotIn("little room", IMPACT["S66"])

    def test_min_sixteen_configured_is_listed(self):
        # A configured 16 is a set value, not the default 0.
        self.assertEqual(run(mn=(16, 16)), [minrow(16, 16, BIG, BIG, "low", "none", NOTE_MIN_SET)])

    def test_out_of_range_is_unknown(self):
        for kw in ({"mn": (-1, -1)}, {"mn": (BIG + 1, 512)}, {"mx": (15, 15)}, {"mx": (BIG, 8)},
                   {"ct": (-2, -2)}, {"ct": (BIG + 1, -1)}):
            rows = run(**kw)
            self.assertIn(UNKNOWN, rows, kw)

    def test_missing_option_is_unknown(self):
        for name in (MIN, MAX, CT):
            self.assertEqual(run(skip=(name,)), [UNKNOWN], name)
        # The other row is still listed next to the unknown row when one option is missing.
        self.assertEqual(run(ct=(1000, 1000), skip=(MAX,)), [UNKNOWN, ctrow(1000, 1000, "none", NOTE_CT_SET)])

    def test_duplicate_option_row_is_unknown(self):
        rows = run(extra=((MIN, 512, 512, 1),))
        self.assertIn(UNKNOWN, rows)

    def test_near_name_never_matches(self):
        self.assertEqual(run(names={CT: "cursor threshold "}), [UNKNOWN])
        self.assertEqual(run(names={MIN: "min server memory"}), [UNKNOWN])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(skip=(CT,))), S66, "master")
        self.assertEqual(res, {"error": S66["unjudged"]["error"]})
        rows = run(mn=(512, 512), ct=(1000, 1000))
        self.assertEqual(run_check(Conn(rows), S66, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for mn in ((0, 0), (16, 0), (16, 16), (512, 512), (0, 512), (9000, 9000)):
            for mx in ((BIG, BIG), (10000, 10000), (BIG, 0), (16, 16)):
                for ct in ((-1, -1), (0, 0), (1000, -1)):
                    for r in run(mn=mn, mx=mx, ct=ct):
                        self.assertNotEqual(r[1], "unknown", r)
                        self.assertRegex(r[1], r"\A-?[0-9]+\Z")
                        self.assertIn(r[6], ("medium", "low"))

    def test_impact_line(self):
        text = IMPACT["S66"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        # Describes the settings, not an observed state, so it stays true for every branch, including
        # pending-only and unknown rows.
        for phrase in ("can limit how much memory SQL Server gives back", "cursor threshold", "often set on purpose",
                       "check each with its owner"):
            self.assertIn(phrase, text)
        for bad in ("is causing", "always", "is on", "is set", "has a change waiting", "are starving"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S66["fix"])
        order = ["ask the server owner why",
                 "within 10% of max server memory (medium)",
                 "same or near the same",
                 "does not free memory below it",
                 "Agree a lower minimum with the owner",
                 "On a virtual machine, check with the host owner first",
                 "no change is needed if the owner confirms it",
                 "Cursor threshold (low) affects API server cursors only",
                 "not to set it too low",
                 "only if the owner confirms",
                 "record the current value",
                 "in an agreed window",
                 "sp_configure '<option>', <value>; RECONFIGURE;",
                 "without a restart",
                 "Change one option at a time",
                 "This check reads sys.configurations only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "KILL", "restart the service", "DROP", "always set", "set it to 0"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S66"') - 2200:src.index('"id": "S66"')]
        self.assertIn("configure-windows/server-memory-server-configuration-options", block)
        self.assertIn("configure-windows/configure-the-cursor-threshold-server-configuration-option", block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S66 |", readme)
        self.assertIn("Lab proof 40 (`lab/seed-minmem.sql`, `lab/assert-minmem.py`)", readme)
        self.assertIn("server-memory-server-configuration-options", readme)
        self.assertIn("configure-the-cursor-threshold-server-configuration-option", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("The sample report shows the lab result: S66 lists `cursor threshold` and `min server memory (MB)` only.", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 70)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S66", f.read())

    def test_sample_has_real_s66_result(self):
        # Lab run 2026-12-06: cursor threshold 1000 and min server memory 512 MB, both low.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s66 = json.load(f)["results"]["server"]["S66"]
        self.assertNotIn("error", s66)
        self.assertEqual([(r[0], r[1], r[2], r[6]) for r in s66["rows"]],
                         [("cursor threshold", "1000", "1000", "low"), ("min server memory (MB)", "512", "512", "low")])

    def test_compare_keyed_on_option(self):
        def res(s66):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S66"] = s66
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S66")
        m512 = minrow(512, 512, BIG, BIG, "low", "none", NOTE_MIN_SET)
        m_near = minrow(9500, 9500, 10000, 10000, "medium", "none", NOTE_NEAR)
        c1000 = ctrow(1000, 1000, "none", NOTE_CT_SET)
        self.assertEqual(st(res({"rows": [m512]}), res({"rows": [m_near]})), ["changed"])
        self.assertEqual(st(res({"rows": [m512, c1000]}), res({"rows": [m512]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [c1000]})), ["new"])
        self.assertEqual(st(res({"rows": [m512]}), res({"error": S66["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
