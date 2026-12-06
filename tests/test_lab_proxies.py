"""Offline tests for lab/assert-proxies.py (the S49 lab proof gate) and its run-lab.sh wiring."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-proxies.py")
_spec = importlib.util.spec_from_file_location("assert_proxies", ASSERT)
assert _spec is not None and _spec.loader is not None
ap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ap)

import test_s49_proxies as s49  # noqa: E402


def seeded_rows(sa_id=5):
    """The state seed-proxies.sql plants, run through the shipped SQL on the Linux banner."""
    t = s49.Db()
    t.db.execute("DELETE FROM credentials")
    t.db.execute("INSERT INTO credentials VALUES (65536, 'lab_s49_cred', 'lab_s49_identity')")
    t.server(270, "lab_s49_user", b"\x27")
    t.server(271, "lab_s49_identity", b"\x28")
    t.msdb_role(16390, "lab_s49_role", b"\x41")
    t.proxy(sa_id, "LabProxyCmd", subs=(3, 12), grants=[(b"\x27", 0), (b"\x41", 2), (b"\x03", 1), (b"\x01", 0)])
    t.proxy(sa_id + 1, "LabProxyNoGrant", subs=(3,))
    t.proxy(sa_id + 2, "LabProxyOff", subs=(3,), enabled=0, grants=[(b"\x27", 0)])
    t.proxy(sa_id + 3, "LabProxySnap", subs=(4,), grants=[(b"\x27", 0)])
    return t.run(s49.LINVER)


def run_on(check, sa_id="5", raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                server = {} if check is None else {"S49": check}
                json.dump({"results": {"server": server, "db": {}}}, f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ap.main(p, sa_id)
    return rc, buf.getvalue()


class AssertProxiesTests(unittest.TestCase):
    def test_planted_rows_match_the_real_query(self):
        rows = seeded_rows()
        self.assertEqual(rows, ap.planted("5"))
        self.assertEqual(ap.LINUX, s49.LINUX)
        self.assertEqual(ap.COLS, s49.S49["cols"])
        rc, out = run_on({"rows": rows})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof:"))
        self.assertIn("offline only", out)

    def test_each_column_corrupted_fails(self):
        for n in range(2):
            for i, col in enumerate(ap.COLS):
                rows = ap.planted("5")
                rows[n][i] = rows[n][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (n, col))
                self.assertIn(col, out)
                self.assertIn(f"row {n + 1}", out)

    def test_wrong_count_or_order_fails(self):
        p = ap.planted("5")
        for rows in ([], [p[0]], [p[1], p[0]], p + [p[1]], [p[0], p[0]]):
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, rows)
            self.assertTrue(out.startswith("FAIL"))

    def test_error_or_missing_check_fails(self):
        for check in (None, {"error": "not run"}, {"rows": ap.planted("5"), "error": "x"}, {"rows": "x"},
                      {"rows": [["a"] * 7]}, {"rows": [[1] * 8]}, []):
            rc, out = run_on(check)
            self.assertEqual(rc, 1, check)
            self.assertTrue(out.startswith("FAIL"), check)

    def test_bad_sa_id(self):
        for bad in ("", "0", "05", "NULL", "-5", "5 ", "\u00b5", "\u0665", "1234567890", "9" * 5000):
            rc, out = run_on({"rows": ap.planted("5")}, sa_id=bad)
            self.assertEqual(rc, 1, repr(bad[:20]))
            self.assertTrue(out.startswith("FAIL: SA_ID"), repr(bad[:20]))
        self.assertEqual(run_on({"rows": ap.planted("5")}, sa_id="6")[0], 1)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S49": NaN}}}', '{"results": {"server": {"S49": []}}}',
                    '{"results": {"server": {"S49": {"rows": [["a", Infinity]]}}}}'):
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
        seed = sh.index('as_sa "$HERE/seed-proxies.sql"')
        reader_run = sh.index("python3 -m sqlhc --server localhost --user hc_reader")
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(seed, reader_run)
        self.assertLess(reader_run, sh.index("PROXYID=$("))
        self.assertLess(sh.index("PROXYID=$("),
                        sh.index('python3 "$HERE/assert-proxies.py" "$OUT/results.json" "$PROXYID"'))
        block = sh[sh.index("PROXYID=$("):sh.index("assert-proxies.py")]
        self.assertIn("-U sa", block)
        self.assertIn("name = N'LabProxyCmd'", block)
        self.assertIn("*[!0-9]*) echo \"FAIL: could not read the LabProxyCmd proxy_id as sa\"; exit 1", block)

    def test_seed_plants_and_verifies(self):
        with open(os.path.join(ROOT, "lab", "seed-proxies.sql"), encoding="utf-8") as f:
            sql = f.read()
        for s in ("LAB ONLY", "LabProxyCmd", "LabProxyNoGrant", "LabProxyOff", "LabProxySnap",
                  "@login_name = N'lab_s49_user'", "@msdb_role = N'lab_s49_role'",
                  "@fixed_server_role = N'sysadmin'", "@login_name = N'sa'", "ALTER LOGIN lab_s49_user DISABLE",
                  "ALTER LOGIN lab_s49_identity DISABLE", "NEWID()", "@enabled = 0",
                  "(N'LabProxyCmd', 3), (N'LabProxyCmd', 12)", "(N'LabProxySnap', 4)"):
            self.assertIn(s, sql)
        for n in range(50080, 50087):
            self.assertIn(f"THROW {n}", sql)
        # Nothing runs a job, and no secret literal is planted or printed.
        for bad in ("sp_start_job", "sp_add_job", "xp_cmdshell", "SECRET = N'", "PRINT @secret", "PRINT @pw"):
            self.assertNotIn(bad, sql)


if __name__ == "__main__":
    unittest.main()
