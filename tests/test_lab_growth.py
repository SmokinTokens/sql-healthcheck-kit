"""lab/assert-growth.py (lab proof 22, S48): offline tests of its pass/fail gate, and that
lab/run-lab.sh seeds lab/seed-growth.sql, reads sys.master_files as sa and runs the assert."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-growth.py")
sys.path.insert(0, ROOT)

from sqlhc.checks import SERVER_CHECKS  # noqa: E402

S48 = next(c for c in SERVER_CHECKS if c["id"] == "S48")
COLS = ["database", "file", "type", "growth_kb", "size_mb"]

SEEDED = [
    ("GrowthSmall", "GrowthSmall", 0, 131072, -1, 128, 0),
    ("GrowthSmall", "gs_63mb", 0, 131072, -1, 8064, 0),
    ("GrowthSmall", "gs_64mb", 0, 131072, -1, 8192, 0),
    ("GrowthSmall", "gs_pct", 0, 131072, -1, 10, 1),
    ("GrowthSmall", "gs_under", 0, 130944, -1, 128, 0),
    ("GrowthSmall", "gs_atmax", 0, 131072, 131072, 128, 0),
    ("GrowthSmall", "gs_nogrow", 0, 131072, -1, 0, 0),
    ("GrowthSmall", "GrowthSmall_log", 1, 131072, 268435456, 128, 0),
    ("GrowthSmall", "gs_log_atmax", 1, 131072, 131072, 128, 0),
]
OTHERS = [
    ("master", "master", 0, 512, -1, 10, 1),
    ("DemoShop", "DemoShop", 0, 1024, -1, 10, 1),
    ("LogSprawl", "LogSprawl_log", 1, 140000, 268435456, 8, 0),   # over 1 GB, 64 KB growth: listed
    ("LogSprawl", "LogSprawl", 0, 1024, -1, 8192, 0),
]
ROWS = [
    ["GrowthSmall", "GrowthSmall", "ROWS", "1024", "1024"],
    ["GrowthSmall", "gs_63mb", "ROWS", "64512", "1024"],
    ["GrowthSmall", "GrowthSmall_log", "LOG", "1024", "1024"],
    ["LogSprawl", "LogSprawl_log", "LOG", "64", "1093"],
]


def sa(files):
    return "".join("|".join(str(x) for x in f) + ";" for f in files)


def run_on(check, sa_text=None, raw=None):
    if sa_text is None:
        sa_text = sa(SEEDED + OTHERS)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S48": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertGrowthTests(unittest.TestCase):
    def test_constants_match_shipped_sql(self):
        sql = S48["sql"]
        for s in ("growth < 8192", "size >= 131072", "size < 268435456", "database_id <> 2",
                  "type IN (0, 1)", "is_percent_growth = 0", "growth > 0", "max_size = -1 OR max_size > size"):
            self.assertIn(s, sql)
        self.assertEqual(S48["cols"], ["database", "file", "type", "growth_kb", "size_mb"])

    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertIn("exactly the 4 file(s)", out)
        self.assertIn("1 other lab file(s)", out)

    def test_pass_in_any_row_order(self):
        rc, out = run_on({"rows": list(reversed(ROWS))})
        self.assertEqual(rc, 0, out)

    def test_pass_without_other_matches(self):
        others = [o for o in OTHERS if o[1] != "LogSprawl_log"]
        rc, out = run_on({"rows": ROWS[:3]}, sa(SEEDED + others))
        self.assertEqual(rc, 0, out)
        self.assertIn("0 other lab file(s)", out)

    def test_log_at_2tb_limit_not_predicted(self):
        big = [("Big", "big_log", 1, 268435456, -1, 128, 0)]
        rc, out = run_on({"rows": ROWS}, sa(SEEDED + OTHERS + big))
        self.assertEqual(rc, 0, out)
        rc, out = run_on({"rows": ROWS + [["Big", "big_log", "LOG", "1024", "2097152"]]},
                         sa(SEEDED + OTHERS + big))
        self.assertEqual(rc, 1, out)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(5):
            for r in range(len(ROWS)):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                self.assertTrue(out.startswith("FAIL"), (r, i))
                # The FAIL line names exactly the corrupted column.
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), COLS[i], (r, i, out))

    def test_column_named_on_other_file_mismatch(self):
        rows = [list(x) for x in ROWS]
        rows[3][4] = "1"
        rc, out = run_on({"rows": rows})
        self.assertEqual(rc, 1)
        self.assertIn("size_mb", out)

    def test_failures(self):
        control = ["GrowthSmall", "gs_64mb", "ROWS", "65536", "1024"]
        cases = {
            "missing planted data": {"rows": ROWS[1:]},
            "missing 63mb": {"rows": [ROWS[0]] + ROWS[2:]},
            "missing planted log": {"rows": ROWS[:2] + ROWS[3:]},
            "missing other match": {"rows": ROWS[:3]},
            "control listed": {"rows": ROWS + [control]},
            "pct control listed": {"rows": ROWS + [["GrowthSmall", "gs_pct", "ROWS", "80", "1024"]]},
            "extra file": {"rows": ROWS + [["DemoShop", "DemoShop", "ROWS", "80", "8"]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "errored": {"error": "boom"},
            "short row": {"rows": [ROWS[0][:4]] + ROWS[1:]},
            "non-string": {"rows": [ROWS[0][:4] + [1024]] + ROWS[1:]},
            "no rows": {"rows": []},
            "rows not list": {"rows": "x"},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_sa_read_must_match_the_seed(self):
        def without(n):
            return [f for f in SEEDED if f[1] != n]
        bad = {
            "missing planted file": without("gs_pct"),
            "wrong growth": without("gs_63mb") + [("GrowthSmall", "gs_63mb", 0, 131072, -1, 8192, 0)],
            "wrong size": without("gs_under") + [("GrowthSmall", "gs_under", 0, 131072, -1, 128, 0)],
            "wrong type": without("GrowthSmall_log") + [("GrowthSmall", "GrowthSmall_log", 0, 131072, -1, 128, 0)],
            "log capped": without("GrowthSmall_log") + [("GrowthSmall", "GrowthSmall_log", 1, 131072, 131072, 128, 0)],
            "atmax uncapped": without("gs_atmax") + [("GrowthSmall", "gs_atmax", 0, 131072, -1, 128, 0)],
            "extra file": SEEDED + [("GrowthSmall", "gs_extra", 0, 8, -1, 8, 0)],
        }
        for name, files in bad.items():
            rc, out = run_on({"rows": ROWS}, sa(files + OTHERS))
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL: sa's read"), (name, out))

    def test_malformed_sa_read(self):
        good = sa(SEEDED + OTHERS)
        for text in ("", "x", good[:-1], good + "a|b|0|1|1|1;", good.replace("|131072|", "|\u00b2|", 1),
                     good.replace("|131072|", "|1234567890|", 1), good.replace("|-1|", "|-2|", 1),
                     good.replace("|0;", "|2;", 1), good.replace("GrowthSmall|gs_pct|0", "GrowthSmall|gs_pct|2", 1),
                     good.replace("gs_pct", "gs pct", 1), good + good.split(";")[0] + ";"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL"), text[:60])

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S48": NaN}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-growth.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-growth.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        read = sh.index("GROWTH=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(read, sh.index('python3 "$HERE/assert-growth.py" "$OUT/results.json" "$GROWTH"'))
        block = sh[read:sh.index("assert-growth.py")]
        self.assertIn("-U sa", block)
        self.assertIn("FROM sys.master_files WHERE database_id <> 2 AND type IN (0, 1)", block)
        self.assertIn('echo "FAIL: could not read the data and log files as sa"; exit 1', block)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "CREATE DATABASE GrowthSmall", "SIZE = 1024MB, FILEGROWTH = 1MB",
                  "FILEGROWTH = 63MB", "FILEGROWTH = 64MB", "FILEGROWTH = 10%", "SIZE = 1023MB",
                  "MAXSIZE = 1024MB", "FILEGROWTH = 0", "LOG ON", "THROW 50100", "THROW 50101",
                  "THROW 50102", "THROW 50103"):
            self.assertIn(s, sql)
        names = set(re.findall(r"\(NAME = (\w+),", sql))
        self.assertEqual(names, {"GrowthSmall", "gs_63mb", "gs_64mb", "gs_pct", "gs_under", "gs_atmax",
                                 "gs_nogrow", "GrowthSmall_log", "gs_log_atmax"})
        self.assertEqual(names, {f[1] for f in SEEDED})


if __name__ == "__main__":
    unittest.main()
