"""D12 (stale statistics / AUTO_UPDATE_STATISTICS OFF): shape, threshold and advice.

Offline only: these tests prove the query text, the threshold arithmetic and the
report/compare wiring. The lab (lab/seed-stats.sql, lab/assert-stats.py) proves the
SQL runs as the reader login.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlhc.checks import DB_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import findings_of, guard, render_markdown  # noqa: E402
from sqlhc.summary import IMPACT  # noqa: E402


def d12():
    return next(c for c in DB_CHECKS if c["id"] == "D12")


def threshold(n):
    """Microsoft's SQL Server 2016+ (compat 130) auto-update threshold, as D12 encodes it."""
    if n <= 500:
        return 500
    return min(500 + 0.20 * n, math.sqrt(1000 * n))


def fake():
    from test_sqlhc import ReportTests    # the suite's shared fake run (database "Shop")
    return ReportTests().fake()


class D12ShapeTests(unittest.TestCase):
    def test_passes_guard_and_shape(self):
        c = d12()
        guard(c["sql"])
        self.assertEqual(c["cols"], ["issue", "table", "statistic", "last_updated", "rows_at_update",
                                     "modifications"])
        self.assertEqual((c["area"], c["severity"]), ("Performance", "low"))
        self.assertIn("D12", IMPACT)

    def test_sql_reads_documented_sources(self):
        sql = " ".join(d12()["sql"].split())
        self.assertIn("OUTER APPLY sys.dm_db_stats_properties(s.object_id, s.stats_id) p", sql)
        self.assertIn("d.database_id = DB_ID() AND d.is_auto_update_stats_on = 0", sql)
        self.assertIn("t.is_ms_shipped = 0 AND t.is_memory_optimized = 0", sql)
        self.assertIn("st.last_updated < DATEADD(day, -7, GETDATE())", sql)
        self.assertIn("SELECT TOP (50)", sql)

    def test_empty_rowset_is_counted_not_hidden(self):
        # dm_db_stats_properties returns NO row (not an error) when the login may not view the
        # statistics object, so OUTER APPLY + p.stats_id IS NULL must surface as 'not readable'.
        sql = " ".join(d12()["sql"].split())
        self.assertIn("'statistics not readable by this login'", sql)
        self.assertIn("WHERE st.p_stats_id IS NULL HAVING COUNT(st.stats_name) > 0", sql)
        self.assertIn("st.p_stats_id IS NOT NULL AND st.last_updated IS NOT NULL", sql)
        self.assertNotIn("CROSS APPLY", sql)

    def test_threshold_matches_microsoft_formula(self):
        sql = " ".join(d12()["sql"].split())
        self.assertIn("CASE WHEN st.stats_rows <= 500 THEN 500", sql)
        self.assertIn("WHEN 500 + 0.20 * st.stats_rows < SQRT(1000.0 * st.stats_rows) "
                      "THEN 500 + 0.20 * st.stats_rows ELSE SQRT(1000.0 * st.stats_rows) END", sql)
        self.assertIn("st.modification_counter >=", sql)
        # Below compatibility 130 the engine waits for 500 + 20 %: never flag before that.
        self.assertIn("WHEN (SELECT d.compatibility_level FROM sys.databases d WHERE d.database_id = DB_ID()) "
                      "< 130 THEN 500 + 0.20 * st.stats_rows WHEN 500 + 0.20", sql)
        self.assertLess(sql.index("< 130 THEN"), sql.index("SQRT(1000.0"))
        # Microsoft Learn's worked example: 2,000,000 rows -> 44,721 modifications.
        self.assertEqual(int(threshold(2_000_000)), 44_721)
        self.assertEqual(threshold(100), 500)
        self.assertEqual(threshold(1000), 700)          # 500 + 20 % is the smaller one here
        self.assertEqual(int(threshold(10_000)), 2500)   # 500 + 2000 = 2500 < sqrt(1e7) = 3162

    def test_norecompute_is_named(self):
        self.assertIn("'stale (NORECOMPUTE)'", d12()["sql"])


class D12AdviceTests(unittest.TestCase):
    def test_advice_is_conservative(self):
        fix = d12()["fix"]
        self.assertTrue(fix.startswith("Agree any change with the database owner first."))
        for phrase in ("ask why", "vendor", "in a change window", "can be harmless if nothing reads it",
                       "in a quiet window", "FULLSCAN reads every row", "recompile",
                       "there is no undo for a statistics update", "ask before you change it",
                       "turns them back on", "unknown, not clean",
                       "do not add the reader to db_owner or db_ddladmin",
                       "A top-50 list is not a full inventory."):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("database owner first"), fix.index("SET AUTO_UPDATE_STATISTICS ON"))
        for bad in ("sp_updatestats", "<db>", "\\\n", "\n"):
            self.assertNotIn(bad, fix)


class D12ReportTests(unittest.TestCase):
    ROW = ["stale", "dbo.Orders", "IX_Orders_Date", "2026-11-01 03:00:00", "10000", "4000"]

    def test_finding_and_summary(self):
        data = fake()
        data["results"]["db"]["Shop"]["D12"] = {"rows": [self.ROW]}
        self.assertIn("D12", [f[0]["id"] for f in findings_of(data)])
        md, _, errors = render_markdown(data)
        self.assertEqual(errors, [])
        self.assertIn(IMPACT["D12"], md)

    def test_compare_keys_and_cap(self):
        self.assertEqual(KEY_COLS["D12"], ["issue", "table", "statistic"])
        self.assertEqual(CAPPED["D12"], 50)
        before, after = fake(), fake()
        before["results"]["db"]["Shop"]["D12"] = {"rows": [self.ROW]}
        after["results"]["db"]["Shop"]["D12"] = {"rows": [self.ROW[:5] + ["6000"]]}
        items = [x for x in compare(before, after)["items"] if x["check"] == "D12"]
        self.assertEqual([x["status"] for x in items], ["changed"])
        after["results"]["db"]["Shop"]["D12"] = {"rows": []}
        items = [x for x in compare(before, after)["items"] if x["check"] == "D12"]
        self.assertEqual([x["status"] for x in items], ["fixed"])

    def test_database_level_rows_do_not_collide(self):
        before, after = fake(), fake()
        off = ["AUTO_UPDATE_STATISTICS OFF", "", "", "", "", ""]
        unread = ["statistics not readable by this login", "", "", "", "12", ""]
        before["results"]["db"]["Shop"]["D12"] = {"rows": [off, unread]}
        after["results"]["db"]["Shop"]["D12"] = {"rows": [unread[:4] + ["9", ""]]}
        items = [x for x in compare(before, after)["items"] if x["check"] == "D12"]
        # OFF row gone = fixed; not-readable count 12 -> 9 = changed detail, same item.
        self.assertEqual(sorted(x["status"] for x in items), ["changed", "fixed"])

    def test_unreadable_side_makes_stale_unknown_not_fixed_or_new(self):
        unread = ["statistics not readable by this login", "", "", "", "4", ""]
        nr = ["stale (NORECOMPUTE)"] + self.ROW[1:]
        for b_rows, a_rows in (([self.ROW, nr], [unread]), ([unread], [self.ROW, nr])):
            before, after = fake(), fake()
            before["results"]["db"]["Shop"]["D12"] = {"rows": b_rows}
            after["results"]["db"]["Shop"]["D12"] = {"rows": a_rows}
            items = [x for x in compare(before, after)["items"] if x["check"] == "D12"]
            stale = [x for x in items if (x["before"] or x["after"])[0].startswith("stale")]
            self.assertEqual([x["status"] for x in stale], ["unknown", "unknown"])
            self.assertTrue(all("could not be read" in x["reason"] for x in stale))
            # the marker row itself is still a real new/fixed item
            self.assertIn([x["status"] for x in items if x not in stale][0], ("new", "fixed"))

    def test_off_row_stays_exact_when_stats_unreadable(self):
        off = ["AUTO_UPDATE_STATISTICS OFF", "", "", "", "", ""]
        unread = ["statistics not readable by this login", "", "", "", "4", ""]
        before, after = fake(), fake()
        before["results"]["db"]["Shop"]["D12"] = {"rows": [off, unread]}
        after["results"]["db"]["Shop"]["D12"] = {"rows": [unread]}
        st = {x["before"][0]: x["status"] for x in compare(before, after)["items"]
              if x["check"] == "D12" and x["before"]}
        self.assertEqual(st["AUTO_UPDATE_STATISTICS OFF"], "fixed")

    def test_unreadable_only_summary_does_not_overclaim(self):
        data = fake()
        data["results"]["db"]["Shop"]["D12"] = {"rows": [["statistics not readable by this login",
                                                          "", "", "", "4", ""]]}
        md, _, _ = render_markdown(data)
        self.assertIn("or this login could not read some statistics", md)
        self.assertIn("could not read some statistics", IMPACT["D12"])


if __name__ == "__main__":
    unittest.main()
