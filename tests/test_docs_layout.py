"""Offline tests: the README stays a short front page and the detail pages stay complete and linked."""
import os
import re
import unittest

from kit_docs import PAGES, ROOT
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS


def read(page):
    with open(os.path.join(ROOT, page), encoding="utf-8") as f:
        return f.read()


def prose(text):
    return re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)


def anchors(text):
    ids = set(re.findall(r'<a id="([^"]+)"', text))
    for title in re.findall(r"^#{1,6} (.+)$", prose(text), flags=re.M):
        ids.add(re.sub(r"[^\w\- ]", "", title.lower()).strip().replace(" ", "-"))
    return ids


class DocsLayoutTests(unittest.TestCase):
    def test_readme_is_a_short_front_page(self):
        readme = read("README.md")
        self.assertLess(readme.count("\n"), 260)
        heads = re.findall(r"^## (.+)$", prose(readme), flags=re.M)
        self.assertEqual(heads[0], "Quick start")
        self.assertLess(heads.index("Quick start"), heads.index("What it checks"))
        self.assertNotRegex(readme, r"(?m)^\| [SD]\d\d")

    def test_every_check_is_listed_once_with_a_section_or_dash(self):
        page = read("docs/checks.md")
        listed = []
        for row in re.findall(r"^\| ([SD]\d\d[^|]*) \|", page, flags=re.M):
            listed += re.findall(r"[SD]\d\d", row)
        self.assertEqual(sorted(listed), sorted(c["id"] for c in SERVER_CHECKS + DB_CHECKS))

    def test_relative_links_and_anchors_exist(self):
        for page in (*PAGES, "docs/run-the-collector.md"):
            text = read(page)
            here = os.path.dirname(os.path.join(ROOT, page))
            for target in re.findall(r"\]\(([^)\s]+)\)", prose(text)):
                if target.startswith("https://"):
                    continue
                path, _, anchor = target.partition("#")
                full = os.path.join(here, path) if path else os.path.join(ROOT, page)
                self.assertTrue(os.path.exists(full), f"{page}: {target}")
                if anchor:
                    with open(full, encoding="utf-8") as f:
                        self.assertIn(anchor, anchors(f.read()), f"{page}: {target}")

    def test_guide_leaves_the_terms_of_an_order_to_its_papers(self):
        # Many readers never order anything, and a buyer could hold us to this public text.
        guide = " ".join(read("docs/run-the-collector.md").split())
        self.assertNotRegex(guide, r"(?i)fix scripts?\b|\bwe (?:will|can|send)\b|\bsend us\b")
        self.assertIn("the email about your order says which files to send", guide)
        self.assertIn("statement of work say what you get", guide)


if __name__ == "__main__":
    unittest.main()
