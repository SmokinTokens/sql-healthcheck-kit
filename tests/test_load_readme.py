"""Offline tests: lab/load/README.md stays true to lab/load/run-load.sh.

Pins the exit-code table to the exit codes the driver actually uses, the variable
table to the driver's defaults, and the output list to the files it writes.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "lab", "load", "README.md")
SCRIPT = os.path.join(ROOT, "lab", "load", "run-load.sh")
COLLECTOR = os.path.join(ROOT, "lab", "load", "measure_collector.py")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _section(text, title):
    m = re.search(r"^## " + re.escape(title) + r"\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m:
        raise AssertionError(f"README has no '## {title}' section")
    return m.group(1)


def _table_rows(section):
    """First-column values of every Markdown table row in a section (header and rule skipped)."""
    rows = []
    for ln in section.splitlines():
        if not ln.startswith("|") or ln.startswith("|---"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        rows.append(cells)
    return rows[1:] if rows else rows  # drop header


class ExitCodeTableTests(unittest.TestCase):
    def setUp(self):
        self.readme = _read(README)
        self.script = _read(SCRIPT)

    def table_codes(self):
        sec = _section(self.readme, "Exit codes")
        # Only the driver's table: rows up to the first blank line after the table.
        table = sec.split("\n\n")[1]
        return {int(r[0]) for r in _table_rows(table)}

    def test_table_is_exactly_the_driver_codes(self):
        self.assertEqual(self.table_codes(), {0, 2, 3, 4, 130, 143})

    def test_every_exit_in_script_is_documented(self):
        code = "\n".join(ln for ln in self.script.splitlines() if not ln.lstrip().startswith("#"))
        used = {int(n) for n in re.findall(r"\bexit (\d+)\b", code)}
        self.assertTrue(used, "no literal exit codes found in run-load.sh")
        self.assertEqual(used - self.table_codes(), set())
        self.assertEqual(self.table_codes() - used, set())

    def test_script_header_agrees(self):
        head = self.script.split("set -uo pipefail")[0]
        for code in ("0 = every run", "2 = refused", "3 = a setup SQL", "4 = finished but INCOMPLETE",
                     "130/143 = interrupted"):
            self.assertIn(code, head)

    def test_collector_5_and_6_map_to_driver_4(self):
        sec = re.sub(r"\s+", " ", _section(self.readme, "Exit codes"))
        self.assertIn("exits 5 when some checks returned errors and 6 when some databases were skipped", sec)
        self.assertIn("ends with 4", sec)
        col = _read(COLLECTOR)
        self.assertIn("return 6 if skipped else 0", col)
        self.assertIn("return 5", col)
        self.assertIn('FAIL+=("collector run $n exit $rc")', self.script)

    def test_incomplete_is_not_evidence(self):
        sec = _section(self.readme, "Exit codes")
        self.assertRegex(sec, r"\| 4 \| Finished but INCOMPLETE\. Not evidence\.")


class VariableTableTests(unittest.TestCase):
    def test_defaults_match_script(self):
        script = _read(SCRIPT)
        rows = _table_rows(_section(_read(README), "Environment variables"))
        documented = {r[0].strip("`"): r[1].strip("`") for r in rows}
        for var in ("RUNS", "WL_WAIT", "CLEAN_TIMEOUT", "STEP_TIMEOUT", "PAUSE", "IMAGE", "DOCKER", "PY"):
            m = re.search(r'^' + var + r'="\$\{' + var + r':-([^}]*)\}"', script, re.M)
            if m is None:
                self.fail(f"{var} default not found in run-load.sh")
            self.assertEqual(documented.get(var), m.group(1), var)
        self.assertEqual(documented.get("EXPECT_IMAGE_ID"), "empty")
        self.assertIn('EXPECT_IMAGE_ID="${EXPECT_IMAGE_ID:-}"', script)
        self.assertEqual(documented.get("KEEP"), "0")
        self.assertIn('"${KEEP:-0}" = 1', script)

    def test_every_env_default_in_script_is_documented(self):
        script = _read(SCRIPT)
        documented = {r[0].strip("`") for r in _table_rows(_section(_read(README), "Environment variables"))}
        found = set(re.findall(r'^([A-Z_]+)="\$\{\1:-', script, re.M))
        self.assertEqual(found - documented, set())

    def test_required_tools_named(self):
        sec = _section(_read(README), "Required tools")
        for tool in ("`docker`", "`setsid`", "`timeout`"):
            self.assertIn(tool, sec)


class OutputTableTests(unittest.TestCase):
    def test_outputs_written_by_script_are_listed(self):
        script = _read(SCRIPT)
        sec = _section(_read(README), "Outputs")
        names = set(re.findall(r'\$OUT/([A-Za-z.-]+)"', script))
        names |= {n + ".err" for n in re.findall(r'sa_out "[^"]+" "\$OUT/([A-Za-z.-]+)"', script)}
        self.assertIn("xe-raw.txt.err", names)
        for name in sorted(names):
            self.assertIn(f"`{name}`", sec, name)
        for name in ("calls-N.json", "run-N.out", "run-N.err", "per-check.csv", "SUMMARY.md", "tempdb.json"):
            self.assertIn(name, sec)


class PublicTextTests(unittest.TestCase):
    def test_no_absolute_paths_or_private_addresses(self):
        # Paths in the README are placeholders (<lab output folder>), never a real home or address.
        text = _read(README)
        bad = re.findall(r"/home/|/Users/|[A-Za-z]:\\\\Users|~/|192\.168\.|\b10\.[0-9]+\.[0-9]+\.[0-9]+", text)
        self.assertEqual(bad, [])

    def test_run_token_limit_stated(self):
        sec = re.sub(r"\s+", " ", _section(_read(README), "Run token limit (trusted lab only)"))
        self.assertIn("not provenance or authentication", sec)
        self.assertIn("isolated and trusted", sec)
        self.assertIn("no protection against a client that copies or forges a token", sec)


if __name__ == "__main__":
    unittest.main()
