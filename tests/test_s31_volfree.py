"""S31: volumes holding data or log files with under 15% free space.

Offline proof only: the SQL has not run on a real SQL Server in this test.
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, WINDOWED, compare  # noqa: E402
from sqlhc.runner import findings_of, guard, render_markdown, rows_of  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S31 = next(c for c in SERVER_CHECKS if c["id"] == "S31")


def run(rows, started="2026-11-29 14:00:00"):
    server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
    server["S01"] = {"rows": [["16.0.1", "RTM", "Developer", "4", "8000", "300"]]}
    server["S31"] = {"rows": rows}
    return {"tool": "sqlhc", "version": "x", "server": "lab", "started": started, "secs": 1.0,
            "probe": {}, "powerful": [], "dbs": [], "skipped_dbs": [],
            "results": {"server": server, "db": {}}, "full_query_text": False}


ROW = ["D:\\", "500.0", "40.2", "8.0", "3", "1", "2"]


class S31CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S31["sql"])
        self.assertEqual(S31["severity"], "medium")
        self.assertEqual(S31["area"], "Configuration")
        self.assertIn(S31["area"], AREA_RANK)
        self.assertEqual(S31["cols"], ["volume", "total_gb", "free_gb", "free_pct",
                                       "data_files", "log_files", "databases"])

    def test_listed_once_in_server_checks(self):
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids.count("S31"), 1)
        self.assertLess(ids.index("S29"), ids.index("S31"))

    def test_one_select_expression_per_column(self):
        sql = S31["sql"]
        select_list = sql.split("FROM sys.master_files", 1)[0]
        select_list = select_list.replace("SELECT TOP (20) ", "", 1)
        select_list = re.sub(r"N?'(?:[^']|'')*'", "''", select_list)  # commas/parens in literals
        # Split on top-level commas only.
        depth, parts, cur = 0, [], ""
        for ch in select_list:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        self.assertEqual(len(parts), len(S31["cols"]))

    def test_reads_only_expected_sources(self):
        sql = S31["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", sql)), {"master_files", "dm_os_volume_stats"})
        self.assertIn("CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) vs", sql)
        self.assertNotIn("msdb", sql)
        self.assertNotRegex(sql, r"SELECT\s+\*")
        # No file paths, volume GUIDs or volume labels reach the report.
        for col in ("physical_name", "logical_volume_name", "file_system_type"):
            self.assertNotIn(col, sql)
        select_list = sql.split("FROM sys.master_files", 1)[0]
        self.assertNotIn("volume_id", select_list)

    def test_data_and_log_files_only(self):
        sql = S31["sql"]
        self.assertIn("WHERE mf.type IN (0, 1) AND vs.total_bytes > 0", sql)  # ROWS, LOG; no /0

    def test_one_row_per_volume_and_threshold(self):
        sql = S31["sql"]
        self.assertIn("GROUP BY vs.volume_mount_point, vs.volume_id, vs.total_bytes", sql)
        # Integer compare, cautious side (least free reading), strict < 15%.
        self.assertIn("HAVING CAST(MIN(vs.available_bytes) AS decimal(38,0)) * 100 < "
                      "CAST(MAX(vs.total_bytes) AS decimal(38,0)) * 15", sql)
        self.assertTrue(sql.rstrip().endswith("ORDER BY 100.0 * MIN(vs.available_bytes) / MAX(vs.total_bytes)"))
        self.assertIn("TOP (20)", sql)
        self.assertEqual(CAPPED["S31"], 20)

    def test_threshold_math_cannot_overflow(self):
        # bigint * 100 overflows above ~9.2e16 bytes; the HAVING widens both sides first.
        bigint_max = 2 ** 63 - 1
        having = S31["sql"].split("HAVING", 1)[1].split("ORDER BY", 1)[0]
        self.assertNotIn("MIN(vs.available_bytes) * 100", having)
        self.assertNotIn("MAX(vs.total_bytes) * 15", having)
        self.assertEqual(having.count("AS decimal(38,0)) * "), 2)
        self.assertLess(bigint_max * 100, 10 ** 38)  # decimal(38,0) holds every product
        self.assertGreater(10 ** 17 * 100, bigint_max)  # a plain bigint product would not

    def test_linux_null_mount_point_labelled_with_size(self):
        # Microsoft Learn: volume_mount_point returns NULL on Linux and can be an empty string.
        # The label carries the size so two Linux volumes of different size stay apart:
        # rounded GB for reading, plus the exact total_bytes the query groups by.
        self.assertIn("ISNULL(NULLIF(vs.volume_mount_point, N''),\n  N'(not reported, ' + "
                      "CAST(CAST(vs.total_bytes / 1073741824.0 AS decimal(12,1)) AS nvarchar(20)) + N' GB, '\n"
                      "  + CAST(vs.total_bytes AS nvarchar(20)) + N' bytes)')",
                      S31["sql"])
        # bigint max has 19 digits (20 with a sign), so nvarchar(20) never truncates it.
        self.assertLessEqual(len(str(-(2 ** 63))), 20)
        # vs.total_bytes is in GROUP BY, so the label may use it without an aggregate.
        self.assertIn("vs.total_bytes", S31["sql"].split("GROUP BY", 1)[1].split("HAVING", 1)[0])

    def test_same_size_linux_merge_is_disclosed(self):
        fix = S31["fix"]
        self.assertIn("volumes of the same size share one row (lowest free space shown)", fix)
        self.assertIn("check each volume's free space on the host itself", fix)
        self.assertNotIn("match the volume by its size", fix)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        self.assertIn("Volumes of the same size then share one row", readme)
        self.assertIn("S31 has been run in the lab container", readme)

    def test_threshold_semantics_in_python(self):
        # Mirror of the HAVING clause on sample values: 15% exactly is not a finding.
        def flagged(avail, total):
            return avail * 100 < total * 15
        self.assertTrue(flagged(149, 1000))
        self.assertFalse(flagged(150, 1000))
        self.assertFalse(flagged(900, 1000))
        self.assertTrue(flagged(0, 1000))

    def test_advice_never_destructive(self):
        fix = S31["fix"]
        self.assertTrue(fix.startswith("Do not free space by deleting files, shrinking data files or "
                                       "switching databases to SIMPLE recovery"))
        self.assertIn("can make a restore impossible", fix)
        self.assertIn("one reading at one moment", fix)
        self.assertIn("first ask the volume's owner", fix)
        self.assertIn("owner-approved, tested maintenance window", fix)
        self.assertIn("free-space alert", fix)
        self.assertIn("On Linux the mount point is not reported", fix)
        # Ask-first comes before any change.
        self.assertLess(fix.index("first ask the volume's owner"), fix.index("add capacity"))
        for bad in ("DBCC SHRINK", "SHRINKFILE", "SHRINKDATABASE", "SET RECOVERY SIMPLE", "DROP ",
                    "TRUNCATE", "xp_cmdshell", "del ", "rm "):
            self.assertNotIn(bad, fix)

    def test_impact_hedged(self):
        text = IMPACT["S31"]
        self.assertIn("under 15% free space when checked", text)
        self.assertIn("with its owner before deleting or shrinking anything", text)
        self.assertNotIn("will fill", text)
        self.assertNotIn("is full", text)

    def test_compare_keys_capped_and_vanish_is_unknown(self):
        self.assertEqual(KEY_COLS["S31"], ["volume"])
        self.assertIn("one reading", WINDOWED["S31"])
        items = [x for x in compare(run([ROW]), run([]))["items"] if x["check"] == "S31"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "unknown")
        # Less free space on the same volume is a changed detail, not fixed + new.
        later = ROW[:2] + ["20.0", "4.0"] + ROW[4:]
        items = [x for x in compare(run([ROW]), run([later]))["items"] if x["check"] == "S31"]
        self.assertEqual([x["status"] for x in items], ["changed"])
        # A resized mounted volume still under 15% is changed, not new + unknown.
        resized = ["D:\\", "600.0", "60.0", "10.0"] + ROW[4:]
        items = [x for x in compare(run([ROW]), run([resized]))["items"] if x["check"] == "S31"]
        self.assertEqual([x["status"] for x in items], ["changed"])
        # Two Linux volumes (no mount point) stay apart by the size in their label.
        a = ["(not reported, 100.0 GB, 107374182400 bytes)", "100.0", "5.0", "5.0", "1", "1", "1"]
        b = ["(not reported, 250.0 GB, 268435456000 bytes)", "250.0", "10.0", "4.0", "2", "0", "1"]
        items = [x for x in compare(run([a, b]), run([a, b]))["items"] if x["check"] == "S31"]
        self.assertEqual(sorted(x["status"] for x in items), ["unchanged", "unchanged"])
        # A resized Linux volume is new + unknown, never fixed.
        a2 = ["(not reported, 120.0 GB, 128849018880 bytes)", "120.0", "6.0", "5.0", "1", "1", "1"]
        items = [x for x in compare(run([a]), run([a2]))["items"] if x["check"] == "S31"]
        self.assertEqual(sorted(x["status"] for x in items), ["new", "unknown"])

    def test_linux_sizes_that_round_alike_keep_separate_identity(self):
        # SQL groups by exact total_bytes; two volumes of 100.04 GB and 100.01 GB both
        # display as 100.0 GB, so the compare identity must carry the exact bytes too.
        gib = 1073741824
        size_a, size_b = int(100.04 * gib), int(100.01 * gib)
        self.assertNotEqual(size_a, size_b)
        self.assertEqual(f"{size_a / gib:.1f}", f"{size_b / gib:.1f}")  # same rounded label

        # The SQL label (the compare key) must carry the exact, unrounded GROUP BY value.
        label_sql = S31["sql"].split("CAST(MAX(vs.total_bytes)", 1)[0]
        self.assertIn("CAST(vs.total_bytes AS nvarchar(20)) + N' bytes)'", label_sql)

        def label(n):  # mirror of the SQL fallback label
            return f"(not reported, {n / gib:.1f} GB, {n} bytes)"

        a = [label(size_a), "100.0", "5.0", "5.0", "1", "1", "1"]
        b = [label(size_b), "100.0", "12.0", "12.0", "1", "0", "1"]
        self.assertNotEqual(a[0], b[0])
        # Both present in both runs: two unchanged items, not one conflated row.
        items = [x for x in compare(run([a, b]), run([a, b]))["items"] if x["check"] == "S31"]
        self.assertEqual(sorted(x["status"] for x in items), ["unchanged", "unchanged"])
        # Volume a recovers, b stays: a is unknown (windowed), b unchanged; b's reading is
        # never attributed to a as a "changed" detail.
        items = [x for x in compare(run([a, b]), run([b]))["items"] if x["check"] == "S31"]
        self.assertEqual(sorted(x["status"] for x in items), ["unchanged", "unknown"])
        self.assertNotIn("changed", [x["status"] for x in items])
        # Only b appears later: new, not a change to a.
        items = [x for x in compare(run([a]), run([b]))["items"] if x["check"] == "S31"]
        self.assertEqual(sorted(x["status"] for x in items), ["new", "unknown"])

    def test_sqlcmd_output_parses_to_seven_columns(self):
        out = ("/var/opt/mssql/\x1f120.0\x1f12.5\x1f10.4\x1f6\x1f6\x1f6\n"
               "(not reported, 50.0 GB, 53687091200 bytes)\x1f50.0\x1f2.0\x1f4.0\x1f1\x1f0\x1f1\n"
               "\n(2 rows affected)\n")
        d = [0]
        rows = rows_of(out, len(S31["cols"]), d)
        self.assertEqual(d[0], 0)
        self.assertEqual(rows[1], ["(not reported, 50.0 GB, 53687091200 bytes)", "50.0", "2.0", "4.0",
                                   "1", "0", "1"])

    def test_sample_has_real_s31_result(self):
        # Lab run 2026-12-04 on the DemoShop container: S31 ran and found no low-space volume.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        self.assertNotIn("error", sample["results"]["server"]["S31"])
        self.assertEqual(sample["results"]["server"]["S31"]["rows"], [])

    def test_finding_renders_in_report(self):
        data = run([ROW])
        self.assertEqual([f[0]["id"] for f in findings_of(data)], ["S31"])
        md, counts, _ = render_markdown(data)
        self.assertEqual(counts, {"high": 0, "medium": 1, "low": 0})
        self.assertIn("S31 [MEDIUM] Volumes holding data or log files", md)
        self.assertIn("40.2", md)
        self.assertIn(IMPACT["S31"], md)

    def test_error_is_not_a_finding(self):
        data = run([])
        data["results"]["server"]["S31"] = {"error": "permission denied"}
        self.assertEqual([f[0]["id"] for f in findings_of(data)], [])


if __name__ == "__main__":
    unittest.main()
