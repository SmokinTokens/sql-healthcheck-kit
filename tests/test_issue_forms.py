"""Offline tests: the public issue forms keep asking people to leave server data out."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORMS = ROOT / ".github/ISSUE_TEMPLATE"
REPO = "https://github.com/SmokinTokens/sql-healthcheck-kit/"
PAGES = ("SECURITY.md", "CONTRIBUTING.md")


def forms():
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(FORMS.glob("*.yml")) if p.name != "config.yml"}


def fields(text):
    """The body elements of a form, as text blocks."""
    return re.split(r"(?m)^  - type: ", text)[1:]


class IssueFormTests(unittest.TestCase):
    def test_only_the_forms_can_be_used(self):
        self.assertEqual(sorted(p.name for p in FORMS.iterdir()), ["check-idea.yml", "check-problem.yml", "config.yml"])
        self.assertRegex((FORMS / "config.yml").read_text(encoding="utf-8"), r"(?m)^blank_issues_enabled: false$")

    def test_each_form_warns_first_and_needs_the_tick(self):
        for name, text in forms().items():
            with self.subTest(form=name):
                blocks = fields(text)
                self.assertTrue(blocks[0].startswith("markdown\n"))
                self.assertIn("Never attach `results.json` or a report", blocks[0])
                self.assertTrue(blocks[-1].startswith("checkboxes\n"))
                self.assertIn("        - label: I removed server names, logins, query text and passwords\n"
                              "          required: true\n", blocks[-1])

    def test_no_field_takes_a_file(self):
        # GitHub: a textarea with 'render' does not expand for file attachments.
        for name, text in forms().items():
            for block in fields(text):
                with self.subTest(form=name, field=block.splitlines()[0]):
                    self.assertFalse(block.startswith("upload"))
                    if block.startswith("textarea\n"):
                        self.assertIn("\n      render: text\n", block)

    def test_each_form_asks_for_the_facts(self):
        both = ("kit-version", "sql-server-version", "check-id")
        for name, wanted in (("check-problem.yml", both + ("sqlcmd-version", "error-text")), ("check-idea.yml", both)):
            for field in wanted:
                with self.subTest(form=name, field=field):
                    self.assertIn(f"    id: {field}\n", forms()[name])

    def test_links_to_this_repository_exist_and_no_address_is_shown(self):
        texts = dict(forms(), config=(FORMS / "config.yml").read_text(encoding="utf-8"))
        texts.update({p: (ROOT / p).read_text(encoding="utf-8") for p in PAGES})
        for name, text in texts.items():
            with self.subTest(file=name):
                self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.\w")
                for path in re.findall(re.escape(REPO) + r"blob/main/([^)\s#]+)", text):
                    self.assertTrue((ROOT / path).is_file(), path)
                if name in PAGES:
                    for target in re.findall(r"\]\(([^)\s]+)\)", text):
                        if not target.startswith("https://"):
                            self.assertTrue((ROOT / target).is_file(), target)


if __name__ == "__main__":
    unittest.main()
