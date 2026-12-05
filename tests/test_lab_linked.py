"""Offline tests for lab/assert-linked.py (the S43 lab proof gate) and its run-lab.sh wiring."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-linked.py")
_spec = importlib.util.spec_from_file_location("assert_linked", ASSERT)
assert _spec is not None and _spec.loader is not None
al = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(al)

import test_s43_linked as s43  # noqa: E402

PLANTED = ["LabLinkFixed", "3", "lab_link_remote", "on", "on", s43.NOTE]


def run_on(check, sa_id="3", raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                server = {} if check is None else {"S43": check}
                json.dump({"results": {"server": server, "db": {}}}, f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = al.main(p, sa_id)
    return rc, buf.getvalue()


class AssertLinkedTests(unittest.TestCase):
    def test_planted_row_matches_the_real_query(self):
        # The seeded state (fixed catch-all, self-credential control, per-login-only control),
        # run through the shipped SQL, gives exactly the asserted row.
        servers = [(3, "LabLinkFixed", 1, 1, 1), (4, "LabLinkSelf", 1, 0, 1), (5, "LabLinkPerLogin", 1, 0, 1)]
        logins = [(3, 0, 0, "lab_link_remote"), (4, 0, 1, None), (5, 270, 0, "lab_link_remote")]
        rows = s43.run(servers, logins)
        self.assertEqual(rows, [PLANTED])
        self.assertEqual(al.planted("3"), PLANTED)
        self.assertEqual(al.NOTE, s43.NOTE)
        rc, out = run_on({"rows": rows})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof:"))
        self.assertIn("offline only", out)

    def test_each_column_corrupted_fails(self):
        for i, col in enumerate(al.COLS):
            row = list(PLANTED)
            row[i] = row[i] + "x"
            rc, out = run_on({"rows": [row]})
            self.assertEqual(rc, 1, col)
            self.assertIn(col, out)

    def test_failures(self):
        self_row = ["LabLinkSelf", "4", "lab_link_remote", "off", "on", s43.NOTE]
        cases = {
            "no rows": {"rows": []},
            "control listed too": {"rows": [PLANTED, self_row]},
            "unknown": {"rows": [s43.UNKNOWN]},
            "unknown plus planted": {"rows": [PLANTED, s43.UNKNOWN]},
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

    def test_bad_sa_id(self):
        for bad in ("", "0", "03", "NULL", "-3", "3 ", "\u00b3", "\u0663", "1234567890", "9" * 5000):
            rc, out = run_on({"rows": [PLANTED]}, sa_id=bad)
            self.assertEqual(rc, 1, repr(bad[:20]))
            self.assertTrue(out.startswith("FAIL: SA_ID"), repr(bad[:20]))
        self.assertEqual(run_on({"rows": [PLANTED]}, sa_id="4")[0], 1)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S43": NaN}}}', '{"results": {"server": {"S43": []}}}',
                    '{"results": {"server": {"S43": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        r = subprocess.run([sys.executable, "-I", ASSERT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x.json"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-linked.sql"')
        reader_run = sh.index("python3 -m sqlhc --server localhost --user hc_reader")
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(seed, reader_run)
        self.assertLess(reader_run, sh.index("LINKID=$("))
        self.assertLess(sh.index("LINKID=$("),
                        sh.index('python3 "$HERE/assert-linked.py" "$OUT/results.json" "$LINKID"'))
        block = sh[sh.index("LINKID=$("):sh.index("assert-linked.py")]
        self.assertIn("-U sa", block)
        self.assertIn("name = N'LabLinkFixed'", block)
        self.assertIn("*[!0-9]*) echo \"FAIL: could not read the LabLinkFixed server_id as sa\"; exit 1", block)

    def test_seed_plants_and_verifies(self):
        with open(os.path.join(ROOT, "lab", "seed-linked.sql"), encoding="utf-8") as f:
            sql = f.read()
        for s in ("LAB ONLY", "LabLinkFixed", "LabLinkSelf", "LabLinkPerLogin", "@locallogin = NULL",
                  "@locallogin = N'lab_link_local'", "'rpc out'", "ALTER LOGIN lab_link_remote DISABLE",
                  "ALTER LOGIN lab_link_local DISABLE", "NEWID()", "@datasrc = N'localhost'"):
            self.assertIn(s, sql)
        for n in range(50070, 50076):
            self.assertIn(f"THROW {n}", sql)
        # No query runs through the links, and no fixed password literal is planted.
        for bad in ("OPENQUERY", "EXEC (N'SELECT", "LabLinkFixed].", "AT LabLinkFixed", "@rmtpassword = N'"):
            self.assertNotIn(bad, sql)
        self.assertNotIn("PRINT @pw", sql)


if __name__ == "__main__":
    unittest.main()
