"""Offline tests: a new reader can get the kit from the README, and its "Tested on" part stays true."""
import json
import os
import re
import unittest

from kit_docs import ROOT
from sqlhc import __version__
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS

CHECKS = {c["id"]: c for c in SERVER_CHECKS + DB_CHECKS}


def read(page):
    with open(os.path.join(ROOT, page), encoding="utf-8") as f:
        return f.read()


def section(text, title):
    m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, flags=re.M | re.S)
    if not m:
        raise AssertionError(f"README.md has no '## {title}' section")
    return m.group(1)


def commands(text):
    """The lines of all shell blocks, in page order."""
    blocks = re.findall(r"^ *```sh\n(.*?)^ *```", text, flags=re.M | re.S)
    return [ln.strip() for b in blocks for ln in b.splitlines() if ln.strip()]


class GetTheKitTests(unittest.TestCase):
    def setUp(self):
        self.start = section(read("README.md"), "Quick start")
        self.cmds = commands(self.start)

    def first(self, pattern):
        for i, ln in enumerate(self.cmds):
            if re.search(pattern, ln):
                return i
        raise AssertionError(f"no command in Quick start matches {pattern!r}")

    def test_download_comes_before_any_file_of_the_kit(self):
        uses_kit = self.first(r"\bsql/|-m sqlhc")
        self.assertLess(self.first(r"^curl .*\.zip$"), self.first(r"^python3 -m zipfile -e "))
        self.assertLess(self.first(r"^python3 -m zipfile -e "), self.first(r"^cd "))
        self.assertLess(self.first(r"^cd "), uses_kit)
        self.assertEqual(self.cmds[uses_kit].split("#")[0].strip(), "python3 -m sqlhc --help")

    def test_named_version_is_the_version_of_this_kit(self):
        # The page of a release must fetch that release. Change README.md with sqlhc/__init__.py.
        for what in (r"/archive/refs/tags/v([\w.]+?)\.zip", r"^cd sql-healthcheck-kit-(\S+)",
                     r"git clone .*--branch v(\S+)"):
            found = re.findall(what, "\n".join(self.cmds) + "\n" + self.start, flags=re.M)
            self.assertTrue(found, what)
            self.assertEqual(set(found), {__version__}, what)

    def test_other_pages_name_the_version_of_this_kit(self):
        for page, what in (("docs/windows.md", r"git clone --branch v(\S+)"),
                           ("docs/windows.md", r"The kit, release (\S+) or newer"),
                           (".github/ISSUE_TEMPLATE/check-idea.yml", r'placeholder: "(\d+\.\d+\.\d+)"'),
                           (".github/ISSUE_TEMPLATE/check-problem.yml", r'placeholder: "(\d+\.\d+\.\d+)"')):
            self.assertEqual(re.findall(what, read(page)), [__version__], page)


class TestedOnTests(unittest.TestCase):
    def setUp(self):
        self.text = " ".join(section(read("README.md"), "Tested on").split())

    def test_numbers_fit_the_kit(self):
        # A check that is newer than the lab runs did not run there. Then run the lab again, or name the
        # check as not run in README.md and change this test. Do not only raise the number.
        self.assertEqual(set(re.findall(r"\d+ of (?:the )?(\d+)", self.text)), {str(len(CHECKS))})
        proofs = json.loads(read("docs/sample-results.json"))["lab_proofs"]
        self.assertIn(f"{len(proofs)} of the {len(CHECKS)} checks have a recorded", self.text)
        self.assertLessEqual(set(re.findall(r"\b[SD]\d\d\b", self.text)), set(CHECKS))

    def test_checks_with_a_version_rule_are_named(self):
        for cid, chk in CHECKS.items():
            if chk.get("part") or chk.get("absent_on"):
                self.assertIn(cid, self.text)

    def test_checks_with_nothing_to_find_are_all_named(self):
        # From the score files of the runs on 2017, 2019 and 2025. Change this only after a new run.
        said = re.search(r"no problem to find for (.*?) These checks ran", self.text).group(1)
        self.assertEqual(re.findall(r"\b[SD]\d\d\b", said),
                         "S12 S14 S21 S24 S25 S31 S34 S36 S39 S54 S76 D13 S11 S35 S75".split())

    def test_limits_are_stated_and_nothing_is_promised(self):
        for limit in ("Linux containers", "SQL Server on Windows", "Azure SQL", "other update levels", "exit code 1"):
            self.assertIn(limit, self.text)
        self.assertNotRegex(self.text, r"(?i)\bsupport|\bcompatible|\bworks (?:on|with)\b|\bguarantee")


if __name__ == "__main__":
    unittest.main()
