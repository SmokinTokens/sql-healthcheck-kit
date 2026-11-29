"""Offline tests for lab/load/measure_collector.py (collector timing wrapper). No SQL Server needed."""
import hashlib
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
from sqlhc import runner  # noqa: E402
from sqlhc.checks import DB_CHECKS, PRIV_PROBE, PROBE_SYSTEM_DBS, SERVER_CHECKS  # noqa: E402

SEP = "\x1f"


def sql_hash(text):
    """What a T-SQL capture computes, done independently: REPLACE chain + LTRIM/RTRIM, UTF-16LE."""
    t = text.replace("\r", "").replace("\n", " ").replace("\t", " ").strip(" ")
    return hashlib.sha256(t.encode("utf-16-le")).hexdigest().upper()


class FakeInner:
    """Answers the probes as a least-privilege login with one user database."""

    def __init__(self):
        self.seen = []
        self.base = ["sqlcmd", "-S", "x"]  # like runner.Sqlcmd.base; tag_host appends -H token

    def query(self, sql, db="master"):
        runner.guard(sql)
        self.seen.append((sql, db))
        if sql == PRIV_PROBE["sql"]:
            n = len(PRIV_PROBE["cols"])
            return 0, SEP.join(["0"] * (n - 2) + ["1", "1"]) + "\n(1 row affected)\n", ""
        if sql.startswith(mc.DBLIST_PREFIX):
            return 0, "DemoShop\n(1 row affected)\n", ""
        if "IS_ROLEMEMBER('db_owner')" in sql:
            return 0, SEP.join(["0"] * 16) + "\n(1 row affected)\n", ""
        return 0, "(0 rows affected)\n", ""


def ticking(step=0.05):
    t = [0.0]

    def clock():
        t[0] += step
        return t[0]
    return clock


class MeasureTests(unittest.TestCase):
    def test_wraps_every_collector_query_with_labels(self):
        inner = FakeInner()
        conn = mc.TimedConn(inner, run=1, clock=ticking(), wall=ticking())
        data = runner.collect(conn)
        self.assertEqual(data["dbs"], ["DemoShop"])
        labels = [c["check"] for c in conn.calls]
        n_p02 = len(PROBE_SYSTEM_DBS) + 1
        n = 1 + len(SERVER_CHECKS) + 1 + n_p02 + len(DB_CHECKS)  # P01, S*, DBLIST, P02 x n, D*
        self.assertEqual(len(conn.calls), n)
        self.assertEqual(labels[0], "P01")
        self.assertIn("DBLIST", labels)
        self.assertEqual(labels.count("P02"), n_p02)
        self.assertNotIn("OTHER", labels)
        self.assertEqual([c["seq"] for c in conn.calls], list(range(1, n + 1)))
        self.assertTrue(all(c["client_wall_ms"] > 0 for c in conn.calls))
        # The wrapper forwards exactly what the collector sent, in order.
        self.assertEqual([(c["sql"], c["db"]) for c in conn.calls], inner.seen)

    def test_every_check_is_labelled_by_its_own_id(self):
        conn = mc.TimedConn(FakeInner(), run=1, clock=ticking(), wall=ticking())
        runner.collect(conn)
        got = {c["check"] for c in conn.calls}
        for chk in SERVER_CHECKS + DB_CHECKS:
            self.assertIn(chk["id"], got)

    def test_hash_matches_sql_side_normalisation(self):
        for c in SERVER_CHECKS[:3] + DB_CHECKS[:2]:
            # sqlcmd hands the server the batch with a trailing newline before GO.
            self.assertEqual(mc.text_hash(c["sql"]), sql_hash(c["sql"] + "\n"))
            self.assertEqual(mc.text_hash(c["sql"]), sql_hash(c["sql"].replace("\n", "\r\n")))

    def test_hashes_are_distinct_per_check(self):
        hashes = [mc.text_hash(c["sql"]) for c in SERVER_CHECKS + DB_CHECKS]
        self.assertEqual(len(hashes), len(set(hashes)))

    def test_unknown_sql_is_other(self):
        self.assertEqual(mc.label_of("SELECT 1", mc.label_map()), "OTHER")

    def test_exception_keeps_the_row_and_reraises(self):
        class Boom:
            def query(self, sql, db="master"):
                raise subprocess.TimeoutExpired("sqlcmd", 1)
        conn = mc.TimedConn(Boom(), run=2, clock=ticking(), wall=ticking())
        with self.assertRaises(subprocess.TimeoutExpired):
            conn.query(SERVER_CHECKS[0]["sql"])
        self.assertEqual(len(conn.calls), 1)
        c = conn.calls[0]
        self.assertEqual((c["run"], c["check"], c["rc"], c["exception"]), (2, SERVER_CHECKS[0]["id"], None,
                                                                          "TimeoutExpired"))
        self.assertGreater(c["client_wall_ms"], 0)

    def test_summarize_median_min_max(self):
        calls = [{"check": "S01", "db": "master", "client_wall_ms": v} for v in (30.0, 10.0, 20.0, 40.0)]
        calls.append({"check": "D01", "db": "DemoShop", "client_wall_ms": 5.0})
        s = mc.summarize(calls)
        self.assertEqual(s, [
            {"check": "D01", "db": "DemoShop", "calls": 1, "min_ms": 5.0, "median_ms": 5.0, "max_ms": 5.0},
            {"check": "S01", "db": "master", "calls": 4, "min_ms": 10.0, "median_ms": 25.0, "max_ms": 40.0},
        ])

    def test_refuses_to_overwrite_output(self):
        with tempfile.NamedTemporaryFile() as f:
            with self.assertRaises(SystemExit):
                mc.main(["--run", "1", "--out", f.name, "--server", "x", "--user", "u"])

    def test_refuses_dangling_symlink_output(self):
        with tempfile.TemporaryDirectory() as d:
            link = os.path.join(d, "calls.json")
            os.symlink(os.path.join(d, "missing"), link)
            with self.assertRaises(SystemExit) as cm:
                mc.main(["--run", "1", "--out", link, "--server", "x", "--user", "u"])
            self.assertIn("refusing to overwrite", str(cm.exception))

    def test_refuses_missing_output_folder_before_sql(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as cm:
                mc.main(["--run", "1", "--out", os.path.join(d, "nope", "c.json"), "--server", "x", "--user", "u"])
            self.assertIn("output folder does not exist", str(cm.exception))

    def test_main_writes_json_and_exit_code(self):
        orig = runner.Sqlcmd
        runner.Sqlcmd = lambda *a, **k: FakeInner()
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "calls-1.json")
                rc = mc.main(["--run", "1", "--out", out, "--server", "x", "--user", "u"])
                self.assertEqual(rc, 0)
                with open(out, encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertEqual(doc["run"], 1)
                self.assertEqual(doc["check_errors"], [])
                self.assertEqual(sum(p["calls"] for p in doc["per_check"]), len(doc["calls"]))
        finally:
            runner.Sqlcmd = orig

    def test_main_sends_run_token_as_host_and_records_it(self):
        made = []

        def factory(*a, **k):
            made.append(FakeInner())
            return made[-1]
        orig = runner.Sqlcmd
        runner.Sqlcmd = factory
        try:
            toks = []
            with tempfile.TemporaryDirectory() as d:
                for n in (1, 2):
                    out = os.path.join(d, f"calls-{n}.json")
                    self.assertEqual(mc.main(["--run", str(n), "--out", out, "--server", "x", "--user", "u"]), 0)
                    with open(out, encoding="utf-8") as f:
                        doc = json.load(f)
                    tok = doc["host_token"]
                    self.assertRegex(tok, r"^hcload-[0-9a-f]{16}$")
                    self.assertEqual(made[-1].base[-2:], ["-H", tok])  # every login of the run sends it
                    self.assertTrue(all(c["host_token"] == tok for c in doc["calls"]))
                    toks.append(tok)
            self.assertNotEqual(toks[0], toks[1])  # fresh token per run
        finally:
            runner.Sqlcmd = orig

    def test_tag_host_refuses_bad_tokens(self):
        for bad in (None, "", "hcload-", "hcload-XYZ", "x -Q DROP", "hcload-0123456789abcdeF",
                    "hcload-0123456789abcdef0", "hcload-0123456789abcdef\n"):
            with self.assertRaises(ValueError):
                mc.tag_host(FakeInner(), bad)

    def test_exception_artifact_keeps_run_token(self):
        class TimesOut(FakeInner):
            def query(self, sql, db="master"):
                raise subprocess.TimeoutExpired("sqlcmd", 1)
        orig = runner.Sqlcmd
        runner.Sqlcmd = lambda *a, **k: TimesOut()
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "c.json")
                with self.assertRaises(subprocess.TimeoutExpired):
                    mc.main(["--run", "1", "--out", out, "--server", "x", "--user", "u"])
                with open(out, encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertRegex(doc["host_token"], r"^hcload-[0-9a-f]{16}$")
                self.assertEqual(doc["calls"][0]["host_token"], doc["host_token"])
        finally:
            runner.Sqlcmd = orig

    def test_main_exit_5_on_check_errors(self):
        class Failing(FakeInner):
            def query(self, sql, db="master"):
                if sql == SERVER_CHECKS[0]["sql"]:
                    return 1, "", "Msg 229, permission denied"
                return super().query(sql, db)
        orig = runner.Sqlcmd
        runner.Sqlcmd = lambda *a, **k: Failing()
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "calls-1.json")
                self.assertEqual(mc.main(["--run", "1", "--out", out, "--server", "x", "--user", "u"]), 5)
                with open(out, encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertIs(doc["complete"], False)
                self.assertEqual(doc["incomplete_reasons"], ["check_errors"])
        finally:
            runner.Sqlcmd = orig

    def test_main_complete_flag_on_clean_run(self):
        orig = runner.Sqlcmd
        runner.Sqlcmd = lambda *a, **k: FakeInner()
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "calls-1.json")
                self.assertEqual(mc.main(["--run", "1", "--out", out, "--server", "x", "--user", "u"]), 0)
                with open(out, encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertIs(doc["complete"], True)
                self.assertEqual((doc["incomplete_reasons"], doc["skipped_dbs"]), ([], []))
                self.assertTrue(all("out_chars" in c and "out_bytes" not in c for c in doc["calls"]))
        finally:
            runner.Sqlcmd = orig

    def test_main_skipped_db_is_incomplete_exit_6(self):
        class OddName(FakeInner):
            def query(self, sql, db="master"):
                if sql.startswith(mc.DBLIST_PREFIX):
                    self.seen.append((sql, db))
                    return 0, "DemoShop\nOdd/Name\n(2 rows affected)\n", ""
                return super().query(sql, db)
        orig = runner.Sqlcmd
        runner.Sqlcmd = lambda *a, **k: OddName()
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "calls-1.json")
                self.assertEqual(mc.main(["--run", "1", "--out", out, "--server", "x", "--user", "u"]), 6)
                with open(out, encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertEqual(doc["skipped_dbs"], ["Odd/Name"])
                self.assertEqual(doc["dbs"], ["DemoShop"])
                self.assertIs(doc["complete"], False)
                self.assertEqual(doc["incomplete_reasons"], ["skipped_dbs"])
        finally:
            runner.Sqlcmd = orig

    def test_main_exception_writes_incomplete_artifact_then_reraises(self):
        class TimesOut(FakeInner):
            def query(self, sql, db="master"):
                if sql == SERVER_CHECKS[1]["sql"]:
                    raise subprocess.TimeoutExpired("sqlcmd", 1)
                return super().query(sql, db)
        orig = runner.Sqlcmd
        runner.Sqlcmd = lambda *a, **k: TimesOut()
        try:
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "calls-1.json")
                with self.assertRaises(subprocess.TimeoutExpired):
                    mc.main(["--run", "1", "--out", out, "--server", "x", "--user", "u"])
                with open(out, encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertIs(doc["complete"], False)
                self.assertEqual((doc["incomplete_reasons"], doc["exception"]), (["exception"], "TimeoutExpired"))
                # P01, S first check, then the timed-out call itself.
                self.assertEqual(len(doc["calls"]), 3)
                self.assertEqual(doc["calls"][-1]["exception"], "TimeoutExpired")
                self.assertEqual(sum(p["calls"] for p in doc["per_check"]), 3)
        finally:
            runner.Sqlcmd = orig

    def test_main_exception_survives_failed_artifact_write(self):
        class TimesOut(FakeInner):
            def query(self, sql, db="master"):
                raise subprocess.TimeoutExpired("sqlcmd", 1)
        orig, orig_w = runner.Sqlcmd, mc.write_doc
        runner.Sqlcmd = lambda *a, **k: TimesOut()

        def bad_write(path, doc):
            raise OSError("disk full")
        mc.write_doc = bad_write
        try:
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(subprocess.TimeoutExpired):
                    mc.main(["--run", "1", "--out", os.path.join(d, "c.json"), "--server", "x", "--user", "u"])
        finally:
            runner.Sqlcmd, mc.write_doc = orig, orig_w

    def test_main_exception_survives_failed_write_and_broken_stderr(self):
        class TimesOut(FakeInner):
            def query(self, sql, db="master"):
                raise subprocess.TimeoutExpired("sqlcmd", 1)

        class BrokenStream:
            def write(self, s):
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self):
                raise BrokenPipeError(32, "Broken pipe")

        def bad_write(path, doc):
            raise OSError("disk full")
        orig, orig_w, orig_err = runner.Sqlcmd, mc.write_doc, sys.stderr
        runner.Sqlcmd = lambda *a, **k: TimesOut()
        mc.write_doc = bad_write
        try:
            with tempfile.TemporaryDirectory() as d:
                sys.stderr = BrokenStream()
                try:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        mc.main(["--run", "1", "--out", os.path.join(d, "c.json"), "--server", "x", "--user", "u"])
                finally:
                    sys.stderr = orig_err
        finally:
            runner.Sqlcmd, mc.write_doc = orig, orig_w


if __name__ == "__main__":
    unittest.main()
