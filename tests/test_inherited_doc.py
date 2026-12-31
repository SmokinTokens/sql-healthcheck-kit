"""Offline tests: docs/inherited-sql-server.md stays in step with the checks, the commands and the other pages."""
import os
import re
import unittest

from kit_docs import ROOT
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS
from test_docs_layout import anchors, prose, read

PAGE = "docs/inherited-sql-server.md"
CHECKS = {c["id"]: c for c in SERVER_CHECKS + DB_CHECKS}


class InheritedDocTests(unittest.TestCase):
    def setUp(self):
        self.text = read(PAGE)

    def test_counts_and_ids_match_the_kit(self):
        # The counts of the lab run on 28 December 2026 hold for the checks of that day. When a check is
        # added, run the lab again or say in the page that the run had fewer. Do not only raise a number.
        flat = " ".join(self.text.split())
        found = re.findall(r"(\d+) checks|\ball (\d+) gave", flat)
        self.assertEqual({int(a or b) for a, b in found}, {len(CHECKS)})
        self.assertLessEqual(set(re.findall(r"\b[SD]\d+\b", self.text)), set(CHECKS))

    def test_printed_queries_are_the_shipped_ones(self):
        blocks = re.findall(r"^```sql\n-- ([SD]\d\d)\n(.*?)^```", self.text, flags=re.M | re.S)
        self.assertEqual([cid for cid, _ in blocks], ["S02", "S08"])
        self.assertEqual(self.text.count("```sql"), len(blocks))
        for cid, sql in blocks:
            self.assertEqual(sql.split(), CHECKS[cid]["sql"].split(), cid)

    def test_commands_are_the_ones_of_the_other_pages(self):
        known = "\n".join(read(p) for p in ("README.md", "docs/run-the-collector.md", "docs/compare.md", "docs/lab.md"))
        known = {" ".join(ln.split("#")[0].split()) for ln in known.splitlines()}
        blocks = "".join(re.findall(r"^```sh\n(.*?)^```", self.text, flags=re.M | re.S))
        lines = [" ".join(ln.split("#")[0].split()) for ln in blocks.splitlines()]
        for line in filter(None, lines):
            self.assertIn(line, known)
        # The steps that a reader needs, in order. Cleanup of the password comes before the last admin step.
        steps = ("read -rs HC_PW", "sqlcmd -S myserver -E -i sql/grant-reader.sql", "export SQLCMDPASSWORD",
                 "python3 -m sqlhc --server", "python3 -m sqlhc.label", "unset HC_PW SQLCMDPASSWORD",
                 "sqlcmd -S myserver -E -i sql/remove-reader.sql", "python3 -m sqlhc.compare", "docker pull",
                 "bash lab/run-lab.sh", "docker rm -f")
        self.assertEqual([s for ln in lines for s in steps if ln.startswith(s)], list(steps))

    def test_relative_links_and_anchors_exist(self):
        targets = [t for t in re.findall(r"\]\(([^)\s]+)\)", prose(self.text)) if not t.startswith("https://")]
        self.assertTrue(targets)
        for target in targets:
            path, _, anchor = target.partition("#")
            full = os.path.normpath(os.path.join(ROOT, "docs", path))
            self.assertTrue(os.path.exists(full), target)
            if anchor:
                self.assertIn(anchor, anchors(read(os.path.relpath(full, ROOT))), target)
        self.assertIn("](inherited-sql-server.md)", read("docs/checks.md"))


if __name__ == "__main__":
    unittest.main()
