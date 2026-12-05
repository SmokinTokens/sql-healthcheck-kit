"""Offline tests for lab/assert-public.py (the S42 lab proof gate) and its run-lab.sh wiring."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
ASSERT = os.path.join(ROOT, "lab", "assert-public.py")
_spec = importlib.util.spec_from_file_location("assert_public", ASSERT)
assert _spec is not None and _spec.loader is not None
ap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ap)

import test_s42_public as s42  # noqa: E402

PLANTED = ["VIEW SERVER STATE", "GRANT", "SERVER", "0", "(server)",
           "granted to public; every login is a member of public"]


def run_on(check, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                server = {} if check is None else {"S42": check}
                json.dump({"results": {"server": server, "db": {}}}, f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ap.main(p)
    return rc, buf.getvalue()


class AssertPublicTests(unittest.TestCase):
    def test_planted_row_matches_the_real_query(self):
        # The seeded server state, run through the shipped SQL, gives exactly the asserted row.
        rows = s42.run(s42.DEFAULTS + [(100, 0, "VIEW SERVER STATE", "G")])
        self.assertEqual(rows, [PLANTED])
        self.assertEqual(ap.PLANTED, PLANTED)
        rc, out = run_on({"rows": rows})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof:"))
        self.assertIn("offline only", out)

    def test_each_column_corrupted_fails(self):
        for i, col in enumerate(ap.COLS):
            row = list(PLANTED)
            row[i] = row[i] + "x"
            rc, out = run_on({"rows": [row]})
            self.assertEqual(rc, 1, col)
            self.assertIn(col, out)

    def test_failures(self):
        default = ["VIEW ANY DATABASE", "GRANT", "SERVER", "0", "(server)",
                   "granted to public; every login is a member of public"]
        cases = {
            "no rows": {"rows": []},
            "default listed too": {"rows": [PLANTED, default]},
            "unknown": {"rows": [s42.UNKNOWN]},
            "unknown plus planted": {"rows": [PLANTED, s42.UNKNOWN]},
            "duplicate": {"rows": [PLANTED, PLANTED]},
            "errored": {"error": "boom"},
            "short row": {"rows": [PLANTED[:5]]},
            "non-string": {"rows": [PLANTED[:5] + [1]]},
            "rows not list": {"rows": "x"},
            "rows missing": {},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S42": NaN}}}', '{"results": {"server": {"S42": []}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        r = subprocess.run([sys.executable, "-I", ASSERT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def test_seed_and_assert_wired(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            sh = f.read()
        seed = sh.index('as_sa "$HERE/seed-public.sql"')
        # Seeded before the reader login is created and before the reader's run of the tool.
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(seed, sh.index("python3 -m sqlhc --server localhost --user hc_reader"))
        self.assertLess(sh.index("python3 -m sqlhc --server localhost --user hc_reader"),
                        sh.index('python3 "$HERE/assert-public.py" "$OUT/results.json"'))

    def test_seed_plants_and_verifies(self):
        with open(os.path.join(ROOT, "lab", "seed-public.sql"), encoding="utf-8") as f:
            sql = f.read()
        for s in ("LAB ONLY", "GRANT VIEW SERVER STATE TO public;", "THROW 50060", "THROW 50061",
                  "THROW 50062", "THROW 50063", "p.major_id IN (2, 3, 4, 5)"):
            self.assertIn(s, sql)
        # Only the one grant: nothing a reader guard refuses, no grant option, no other grantee.
        grants = [ln for ln in sql.splitlines() if ln.startswith("GRANT ")]
        self.assertEqual(grants, ["GRANT VIEW SERVER STATE TO public;"])
        self.assertNotIn("WITH GRANT OPTION", sql)

    def test_throw_ids_unique_across_lab(self):
        import re
        seen = {}
        for d in ("lab", "sql"):
            for name in os.listdir(os.path.join(ROOT, d)):
                if name.endswith(".sql"):
                    with open(os.path.join(ROOT, d, name), encoding="utf-8") as f:
                        for n in re.findall(r"THROW (5\d{4})", f.read()):
                            seen.setdefault(n, set()).add(name)
        for n in ("50060", "50061", "50062", "50063"):
            self.assertEqual(seen.get(n), {"seed-public.sql"}, n)


if __name__ == "__main__":
    unittest.main()
