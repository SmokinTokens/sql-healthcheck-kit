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

    def table_meanings(self):
        table = _section(self.readme, "Exit codes").split("\n\n")[1]
        return {int(r[0]): r[1] for r in _table_rows(table)}

    def test_each_meaning_is_bound_to_its_code(self):
        m = self.table_meanings()
        self.assertTrue(m[0].startswith("Complete:"), m[0])
        self.assertTrue(m[2].startswith("Refused, or container setup failed"), m[2])
        self.assertTrue(m[3].startswith("A setup SQL script failed."), m[3])
        self.assertTrue(m[4].startswith("Finished but INCOMPLETE."), m[4])
        self.assertEqual(m[130], "Interrupted (INT).")
        self.assertEqual(m[143], "Interrupted (TERM).")
        # Each meaning names only its own outcome.
        for code, text in m.items():
            if code != 0:
                self.assertNotIn("Complete:", text, code)
            if code != 4:
                self.assertNotIn("INCOMPLETE", text, code)

    def code_lines(self):
        return [ln for ln in self.script.splitlines() if not ln.lstrip().startswith("#")]

    def test_script_uses_each_code_for_its_documented_outcome(self):
        lines = self.code_lines()
        by_code = {}
        for ln in lines:
            if ln.strip() == '[ -n "$j" ] && wait $j 2>/dev/null; exit 0':
                continue  # the background workload subshell's own TERM trap, not a driver exit
            for n in re.findall(r"\bexit (\d+)\b", ln):
                by_code.setdefault(int(n), []).append(ln)
        # 0: only after the done RESULT line, which needs a clean aggregate and no driver failure.
        self.assertEqual(len(by_code[0]), 1, by_code[0])
        self.assertIn('note "RESULT: done', by_code[0][0])
        i = lines.index(by_code[0][0])
        self.assertIn('[ "$arc" = 0 ] && [ "${#FAIL[@]}" = 0 ]', lines[i - 1])
        # 2: refusals and setup failures only.
        for ln in by_code[2]:
            self.assertRegex(ln, r"refusing|RESULT: (docker|SQL Server not ready|image id|could not make)", ln)
        # 3: only the failed setup-SQL path, which withholds output.
        self.assertEqual(len(by_code[3]), 1, by_code[3])
        self.assertIn("output withheld", by_code[3][0])
        # 4: INCOMPLETE results only.
        self.assertTrue(by_code[4])
        for ln in by_code[4]:
            self.assertTrue("INCOMPLETE" in ln or ln.strip() == "exit 4", ln)
        # 130 / 143: the INT / TERM traps.
        self.assertEqual(by_code[130], ["trap 'note \"RESULT: interrupted (INT)\"; exit 130' INT"])
        self.assertEqual(by_code[143], ["trap 'note \"RESULT: interrupted (TERM)\"; exit 143' TERM"])

    def test_cleanup_turns_only_exit_0_into_4(self):
        # README: a failed exit-time cleanup turns 0 into 4 (WARNING in meta.txt only) and
        # never changes an exit code that is already nonzero.
        body = self.script.split("cleanup() {", 1)[1].split("\n}\n", 1)[0]
        self.assertEqual(body.count("WARNING:"), 3)
        # Every rc assignment in cleanup is the initial capture or the guarded 0 -> 4 turn.
        assigns = re.findall(r"\brc=[^\s;}]+", body)
        guarded = body.count('[ "$rc" = 0 ] && rc=4')
        self.assertEqual(guarded, 3)
        self.assertEqual(sorted(set(assigns)), ["rc=$?", "rc=4"], assigns)
        self.assertEqual(assigns.count("rc=$?"), 1)
        self.assertEqual(assigns.count("rc=4"), guarded)
        self.assertIn('exit "$rc"', body)
        sec = re.sub(r"\s+", " ", _section(self.readme, "Exit codes"))
        self.assertIn("the driver turns exit 0 into exit 4 and writes a `WARNING:` line to `meta.txt` only", sec)
        self.assertIn("never changes an exit code that is already nonzero", sec)

    def test_no_calls_path_has_no_summary(self):
        i = self.script.index('if [ "${#CALLS[@]}" = 0 ]; then')
        j = self.script.index('exec "$PY" lab/load/aggregate.py --strict')
        self.assertLess(i, j)
        block = self.script[i:self.script.index("\nfi\n", i)]
        self.assertIn("exit 4", block)
        sec = re.sub(r"\s+", " ", _section(self.readme, "Exit codes"))
        self.assertIn("there is no `SUMMARY.md` or `per-check.csv`", sec)
        self.assertIn("Only exit 0 is evidence.", sec)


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
