"""lab/assert-tuning.py (lab proof 37, S64): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, that every column is compared, that duplicate JSON keys
fail, and that lab/run-lab.sh seeds the two options before seed-plancache, reads the options as sa
and runs the assert (grant-reader.sql untouched)."""
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-tuning.py")
SEED = os.path.join(ROOT, "lab", "seed-tuning.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s64_tuning import DEFAULTS, DYN, OPTS, run as run_sql  # noqa: E402

S64 = next(c for c in SERVER_CHECKS if c["id"] == "S64")
_spec = importlib.util.spec_from_file_location("assert_tuning", ASSERT)
assert _spec is not None and _spec.loader is not None
AT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AT)


def sa_read(values=None, missing=()):
    values = values or {}
    items = []
    for name in sorted(OPTS, key=str.lower):
        if name in missing:
            continue
        in_use, cfg = values.get(name, (DEFAULTS[name], DEFAULTS[name]))
        items.append(f"O|{name}|{in_use}|{cfg}|{DYN[name]};")
    return "".join(items)


LAB = {"network packet size (B)": (8192, 8192), "user connections": (0, 500)}
SA = sa_read(LAB)
ROWS = [["network packet size (B)", "8192", "8192", "4096", "low", "none", AT.NOTES["network packet size (B)"]],
        ["user connections", "0", "500", "0", "medium", AT.PENDING_RESTART, AT.NOTE_DEFAULT_IN_USE]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S64": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertTuningTests(unittest.TestCase):
    def test_notes_cols_and_defaults_match_shipped_sql(self):
        for text in list(AT.NOTES.values()) + [AT.NOTE_DEFAULT_IN_USE, AT.PENDING_RECONFIGURE,
                                               AT.PENDING_RESTART, AT.UNKNOWN_ROW[-1]]:
            self.assertIn(text, S64["sql"])
        self.assertEqual(S64["cols"], AT.COLS)
        self.assertEqual(AT.WIDTH, len(S64["cols"]))
        self.assertEqual(AT.DEFAULTS, DEFAULTS)

    def test_prediction_agrees_with_sql_on_sqlite(self):
        cases = [{}, LAB, {"network packet size (B)": (4096, 8192)}, {"user connections": (500, 500)},
                 {"user connections": (500, 0)}, {"query wait (s)": (0, 0)}, {"query wait (s)": (-1, 30)},
                 {"query governor cost limit": (300, 300)}, {"min memory per query (KB)": (512, 2048)},
                 {"index create memory (KB)": (4096, 4096)}, {n: (7, 8) for n in OPTS},
                 {"query wait (s)": (-2147483648, -2147483648)}]
        for values in cases:
            opts = AT.parse_sa(sa_read(values))
            self.assertIsNotNone(opts, values)
            self.assertEqual(run_sql(values), AT.predict(opts), values)
        for missing in (["user connections"], ["query wait (s)", "network packet size (B)"]):
            opts = AT.parse_sa(sa_read(LAB, missing))
            self.assertEqual(run_sql(LAB, missing), AT.predict(opts), missing)

    def test_pass_on_the_lab_fixture(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S64 and listed exactly the 2 row(s)"), out)
        self.assertIn("user connections 0 in use, 500 configured, waiting for a restart", out)
        self.assertIn("offline only", out)
        self.assertEqual(AT.predict(AT.parse_sa(SA)), ROWS)

    def test_row_order_does_not_matter(self):
        self.assertEqual(run_on({"rows": ROWS[::-1]})[0], 0)

    def test_every_column_is_compared(self):
        for r in range(len(ROWS)):
            for i, col in enumerate(AT.COLS):
                bad = [list(x) for x in ROWS]
                bad[r][i] = bad[r][i] + "x"
                rc, out = run_on({"rows": bad})
                self.assertEqual(rc, 1, (r, col))
                if i == 0:
                    self.assertIn("listed options", out)
                else:
                    self.assertIn(f"differs from sa's read in: {col}", out)

    def test_extra_or_missing_rows_fail(self):
        extra = ROWS + [["query wait (s)", "0", "0", "-1", "low", "none", AT.NOTES["query wait (s)"]]]
        self.assertEqual(run_on({"rows": extra})[0], 1)
        self.assertEqual(run_on({"rows": ROWS[:1]})[0], 1)
        self.assertEqual(run_on({"rows": ROWS + ROWS[:1]})[0], 1)
        self.assertEqual(run_on({"rows": []})[0], 1)

    def test_errored_or_unjudged_check_fails(self):
        rc, out = run_on({"error": S64["unjudged"]["error"]})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_seed_not_applied_fails(self):
        for values in ({}, {"network packet size (B)": (8192, 8192)}, {"user connections": (0, 500)},
                       dict(LAB, **{"user connections": (500, 500)}),
                       dict(LAB, **{"network packet size (B)": (4096, 8192)})):
            rc, out = run_on({"rows": AT.predict(AT.parse_sa(sa_read(values)))}, sa_read(values))
            self.assertEqual(rc, 1, values)
            self.assertIn("(seed-tuning.sql)", out)

    def test_control_drift_fails_even_when_rows_match(self):
        for name in [n for n in OPTS if n not in LAB]:
            d = DEFAULTS[name]
            for pair in ((d + 1, d + 1), (d, d + 1)):
                values = dict(LAB, **{name: pair})
                sa = sa_read(values)
                rows = AT.predict(AT.parse_sa(sa))
                rc, out = run_on({"rows": rows}, sa)
                self.assertEqual(rc, 1, (name, pair))
                self.assertEqual(out.strip().splitlines(),
                                 [f"FAIL: control option(s) not at the default in use and configured in "
                                  f"sa's read: {name}"])

    def test_bad_sa_read(self):
        for text in ("", ";", SA[:-1], SA + SA, "O|user connections|0|500|0;",
                     SA.replace("|0;", "|2;", 1), SA.replace("8192", "\u00b9\u00b2", 1),
                     SA.replace("8192", "99999999999", 1), SA.replace("8192", "1" * 5000, 1),
                     SA.replace("O|", "X|", 1), SA + "O|query wait|0|0|1;",
                     SA.replace("8192|8192", "81 92|8192", 1), SA.replace("|-1|", "|--1|", 1)):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL:"), (text[:60], out))
            self.assertEqual(len(out.strip().splitlines()), 1, text[:60])

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S64": NaN}}}',
                    '{"results": {"server": {"S64": {"rows": [["a", Infinity, "x"]]}}}}',
                    '{"results": {"server": {"S64": {"rows": [["a", "b"]]}}}}',
                    '{"results": {"server": {"S64": {"rows": [[1, 2, 3, 4, 5, 6, 7]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S64": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)

    def test_duplicate_json_keys_fail(self):
        err = json.dumps({"error": S64["unjudged"]["error"]})
        ok = json.dumps({"rows": ROWS})
        bad_rows = json.dumps([[*ROWS[0][:-1], "x"]])
        for raw in ('{"results": {"server": {"S64": ' + err + ', "S64": ' + ok + '}, "db": {}}}',
                    '{"results": {"server": {"S64": {"rows": ' + bad_rows + ', "rows": ' + json.dumps(ROWS)
                    + '}}, "db": {}}}',
                    '{"results": {"server": {"S64": ' + ok + '}, "db": {}}, "results": {"server": {"S64": '
                    + ok + '}, "db": {}}}'):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw[:80])
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"])


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_seed_sets_only_the_two_options(self):
        calls = [line for line in self.sql.splitlines() if line.startswith("EXEC sp_configure")]
        self.assertEqual(calls, ["EXEC sp_configure 'network packet size', 8192;",
                                 "EXEC sp_configure 'user connections', 500;"])
        for risky in ("show advanced options', 1", "WITH OVERRIDE", "sp_configure 'query governor",
                      "sp_configure 'query wait", "sp_configure 'min memory", "sp_configure 'index create",
                      "SHUTDOWN"):
            self.assertNotIn(risky, self.sql)

    def test_seed_gates_fail_loudly(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        for code in ("50200", "50201", "50202", "50203", "50204"):
            self.assertIn(f"THROW {code}", self.sql)

    def test_throw_codes_unique_across_lab_seeds(self):
        import re
        seen = {}
        lab = os.path.join(ROOT, "lab")
        for name in sorted(os.listdir(lab)):
            if name.endswith(".sql") and name != "seed-tuning.sql":
                with open(os.path.join(lab, name), encoding="utf-8") as f:
                    for code in re.findall(r"THROW (50[0-9]{3})", f.read()):
                        seen[code] = name
        for code in ("50200", "50201", "50202", "50203", "50204"):
            self.assertNotIn(code, seen)

    def _gate(self, start, end):
        return self.sql[self.sql.index(start):self.sql.index(end)]

    def test_advanced_options_gate_on_sqlite(self):
        # Gate 50201 needs show advanced options 1 both in use and configured; a pending 0 would be
        # applied by this seed's RECONFIGURE.
        gate = self._gate("IF NOT EXISTS (SELECT 1 FROM sys.configurations\n               WHERE name = 'show",
                          "  THROW 50201")
        q = gate.replace("IF NOT EXISTS (", "SELECT EXISTS (", 1).rstrip() + ";"
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            with closing(sqlite3.connect(":memory:")) as con:
                con.execute("ATTACH DATABASE ':memory:' AS sys")
                con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
                con.execute("INSERT INTO sys.configurations VALUES ('show advanced options', ?, ?)", (cfg, in_use))
                self.assertEqual(bool(con.execute(q).fetchone()[0]), ok, (in_use, cfg))

    def test_fresh_container_gate_on_sqlite(self):
        # Gate 50200: every option at its documented default (in use and configured) passes;
        # any drift, including a pending change, throws.
        gate = self._gate("IF EXISTS (SELECT 1 FROM sys.configurations\n           WHERE name IN ('network",
                          "  THROW 50200")
        q = gate.replace("IF EXISTS (", "SELECT EXISTS (", 1).rstrip() + ";"

        def fires(values):
            with closing(sqlite3.connect(":memory:")) as con:
                con.execute("ATTACH DATABASE ':memory:' AS sys")
                con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
                for name in OPTS:
                    in_use, cfg = values.get(name, (DEFAULTS[name], DEFAULTS[name]))
                    con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)", (name, cfg, in_use))
                return bool(con.execute(q).fetchone()[0])
        self.assertFalse(fires({}))
        for name in OPTS:
            d = DEFAULTS[name]
            self.assertTrue(fires({name: (d + 1, d + 1)}), name)
            self.assertTrue(fires({name: (d, d + 1)}), name)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-tuning.sql"')
        # seed-tuning runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        # An earlier seed turns show advanced options on (seed-tuning only checks it).
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-tuning.sql"'), 1)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("TUNING=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-autostats.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-tuning.py" "$OUT/results.json" "$TUNING"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-tuning.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.configurations WHERE name IN ('network packet size (B)', 'query governor cost "
                      "limit', 'query wait (s)', 'min memory per query (KB)', 'index create memory (KB)', "
                      "'user connections') ORDER BY name;", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('echo "FAIL: could not read the S64 tuning options as sa"; exit 1', block)
        self.assertIn("Proof 37", block)

    def test_sa_read_charset_accepts_the_lab_string(self):
        # The case pattern in run-lab.sh must accept option names with parentheses and a negative
        # query wait; run the same case statement in bash on the expected string.
        line = next(x for x in self.sh.splitlines() if x.startswith('case "$TUNING" in'))
        pat = line[len('case "$TUNING" in '):line.index("]*)") + 3]
        script = f'case "$1" in {pat} echo bad;; *) echo ok;; esac'
        good = sa_read(LAB)
        r = subprocess.run(["bash", "-c", script, "x", good], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "ok", (pat, good))
        for bad in ("", good + "$(x)", good + "`", good + "'"):
            r = subprocess.run(["bash", "-c", script, "x", bad], capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), "bad", bad)

    def test_grant_reader_not_touched_by_lab_files(self):
        for p in (ASSERT, SEED):
            with open(p, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
