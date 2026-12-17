"""Offline tests for lab/load/tempdb_pass.py. No SQL Server needed."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "lab", "load"))

import measure_collector as mc  # noqa: E402
import tempdb_pass as tp  # noqa: E402
from sqlhc.checks import DB_CHECKS, PRIV_PROBE, SERVER_CHECKS  # noqa: E402

SEP = "\x1f"
NONCE = "0123456789abcdef0123456789abcdef"
SCRIPT = os.path.join(ROOT, "lab", "load", "tempdb_pass.py")


def call(chk, db, seq=1):
    return {"run": 1, "seq": seq, "check": chk["id"], "db": db, "text_sha256_utf16": mc.text_hash(chk["sql"])}


def reading(idx, u, i, nonce=NONCE):
    return SEP.join(["TDB", nonce, str(idx), str(u), str(i)])


class PlanTests(unittest.TestCase):
    def test_plan_keeps_collector_order_and_dedupes_across_runs(self):
        s, d = SERVER_CHECKS[0], DB_CHECKS[0]
        docs = [{"calls": [call(PRIV_PROBE, "master", 1), call(s, "master", 2),
                           {"check": "DBLIST", "db": "master", "text_sha256_utf16": "X"}, call(d, "DemoShop", 3)]},
                {"calls": [call(PRIV_PROBE, "master", 1), call(s, "master", 2), call(d, "DemoShop", 3)]}]
        self.assertEqual(tp.plan_from_calls(docs), [{"check": "P01", "db": "master"},
                                                    {"check": s["id"], "db": "master"},
                                                    {"check": d["id"], "db": "DemoShop"}])

    def test_db_names_are_exact_case(self):
        d = DB_CHECKS[0]
        plan = tp.plan_from_calls([{"calls": [call(d, "Sales"), call(d, "sales")]}])
        self.assertEqual([p["db"] for p in plan], ["Sales", "sales"])

    def test_refusals(self):
        s = SERVER_CHECKS[0]
        bad_hash = dict(call(s, "master"), text_sha256_utf16=mc.text_hash(SERVER_CHECKS[1]["sql"]))
        for docs in ([{"calls": [bad_hash]}],
                     [{"calls": [dict(call(s, "master"), check="S999")]}],
                     [{"calls": [dict(call(s, "master"), check="OTHER")]}],  # skipped -> nothing left
                     [{"calls": [call(s, "Odd/Name")]}],
                     [{"calls": [call(s, " master")]}],
                     [{"calls": [call(s, "a]b")]}],
                     [{"calls": [dict(call(s, "master"), db=None)]}],
                     [{"calls": "x"}], [[]], [{"calls": []}]):
            with self.subTest(docs=docs):
                with self.assertRaises(tp.Refused):
                    tp.plan_from_calls(docs)


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.plan = [{"check": "P01", "db": "master"}, {"check": DB_CHECKS[0]["id"], "db": "DemoShop"}]

    def test_script_shape(self):
        sql = tp.script(self.plan, NONCE)
        self.assertEqual(sql.count("EXECUTE AS LOGIN = N'hc_reader';"), 2)
        self.assertEqual(sql.count("REVERT;"), 2)
        self.assertEqual(sql.count("dm_db_session_space_usage"), 3)  # base + one per pair
        self.assertIn("USE [DemoShop];", sql)
        self.assertIn(DB_CHECKS[0]["sql"], sql)
        # each check runs under impersonation and is followed by REVERT before its reading
        i = sql.index(DB_CHECKS[0]["sql"])
        self.assertLess(sql.rindex("EXECUTE AS LOGIN", 0, i), i)
        self.assertLess(i, sql.index("REVERT;", i))
        self.assertLess(sql.index("REVERT;", i), sql.index(f"'{NONCE}', 2,", i))

    def test_bad_nonce_refused(self):
        for n in ("", "ABC", NONCE + "0", "0123456789abcdef0123456789abcdeg"):
            with self.assertRaises(tp.Refused):
                tp.script(self.plan, n)

    def test_check_text_with_go_line_refused(self):
        self.assertFalse(tp._sql_ok("SELECT 1\nGO\nSELECT 2"))
        self.assertFalse(tp._sql_ok("SELECT 1\n  go 5"))
        self.assertFalse(tp._sql_ok(":setvar x 1\nSELECT 1"))
        self.assertFalse(tp._sql_ok("!!ls"))
        self.assertTrue(tp._sql_ok("SELECT good FROM t"))

    def test_every_catalog_check_is_scriptable(self):
        for c in SERVER_CHECKS + DB_CHECKS + [PRIV_PROBE]:
            self.assertTrue(tp._sql_ok(c["sql"]), c["id"])


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.plan = [{"check": "P01", "db": "master"}, {"check": "S01", "db": "master"}]

    def test_deltas(self):
        raw = "\n".join([reading(0, 10, 100), "check output line", reading(1, 10, 108), reading(2, 13, 120)])
        out = tp.parse(raw, self.plan, NONCE)
        self.assertEqual(out[0], {"check": "P01", "db": "master", "user_pages": 0, "internal_pages": 8,
                                  "tempdb_kb": 64})
        self.assertEqual(out[1]["tempdb_kb"], (3 + 12) * 8)

    def test_incomplete_cases(self):
        good = [reading(0, 0, 0), reading(1, 1, 1), reading(2, 2, 2)]
        cases = {
            "missing last": good[:2],
            "missing base": good[1:],
            "duplicate": good + [good[2]],
            "out of order": [good[0], good[2], good[1]],
            "foreign nonce": good[:2] + [reading(2, 2, 2, nonce="f" * 32)],
            "decreasing": [good[0], reading(1, 5, 5), reading(2, 4, 6)],
            "negative": [good[0], reading(1, -1, 1), good[2]],
            "plus sign": [good[0], reading(1, "+1", 1), good[2]],
            "non-ascii digit": [good[0], reading(1, "\u0665", 1), good[2]],
            "huge": [good[0], reading(1, "9" * 19, 1), good[2]],
            "leading zero": [good[0], reading(1, "01", 1), good[2]],
            "empty": [],
            "truncated after complete set": good + [SEP.join(["TDB", NONCE, "3"])],
            "overwide after complete set": good + [reading(3, 3, 3) + SEP + "x"],
            "truncated foreign nonce after complete set": good + [SEP.join(["TDB", "f" * 32])],
            "marker only": good + ["TDB"],
            "padded marker, short": good + [" TDB " + SEP + NONCE],
        }
        for name, lines in cases.items():
            with self.subTest(name):
                with self.assertRaises(tp.Incomplete):
                    tp.parse("\n".join(lines), self.plan, NONCE)

    def test_check_output_cannot_pose_as_reading(self):
        # A row that looks like a reading but carries no/another nonce is refused, not used.
        raw = "\n".join([reading(0, 0, 0), SEP.join(["TDB", "x", "1", "0", "0"]), reading(1, 0, 0), reading(2, 0, 0)])
        with self.assertRaises(tp.Incomplete):
            tp.parse(raw, self.plan, NONCE)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def run_cli(self, *a):
        return subprocess.run([sys.executable, "-I", SCRIPT, *a], capture_output=True, text=True, timeout=60)

    def p(self, n):
        return os.path.join(self.d, n)

    def test_round_trip_and_no_overwrite(self):
        with open(self.p("calls-1.json"), "w") as f:
            json.dump({"calls": [call(PRIV_PROBE, "master"), call(SERVER_CHECKS[0], "master", 2)]}, f)
        r = self.run_cli("script", "--calls", self.p("calls-1.json"), "--sql", self.p("pass.sql"),
                         "--plan", self.p("plan.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.p("plan.json")) as f:
            plan = json.load(f)
        self.assertRegex(plan["nonce"], r"^[0-9a-f]{32}$")
        with open(self.p("raw.txt"), "w") as f:
            f.write("\n".join(reading(k, k, 0, plan["nonce"]) for k in range(3)))
        r = self.run_cli("parse", "--plan", self.p("plan.json"), "--raw", self.p("raw.txt"), "--out", self.p("t.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.p("t.json")) as f:
            self.assertEqual([x["tempdb_kb"] for x in json.load(f)], [8, 8])
        r = self.run_cli("parse", "--plan", self.p("plan.json"), "--raw", self.p("raw.txt"), "--out", self.p("t.json"))
        self.assertEqual(r.returncode, 2)  # refuses to overwrite

    def test_incomplete_parse_exits_4_and_writes_nothing(self):
        with open(self.p("plan.json"), "w") as f:
            json.dump({"nonce": NONCE, "pairs": [{"check": "P01", "db": "master"}]}, f)
        with open(self.p("raw.txt"), "w") as f:
            f.write(reading(0, 0, 0))
        r = self.run_cli("parse", "--plan", self.p("plan.json"), "--raw", self.p("raw.txt"), "--out", self.p("t.json"))
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertFalse(os.path.exists(self.p("t.json")))

    def test_malformed_json_inputs_refused(self):
        for body in ('{"calls": [], "calls": []}', '{"calls": [NaN]}', "not json"):
            with self.subTest(body=body):
                path = self.p("c.json")
                with open(path, "w") as f:
                    f.write(body)
                r = self.run_cli("script", "--calls", path, "--sql", self.p("s.sql"), "--plan", self.p("pl.json"))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertFalse(os.path.exists(self.p("s.sql")))


if __name__ == "__main__":
    unittest.main()
