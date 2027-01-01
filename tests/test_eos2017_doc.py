"""Offline tests: docs/sql-server-2017-end-of-support.md stays in step with the checks and the other pages."""
import os
import re
import unittest

from kit_docs import ROOT
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS
from test_docs_layout import anchors, prose, read

PAGE = "docs/sql-server-2017-end-of-support.md"
CHECKS = {c["id"]: c for c in SERVER_CHECKS + DB_CHECKS}


def inline_queries(text):
    """Inline code in the prose that starts like a query."""
    return re.findall(r"(?i)`\s*((?:SELECT|WITH|EXEC(?:UTE)?|DECLARE)\s[^`]*)`", prose(text))


class Eos2017DocTests(unittest.TestCase):
    def setUp(self):
        self.text = read(PAGE)
        self.flat = " ".join(self.text.split())

    def test_counts_and_ids_match_the_kit(self):
        # The counts of the lab run on 28 December 2026 hold for the checks of that day. When a check is
        # added, run the lab again or say in the page that the run had fewer. Do not only raise a number.
        self.assertEqual({int(n) for n in re.findall(r"(\d+) checks", self.flat)}, {len(CHECKS)})
        self.assertIn("On 28 December 2026, 81 of the 84 checks gave the expected answer", self.flat)
        ids = set(re.findall(r"\b[SD]\d+\b", self.text))
        self.assertTrue(ids)
        self.assertLessEqual(ids, set(CHECKS))

    def test_printed_queries_are_the_shipped_ones(self):
        blocks = re.findall(r"^```sql\n-- ([SD]\d\d)\n(.*?)^```", self.text, flags=re.M | re.S)
        self.assertEqual([cid for cid, _ in blocks], ["S01", "S23", "D07"])
        self.assertEqual(self.text.count("```"), 2 * len(blocks))
        for cid, sql in blocks:
            self.assertEqual(sql.split(), CHECKS[cid]["sql"].split(), cid)
        self.assertEqual(inline_queries(self.text), [])
        self.assertEqual(inline_queries("Run `SELECT 1` now.\n"), ["SELECT 1"])  # the guard does see one

    def test_end_date_is_the_one_that_s35_uses(self):
        self.assertIn("SELECT 14, 'SQL Server 2017', 20221011, 20271012,", CHECKS["S35"]["sql"])
        self.assertIn("[ends on 12 October 2027](", self.flat)
        self.assertIn("Mainstream support [ended in October 2022](", self.flat)

    def test_checks_not_judged_on_2017_match_the_kit(self):
        # S72 and S74 say so in the catalog. S75 has no such entry; its settings are missing on 2017 too.
        absent = {cid for cid, c in CHECKS.items() if 14 in c.get("absent_on", {}).get("majors", ())}
        self.assertEqual(absent, {"S72", "S74"})
        self.assertIn("S72, S74 and S75 are not judged", self.flat)

    def test_relative_links_and_anchors_exist(self):
        targets = re.findall(r"\]\(([^)\s]+)\)", prose(self.text))
        inside = [t for t in targets if not t.startswith("https://")]
        self.assertTrue(inside)
        for target in inside:
            path, _, anchor = target.partition("#")
            full = os.path.normpath(os.path.join(ROOT, "docs", path))
            self.assertTrue(os.path.exists(full), target)
            if anchor:
                self.assertIn(anchor, anchors(read(os.path.relpath(full, ROOT))), target)
        self.assertIn("](sql-server-2017-end-of-support.md)", read("docs/checks.md"))

    def test_outside_links_go_to_microsoft_only(self):
        # Each one is there as a source. Whether the page supports the sentence needs a reader, not a test.
        outside = [t for t in re.findall(r"\]\(([^)\s]+)\)", prose(self.text)) if "://" in t]
        self.assertTrue(outside)
        for target in outside:
            self.assertRegex(target, r"^https://(learn|support)\.microsoft\.com/en-us/")


if __name__ == "__main__":
    unittest.main()
