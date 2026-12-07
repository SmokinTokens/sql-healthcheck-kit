"""lab/assert-dbstate.py (lab proof 18): offline tests of its pass/fail gate, and that
lab/run-lab.sh seeds lab/seed-dbstate.sql and runs the assert."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-dbstate.py")
sys.path.insert(0, ROOT)

from sqlhc.checks import SERVER_CHECKS  # noqa: E402

S41 = next(c for c in SERVER_CHECKS if c["id"] == "S41")
SINGLE = ["StateSingle", "ONLINE", "SINGLE_USER",
          "ONLINE but SINGLE_USER: one connection at a time; confirm maintenance is over"]
RESTRICTED = ["StateRestricted", "ONLINE", "RESTRICTED_USER",
              "ONLINE but RESTRICTED_USER: only db_owner, dbcreator and sysadmin can connect; confirm it is intended"]
OFFLINE = ["StateOffline", "OFFLINE", "MULTI_USER",
           "OFFLINE: taken offline by a user action; confirm it is intended"]
HIDDEN = ["(not visible to this login)", "unknown", "unknown",
          "1 database(s) have files in sys.master_files but no sys.databases row this login can see; "
          "state unknown"]


def run_on(check, raw=None, dbs=("DemoShop",), restricted=("StateRestricted",), db=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                data = {"dbs": list(dbs), "results": {"server": {"S41": check},
                                                      "db": db if db is not None else {x: {} for x in dbs}}}
                if restricted is not None:
                    data["restricted_dbs"] = list(restricted)
                json.dump(data, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertDbStateTests(unittest.TestCase):
    def test_expected_rows_match_the_shipped_sql_notes(self):
        sql = S41["sql"]
        for row in (SINGLE, RESTRICTED, OFFLINE):
            self.assertIn("'" + row[3] + "'", sql)
        self.assertIn("database(s) have files in sys.master_files but no sys.databases row this login can see; "
                      "state unknown", sql)

    def test_pass_with_offline_listed(self):
        rc, out = run_on({"rows": [OFFLINE, SINGLE, RESTRICTED]})
        self.assertEqual(rc, 0, out)
        self.assertIn("StateOffline listed as OFFLINE", out)
        self.assertIn("its probe failed and the run skipped it", out)

    def test_pass_when_server_never_offered_restricted(self):
        rc, out = run_on({"rows": [OFFLINE, SINGLE, RESTRICTED]}, restricted=())
        self.assertEqual(rc, 0, out)
        self.assertIn("did not offer it as accessible", out)

    def test_pass_with_offline_hidden(self):
        rc, out = run_on({"rows": [HIDDEN, SINGLE, RESTRICTED]})
        self.assertEqual(rc, 0, out)
        self.assertIn("fail-closed", out)

    def test_failures(self):
        two_hidden = HIDDEN[:3] + [HIDDEN[3].replace("1 database", "2 database")]
        cases = {
            "missing single": {"rows": [OFFLINE, RESTRICTED]},
            "missing offline": {"rows": [SINGLE, RESTRICTED]},
            "missing restricted": {"rows": [OFFLINE, SINGLE]},
            "control listed": {"rows": [OFFLINE, SINGLE, RESTRICTED, ["StateOnline", "ONLINE", "MULTI_USER", "x"]]},
            "extra db": {"rows": [OFFLINE, SINGLE, RESTRICTED, ["msdb", "SUSPECT", "MULTI_USER", "x"]]},
            "both offline and hidden": {"rows": [OFFLINE, HIDDEN, SINGLE, RESTRICTED]},
            "hidden count 2": {"rows": [two_hidden, SINGLE, RESTRICTED]},
            "wrong note": {"rows": [OFFLINE[:3] + ["x"], SINGLE, RESTRICTED]},
            "wrong access": {"rows": [OFFLINE, SINGLE[:2] + ["RESTRICTED_USER", SINGLE[3]], RESTRICTED]},
            "restricted wrong access": {"rows": [OFFLINE, SINGLE, RESTRICTED[:2] + ["MULTI_USER", RESTRICTED[3]]]},
            "restricted wrong state": {"rows": [OFFLINE, SINGLE, ["StateRestricted", "OFFLINE"] + RESTRICTED[2:]]},
            "restricted wrong note": {"rows": [OFFLINE, SINGLE, RESTRICTED[:3] + ["x"]]},
            "duplicate": {"rows": [OFFLINE, SINGLE, SINGLE, RESTRICTED]},
            "errored": {"error": "boom"},
            "short row": {"rows": [OFFLINE[:3], SINGLE, RESTRICTED]},
            "non-string": {"rows": [OFFLINE, SINGLE[:3] + [1], RESTRICTED]},
            "no rows": {"rows": []},
            "rows not list": {"rows": "x"},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_restricted_must_not_be_opened(self):
        rows = {"rows": [OFFLINE, SINGLE, RESTRICTED]}
        bad = {
            "in dbs": dict(dbs=("DemoShop", "StateRestricted")),
            "in results.db": dict(db={"DemoShop": {}, "StateRestricted": {}}),
            "restricted_dbs missing": dict(restricted=None),
            "restricted_dbs other": dict(restricted=("DemoShop",)),
            "restricted_dbs extra": dict(restricted=("StateRestricted", "DemoShop")),
        }
        for name, kw in bad.items():
            rc, out = run_on(rows, **kw)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S41": NaN}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        r = subprocess.run([sys.executable, "-I", ASSERT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class RunLabWiringTests(unittest.TestCase):
    def test_seed_and_assert_wired(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            sh = f.read()
        seed = sh.index('as_sa "$HERE/seed-dbstate.sql"')
        reader = sh.index("hc_reader")
        self.assertLess(seed, sh.index('python3 "$HERE/assert-dbstate.py" "$OUT/results.json"'))
        self.assertTrue(reader > 0)
        # Seeded before the reader's run of the tool, like the other seeds.
        self.assertLess(seed, sh.index("python3 -m sqlhc --server"))

    def test_seed_plants_and_verifies(self):
        with open(os.path.join(ROOT, "lab", "seed-dbstate.sql"), encoding="utf-8") as f:
            sql = f.read()
        for s in ("LAB ONLY", "CREATE DATABASE StateOffline", "CREATE DATABASE StateSingle",
                  "CREATE DATABASE StateOnline", "CREATE DATABASE StateRestricted", "SET OFFLINE WITH NO_WAIT",
                  "SET SINGLE_USER WITH NO_WAIT", "StateRestricted SET RESTRICTED_USER WITH NO_WAIT",
                  "THROW 50041", "THROW 50042", "THROW 50043", "THROW 50044", "THROW 50045",
                  "N'StateOffline', N'StateSingle', N'StateRestricted'"):
            self.assertIn(s, sql)
        self.assertNotIn("ROLLBACK IMMEDIATE", sql)
        self.assertNotIn("EMERGENCY", sql.split("-- Run it as sa")[1])


if __name__ == "__main__":
    unittest.main()
