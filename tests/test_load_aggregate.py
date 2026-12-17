"""Offline tests for lab/load/aggregate.py and the lab/load/xe-*.sql capture. No SQL Server needed."""
import calendar
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "lab", "load"))

import aggregate  # noqa: E402
import measure_collector as mc  # noqa: E402
from sqlhc import runner  # noqa: E402
from sqlhc.checks import DB_CHECKS, PRIV_PROBE, SERVER_CHECKS  # noqa: E402

SEP = "\x1f"
# 2026-01-01T00:00:00Z: fixture call start_epoch values are offsets from this, on the same
# clock as the XE timestamps, so each XE row falls inside its call window.
E0 = calendar.timegm(datetime.datetime(2026, 1, 1).timetuple())
LOAD = os.path.join(ROOT, "lab", "load")


def sql_hash(text):
    """What xe-export.sql computes, done independently: T-SQL REPLACE chain + LTRIM/RTRIM."""
    t = text.replace("\r", "").replace("\n", " ").replace("\t", " ").strip(" ")
    return hashlib.sha256(t.encode("utf-16-le")).hexdigest().upper()


def tok(run):
    """Fixture run token, as measure_collector.new_run_token makes (one per calls file)."""
    return f"hcload-{run:016x}"


def host_hex(name):
    """What xe-export.sql prints for client_hostname: UTF-16LE bytes as upper hex (CONVERT style 2).
    "" and "NULL" pass through unchanged (sqlcmd prints NULL for a missing action)."""
    return name if name in ("", "NULL") else name.encode("utf-16-le").hex().upper()


def xe_line(ts, db, cpu_us, reads, text, writes=0, session="55", run=1, token=None):
    return SEP.join(["XE", ts, session, db, str(cpu_us * 2), str(cpu_us), str(reads), "0", str(writes), "1", "OK",
                     sql_hash(text), host_hex(tok(run) if token is None else token)])


def xef(lines, files=1):
    """The XEF trailer xe-export.sql prints: .xel file count and event count."""
    return SEP.join(["XEF", str(files), str(sum(1 for ln in lines if ln.split(SEP)[0] == "XE"))])


def raw_line(ts, metrics, h, db="master", run=1):
    """metrics = (duration, cpu, logical, physical, writes, rows) as strings."""
    return SEP.join(["XE", ts, "55", db, *metrics, "OK", h, host_hex(tok(run))])


class AggregateTests(unittest.TestCase):
    def setUp(self):
        self.s1, self.d1 = SERVER_CHECKS[0], DB_CHECKS[0]

    def doc(self, run, t0):
        calls = []
        for i, (chk, db) in enumerate(((self.s1, "master"), (self.d1, "DemoShop"))):
            calls.append({"run": run, "seq": i + 1, "check": chk["id"], "db": db, "start_epoch": E0 + t0 + i,
                          "client_wall_ms": 40.0, "rc": 0, "text_sha256_utf16": mc.text_hash(chk["sql"]),
                          "host_token": tok(run)})
        return {"run": run, "host_token": tok(run), "complete": True, "incomplete_reasons": [], "calls": calls,
                "check_errors": []}

    def test_join_in_time_order_across_runs(self):
        docs = [self.doc(1, 1), self.doc(2, 61)]
        xe = aggregate.parse_xe("\n".join([
            xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"] + "\n"),
            xe_line("2026-01-01T00:00:02", "DemoShop", 3000, 30, self.d1["sql"] + "\n"),
            xe_line("2026-01-01T00:01:01", "master", 2000, 20, self.s1["sql"] + "\n", run=2),
            xe_line("2026-01-01T00:01:02", "DemoShop", 4000, 40, self.d1["sql"] + "\n", run=2),
            "garbage line",
        ]))
        rows, unmatched = aggregate.join(docs, xe, [{"check": self.d1["id"], "db": "DemoShop", "tempdb_kb": 16}])
        self.assertEqual(unmatched, [])
        self.assertEqual([r["cpu_ms"] for r in rows], [1.0, 3.0, 2.0, 4.0])
        self.assertEqual([r["run"] for r in rows], [1, 1, 2, 2])
        self.assertEqual(rows[1]["tempdb_kb"], 16)
        self.assertTrue(all(r["matched"] == "yes" for r in rows))
        md = aggregate.summary(rows, unmatched, docs, ["image: test"])
        self.assertIn(f"| {self.d1['id']} | DemoShop |", md)
        self.assertIn("matched to Extended Events: 4", md)
        self.assertIn("- image: test", md)

    def test_unmatched_reported_not_dropped(self):
        docs = [self.doc(1, 1)]
        xe = aggregate.parse_xe(xe_line("2026-01-01T00:00:01", "tempdb", 9, 9, "SELECT 1"))
        rows, unmatched = aggregate.join(docs, xe)
        self.assertEqual(len(unmatched), 1)
        self.assertEqual([r["matched"] for r in rows], ["no", "no"])
        md = aggregate.summary(rows, unmatched, docs)
        self.assertIn("unmatched XE rows: 1", md)
        self.assertIn("## Unmatched XE rows", md)

    def test_same_hash_other_database_does_not_match(self):
        docs = [self.doc(1, 1)]
        xe = aggregate.parse_xe(xe_line("2026-01-01T00:00:01", "tempdb", 9, 9, self.d1["sql"]))
        rows, unmatched = aggregate.join(docs, xe)
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(rows[1]["matched"], "no")

    def test_main_writes_csv_and_summary_without_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            cp, xp = os.path.join(d, "calls-1.json"), os.path.join(d, "xe.txt")
            with open(cp, "w") as f:
                json.dump(self.doc(1, 1), f)
            with open(xp, "w") as f:
                f.write(xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"]) + "\n")
            args = ["--calls", cp, "--xe", xp, "--csv", os.path.join(d, "o.csv"), "--summary", os.path.join(d, "s.md")]
            self.assertEqual(aggregate.main(args), 0)
            with open(os.path.join(d, "o.csv")) as f:
                lines = f.read().splitlines()
            self.assertEqual(lines[0].split(","), list(aggregate.CSV_COLS))
            self.assertEqual(len(lines), 3)
            with self.assertRaises(FileExistsError):
                aggregate.main(args)

    def test_non_strict_output_never_claims_complete(self):
        with tempfile.TemporaryDirectory() as d:
            cp, xp = os.path.join(d, "calls-1.json"), os.path.join(d, "xe.txt")
            with open(cp, "w") as f:
                json.dump(self.doc(1, 1), f)
            with open(xp, "w") as f:
                f.write("")
            import contextlib
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = aggregate.main(["--calls", cp, "--xe", xp, "--csv", os.path.join(d, "o.csv"),
                                     "--summary", os.path.join(d, "s.md")])
            # No XE data at all: lax mode must not pass (exit 4), and never claims complete.
            self.assertEqual(rc, 4)
            res = json.loads(buf.getvalue())
            self.assertFalse(res["strict"])
            self.assertFalse(res["complete"])
            self.assertTrue(res["no_match"])


class LaxModeTests(unittest.TestCase):
    """Without --strict: 0 matched calls fails, a partial match warns with counts, a full match passes."""

    def setUp(self):
        self.s1, self.d1 = SERVER_CHECKS[0], DB_CHECKS[0]

    def doc(self):
        calls = []
        for i, (chk, db) in enumerate(((self.s1, "master"), (self.d1, "DemoShop"))):
            calls.append({"run": 1, "seq": i + 1, "check": chk["id"], "db": db, "start_epoch": E0 + 1 + i,
                          "client_wall_ms": 40.0, "rc": 0, "text_sha256_utf16": mc.text_hash(chk["sql"]),
                          "host_token": tok(1)})
        return {"run": 1, "host_token": tok(1), "complete": True, "incomplete_reasons": [], "calls": calls,
                "check_errors": []}

    def run_lax(self, xe_lines, docs=None):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            cp, xp = os.path.join(d, "calls-1.json"), os.path.join(d, "xe.txt")
            with open(cp, "w") as f:
                json.dump(self.doc() if docs is None else docs, f)
            with open(xp, "w") as f:
                f.write("\n".join(xe_lines) + "\n")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = aggregate.main(["--calls", cp, "--xe", xp, "--csv", os.path.join(d, "o.csv"),
                                     "--summary", os.path.join(d, "s.md")])
            with open(os.path.join(d, "s.md")) as f:
                md = f.read()
        return rc, json.loads(out.getvalue()), err.getvalue(), md

    def line(self, n):
        chk, db = ((self.s1, "master"), (self.d1, "DemoShop"))[n]
        return xe_line(f"2026-01-01T00:00:0{n + 1}", db, 1000, 10, chk["sql"])

    def test_zero_matched_fails(self):
        rc, res, err, md = self.run_lax([xe_line("2026-01-01T00:00:01", "tempdb", 9, 9, "SELECT 1")])
        self.assertEqual(rc, 4)
        self.assertEqual(res["matched"], 0)
        self.assertTrue(res["no_match"])
        self.assertFalse(res["complete"])
        self.assertIn("ERROR: matched 0 of 2 calls", err)
        self.assertIn("NO CALL MATCHED AN EXTENDED EVENTS ROW - NOT USABLE AS EVIDENCE", md)

    def test_zero_matched_with_only_malformed_lines_fails(self):
        # The November run-4 shape: every XE line has the old column count, so all are malformed.
        old = SEP.join(self.line(0).split(SEP)[:-1])  # 12 columns, no host_token
        rc, res, err, md = self.run_lax([old, old, old])
        self.assertEqual(rc, 4)
        self.assertEqual((res["matched"], res["malformed_xe"]), (0, 3))
        self.assertIn("matched 0 of 2 calls", " ".join(res["warnings"]))
        self.assertIn("3 malformed Extended Events lines", res["warnings"])
        self.assertIn("ERROR: 3 malformed Extended Events lines", err)

    def test_no_calls_recorded_fails(self):
        doc = self.doc()
        doc["calls"] = []
        rc, res, err, _ = self.run_lax([self.line(0)], docs=doc)
        self.assertEqual(rc, 4)
        self.assertEqual(res["rows"], 0)
        self.assertIn("no calls recorded", res["warnings"])

    def test_partial_match_warns_with_counts(self):
        rc, res, err, md = self.run_lax([self.line(0)])
        self.assertEqual(rc, 0)
        self.assertEqual(res["matched"], 1)
        self.assertFalse(res["no_match"])
        self.assertFalse(res["complete"])
        self.assertEqual(res["warnings"], ["matched 1 of 2 calls to Extended Events rows (1 unmatched)"])
        self.assertIn("WARNING: matched 1 of 2 calls", err)
        self.assertIn("WARNING - PARTIAL DATA (not checked with --strict)", md)
        self.assertIn("- matched 1 of 2 calls to Extended Events rows (1 unmatched)", md)

    def test_full_match_with_malformed_line_warns(self):
        bad = SEP.join(["XE", "2026-01-01T00:00:09", "55", "master", "1", "2"])
        rc, res, err, md = self.run_lax([self.line(0), self.line(1), bad])
        self.assertEqual(rc, 0)
        self.assertEqual(res["warnings"], ["1 malformed Extended Events lines"])
        self.assertIn("WARNING: 1 malformed", err)

    def test_full_match_passes_quietly(self):
        rc, res, err, md = self.run_lax([self.line(0), self.line(1)])
        self.assertEqual(rc, 0)
        self.assertEqual(res["matched"], 2)
        self.assertEqual(res["warnings"], [])
        self.assertFalse(res["no_match"])
        self.assertFalse(res["complete"])  # lax never claims complete
        self.assertEqual(err, "")
        self.assertNotIn("WARNING", md)
        self.assertNotIn("NOT USABLE", md)


class ParseTests(unittest.TestCase):
    H = sql_hash("SELECT 1")

    def test_noise_lines_ignored_not_malformed(self):
        bad = []
        rows = aggregate.parse_xe("Changed database context\n\n(3 rows affected)\nXEN" + SEP + "x", bad)
        self.assertEqual((rows, bad), ([], []))

    def test_malformed_xe_lines_are_counted(self):
        cases = [
            SEP.join(["XE", "2026-01-01T00:00:01", "55", "master", "1", "2"]),            # short
            raw_line("2026-01-01T00:00:01", ("1", "2", "x", "0", "0", "1"), self.H),     # non-numeric
            raw_line("2026-01-01T00:00:01", ("1", "-2", "0", "0", "0", "1"), self.H),    # negative
            raw_line("2026-01-01T00:00:01", ("1", "\u00b2", "0", "0", "0", "1"), self.H),  # superscript digit
            raw_line("2026-01-01T00:00:01", ("9" * 40, "1", "0", "0", "0", "1"), self.H),  # huge
            raw_line("2026-01-01T00:00:01", ("1", "1", "0", "0", "0", "1"), "ABC"),       # short hash
            raw_line("2026-01-01T00:00:01", ("1", "1", "0", "0", "0", "1"), "G" * 64),    # non-hex hash
            raw_line("", ("1", "1", "0", "0", "0", "1"), self.H),                          # no timestamp
        ]
        bad = []
        rows = aggregate.parse_xe("\n".join(cases), bad)
        self.assertEqual(rows, [])
        self.assertEqual(bad, list(range(1, len(cases) + 1)))

    def test_null_metric_is_none_not_zero(self):
        rows = aggregate.parse_xe(raw_line("2026-01-01T00:00:01", ("1", "1", "NULL", "", "0", "1"), self.H.lower()))
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["logical_reads"])
        self.assertIsNone(rows[0]["physical_reads"])
        self.assertEqual(rows[0]["text_sha256_utf16"], self.H)


class StrictTests(unittest.TestCase):
    """--strict: partial or failed measurements must never look like a normal summary."""

    def setUp(self):
        self.s1 = SERVER_CHECKS[0]

    def doc(self, run, errors=()):
        return {"run": run, "host_token": tok(run), "complete": not errors,
                "incomplete_reasons": ["check_errors"] if errors else [],
                "check_errors": list(errors), "skipped_dbs": [], "calls": [
                    {"run": run, "seq": 1, "check": self.s1["id"], "db": "master", "start_epoch": E0 + run,
                     "client_wall_ms": 40.0, "rc": 0, "text_sha256_utf16": mc.text_hash(self.s1["sql"]),
                     "host_token": tok(run)}]}

    def run_main(self, d, docs, xe_lines, tempdb, extra=(), trailer=True):
        paths = []
        for doc in docs:
            p = os.path.join(d, f"calls-{doc['run']}.json")
            with open(p, "w") as f:
                json.dump(doc, f)
            paths.append(p)
        xp, tp = os.path.join(d, "xe.txt"), os.path.join(d, "t.json")
        with open(xp, "w") as f:
            f.write("\n".join(list(xe_lines) + ([xef(xe_lines)] if trailer else [])) + "\n")
        args = ["--strict", "--calls", *paths, "--xe", xp, "--csv", os.path.join(d, "o.csv"),
                "--summary", os.path.join(d, "s.md"), *extra]
        if tempdb is not None:
            with open(tp, "w") as f:
                json.dump(tempdb, f)
            args += ["--tempdb", tp]
        rc = aggregate.main(args)
        with open(os.path.join(d, "s.md")) as f:
            return rc, f.read()

    def full(self, runs=3):
        docs = [self.doc(n) for n in range(1, runs + 1)]
        xe = [xe_line(f"2026-01-01T00:00:0{n}", "master", 1000, 10, self.s1["sql"], run=n) for n in range(1, runs + 1)]
        tdb = [{"check": self.s1["id"], "db": "master", "tempdb_kb": 0}]
        return docs, xe, tdb

    def assert_incomplete(self, docs, xe, tdb, want, extra=("--expect-runs", "3")):
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe, tdb, list(extra))
        self.assertEqual(rc, 4)
        self.assertIn("INCOMPLETE - NOT USABLE AS EVIDENCE", md)
        self.assertIn(want, md)
        return md

    def test_complete_three_runs_pass(self):
        docs, xe, tdb = self.full()
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe, tdb, ["--expect-runs", "3"])
        self.assertEqual(rc, 0)
        self.assertNotIn("INCOMPLETE", md)

    def test_no_xe_events_is_incomplete_not_zero_cost(self):
        docs, _, tdb = self.full()
        self.assert_incomplete(docs, [], tdb, "3 of 3 calls have no Extended Events row")

    def test_missing_run_check_errors_tempdb_and_harness_failure(self):
        docs, xe, _ = self.full(2)
        docs[1] = self.doc(2, ["S01: boom"])
        md = self.assert_incomplete(docs, xe, None, "expected runs 1..3, got [1, 2]",
                                    ("--expect-runs", "3", "--harness-failure", "background workload failed 2 passes"))
        for want in ("run 2: 1 check errors", "tempdb pass missing or empty", "background workload failed 2 passes",
                     "run 2: calls file not complete (check_errors)"):
            self.assertIn(want, md)

    def test_calls_file_marked_incomplete_is_incomplete(self):
        # e.g. measure_collector's artifact after a timeout: complete false, reason "exception"
        docs, xe, tdb = self.full()
        docs[0]["complete"] = False
        docs[0]["incomplete_reasons"] = ["exception"]
        self.assert_incomplete(docs, xe, tdb, "run 1: calls file not complete (exception)")

    def test_calls_file_without_complete_flag_is_incomplete(self):
        docs, xe, tdb = self.full()
        del docs[2]["complete"]
        self.assert_incomplete(docs, xe, tdb, "run 3: calls file not complete (no complete flag)")

    def test_skipped_dbs_is_incomplete_even_if_flag_says_complete(self):
        docs, xe, tdb = self.full()
        docs[1]["skipped_dbs"] = ["Odd/Name"]
        self.assert_incomplete(docs, xe, tdb, "run 2: 1 databases skipped")

    def test_call_without_rc_is_incomplete(self):
        # an exception row from measure_collector has rc None: never counted as a clean call
        docs, xe, tdb = self.full()
        docs[0]["calls"][0]["rc"] = None
        self.assert_incomplete(docs, xe, tdb, "1 calls returned nonzero or no rc")

    def test_malformed_xe_line_is_incomplete(self):
        docs, xe, tdb = self.full()
        xe.append(raw_line("2026-01-01T00:00:09", ("1", "oops", "0", "0", "0", "1"), sql_hash("SELECT 1")))
        self.assert_incomplete(docs, xe, tdb, "1 malformed Extended Events lines")

    def test_null_metric_on_matched_call_is_incomplete(self):
        docs, xe, tdb = self.full()
        xe[0] = raw_line("2026-01-01T00:00:01", ("2000", "1000", "NULL", "0", "0", "1"), sql_hash(self.s1["sql"]))
        md = self.assert_incomplete(docs, xe, tdb, "1 matched calls have a NULL server metric")
        self.assertNotIn("None", md)

    def test_null_row_count_on_matched_call_is_incomplete(self):
        docs, xe, tdb = self.full()
        xe[1] = raw_line("2026-01-01T00:00:02", ("2000", "1000", "10", "0", "0", "NULL"), sql_hash(self.s1["sql"]), run=2)
        self.assert_incomplete(docs, xe, tdb, "1 matched calls have a NULL server metric")

    def test_tempdb_entry_without_a_number_is_not_a_reading(self):
        docs, xe, _ = self.full()
        for bad in (None, "", "0", True, -1, float("nan"), float("inf")):
            tdb = [{"check": self.s1["id"], "db": "master", "tempdb_kb": bad}]
            md = self.assert_incomplete(docs, xe, tdb, "1 tempdb entries have no valid reading")
            self.assertIn("1 check/db pairs have no tempdb reading", md)
        tdb = [{"check": self.s1["id"], "db": "master"}]
        self.assert_incomplete(docs, xe, tdb, "1 tempdb entries have no valid reading")

    def test_conflicting_tempdb_readings_are_incomplete(self):
        docs, xe, _ = self.full()
        tdb = [{"check": self.s1["id"], "db": "master", "tempdb_kb": 0},
               {"check": self.s1["id"], "db": "master", "tempdb_kb": 64}]
        self.assert_incomplete(docs, xe, tdb, "1 check/db pairs have conflicting tempdb readings")

    # --- pre-publish findings: XE file bound, call time window, exact database names ---

    def test_missing_or_bad_xef_trailer_is_incomplete(self):
        docs, xe, tdb = self.full()
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe, tdb, ["--expect-runs", "3"], trailer=False)
        self.assertEqual(rc, 4)
        self.assertIn("export has 0 XEF trailer lines (need exactly 1)", md)
        self.assert_incomplete(docs, xe + [xef(xe)], tdb, "export has 2 XEF trailer lines")
        self.assert_incomplete(docs, xe + [SEP.join(["XEF", "x", "3"])], tdb, "1 malformed Extended Events lines")

    def test_rollover_or_stale_xel_file_is_incomplete(self):
        docs, xe, tdb = self.full()
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe + [xef(xe, files=2)], tdb, ["--expect-runs", "3"], trailer=False)
        self.assertEqual(rc, 4)
        self.assertIn("capture spans 2 .xel files (rollover or stale file; need 1)", md)

    def test_xef_event_count_must_match_rows(self):
        docs, xe, tdb = self.full()
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe + [SEP.join(["XEF", "1", "5"])], tdb, ["--expect-runs", "3"],
                                   trailer=False)
        self.assertEqual(rc, 4)
        self.assertIn("lists 3 rows but the trailer counts 5 events", md)

    def test_xe_event_outside_call_window_never_matches(self):
        # a Nov call must not take a Jan event with the same hash (stale file / other capture)
        docs, _, tdb = self.full()
        for d in docs:
            d["calls"][0]["start_epoch"] = calendar.timegm(datetime.datetime(2025, 11, 1).timetuple()) + d["run"]
        xe = [xe_line(f"2026-01-01T00:00:0{n}", "master", 1000, 10, self.s1["sql"]) for n in (1, 2, 3)]
        md = self.assert_incomplete(docs, xe, tdb, "3 Extended Events rows fall outside their call's time window")
        self.assertIn("3 of 3 calls have no Extended Events row", md)

    # --- run membership: per-run host token (sqlcmd -H) carried by calls and events ---

    def test_wrong_run_event_inside_window_never_matches(self):
        # Pre-publish MED: an earlier capture's event with the same hash, database and a time
        # inside the call window (and its tolerance) must not pass --strict as this run's cost.
        docs, xe, tdb = self.full()
        stale = xe_line("2026-01-01T00:00:01.010", "master", 9000, 99, self.s1["sql"], token=tok(0xBAD))
        rows, un = aggregate.join(docs, aggregate.parse_xe("\n".join([stale] + xe[1:])))
        self.assertEqual(rows[0]["matched"], "no")  # run 1 did not take the stale event
        self.assertEqual(len(un), 1)
        md = self.assert_incomplete(docs, [stale] + xe[1:], tdb,
                                    "1 Extended Events rows carry no run token of these calls files")
        self.assertIn("1 of 3 calls have no Extended Events row", md)
        self.assertIn("1 Extended Events rows match no call", md)
        # Same stale row present next to the real one: the real one still matches, strict still fails.
        rows, un = aggregate.join(docs, aggregate.parse_xe("\n".join([stale] + xe)))
        self.assertEqual([r["cpu_ms"] for r in rows], [1.0, 1.0, 1.0])
        self.assertEqual(len(un), 1)
        self.assert_incomplete(docs, [stale] + xe, tdb, "1 Extended Events rows carry no run token")

    def test_event_with_another_runs_token_does_not_match_this_run(self):
        # run 1's only event carries run 3's token: run 1 stays unmatched (never borrows it).
        docs, xe, tdb = self.full()
        xe[0] = xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"], run=3)
        rows, _ = aggregate.join(docs, aggregate.parse_xe("\n".join(xe)), tol_s=0)
        self.assertEqual([r["matched"] for r in rows], ["no", "yes", "yes"])

    def test_event_without_token_is_not_matched(self):
        docs, xe, tdb = self.full()
        for missing in ("", "NULL"):
            lines = list(xe)
            lines[0] = xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"], token=missing)
            md = self.assert_incomplete(docs, lines, tdb, "1 Extended Events rows carry no run token")
            self.assertIn("1 of 3 calls have no Extended Events row", md)

    def test_calls_without_valid_token_are_incomplete_and_unmatched(self):
        for bad in (None, "", "hcload-XYZ", "hcload-0000000000000001\n", 7):
            docs, xe, tdb = self.full()
            docs[0]["host_token"] = bad
            for c in docs[0]["calls"]:
                c["host_token"] = bad
            md = self.assert_incomplete(docs, xe, tdb, "run 1: calls file has no valid host_token")
            self.assertIn("1 of 3 calls have no Extended Events row", md)
        docs, xe, tdb = self.full()
        del docs[1]["host_token"]
        self.assert_incomplete(docs, xe, tdb, "run 2: calls file has no valid host_token")

    def test_call_token_must_equal_its_files_token(self):
        docs, xe, tdb = self.full()
        docs[1]["calls"][0]["host_token"] = tok(1)  # a call copied from run 1
        self.assert_incomplete(docs, xe, tdb, "run 2: 1 calls do not carry the file's host_token")

    def test_calls_files_sharing_a_token_are_incomplete(self):
        docs, xe, tdb = self.full()
        for c in docs[2]["calls"]:
            c["host_token"] = tok(2)
        docs[2]["host_token"] = tok(2)
        xe[2] = xe_line("2026-01-01T00:00:03", "master", 1000, 10, self.s1["sql"], run=2)
        self.assert_incomplete(docs, xe, tdb, "two or more calls files share a host_token")

    def test_padded_or_multiline_hostname_is_not_this_runs_token(self):
        # Review MED (207eea0): sqlcmd output is trimmed and split by line, so a raw hostname
        # ' hcload-...' or 'hcload-...\nsuffix' used to pass strict as run 1. Hex export keeps
        # the exact value; it never equals the token, so the row is foreign and strict fails.
        for host in (" " + tok(1), tok(1) + " ", tok(1) + "\n", tok(1) + "\nforeign-host-suffix",
                     tok(1) + SEP + "x", "\t" + tok(1), tok(1).upper()):
            docs, xe, tdb = self.full()
            xe[0] = xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"], token=host)
            rows, _ = aggregate.join(docs, aggregate.parse_xe("\n".join(xe)))
            self.assertEqual(rows[0]["matched"], "no", repr(host))
            md = self.assert_incomplete(docs, xe, tdb, "1 Extended Events rows carry no run token")
            self.assertIn("1 of 3 calls have no Extended Events row", md)

    def test_host_field_that_is_not_utf16_hex_is_malformed(self):
        good = host_hex(tok(1))
        # (Edge spaces around the hex are sqlcmd padding and harmless: hex itself has no spaces.)
        for bad in (tok(1), good.lower(), good[:-2], good + "0", "0x" + good, "00D8"):  # 00D8 = lone surrogate
            line = xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"]).rsplit(SEP, 1)[0]
            bad_lines, tr = [], []
            self.assertEqual(aggregate.parse_xe(line + SEP + bad, bad_lines, tr), [], repr(bad))
            self.assertEqual(bad_lines, [1], repr(bad))
        self.assertIsNone(aggregate.decode_host("NULL"))
        self.assertEqual(aggregate.decode_host(good), tok(1))

    def test_setup_rows_with_foreign_token_keep_strict_failing(self):
        docs, xe, tdb = self.full()
        for n in range(1, 4):
            xe.append(xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET ANSI_NULLS ON", token=tok(0xBAD)))
        self.assert_incomplete(docs, xe, tdb, "3 Extended Events rows carry no run token")

    def test_window_bounds_and_tolerance(self):
        c = {"start_epoch": E0 + 10, "client_wall_ms": 500.0}  # window 00:00:10.0 .. 00:00:10.5
        row = aggregate.parse_xe(xe_line("2026-01-01T00:00:10.4", "master", 1, 1, "x"))[0]
        self.assertTrue(aggregate.in_window(row, c, 0))
        late = aggregate.parse_xe(xe_line("2026-01-01T00:00:11.0", "master", 1, 1, "x"))[0]
        self.assertFalse(aggregate.in_window(late, c, 0))
        self.assertTrue(aggregate.in_window(late, c, 1.0))
        early = aggregate.parse_xe(xe_line("2026-01-01T00:00:08.9", "master", 1, 1, "x"))[0]
        self.assertFalse(aggregate.in_window(early, c, 1.0))
        for bad in ({"client_wall_ms": 1.0}, {"start_epoch": E0, "client_wall_ms": None}):
            self.assertFalse(aggregate.in_window(row, bad, 60))

    def test_window_tolerance_flag_is_bounded(self):
        docs, xe, tdb = self.full()
        import contextlib
        import io
        for bad in ("-1", "61", "nan", "inf"):
            err = io.StringIO()
            with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    self.run_main(d, docs, xe, tdb, ["--window-tolerance-s", bad])
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("--window-tolerance-s must be a number from 0 to 60", err.getvalue())
        for ok in ("0", "0.5", "60"):
            with tempfile.TemporaryDirectory() as d:
                rc, md = self.run_main(d, docs, xe, tdb, ["--expect-runs", "3", "--window-tolerance-s", ok])
            self.assertEqual(rc, 0, md)

    def test_window_edge_is_exact_not_float_rounded(self):
        # start 00:00:01, wall 1000 ms -> window ends at 00:00:02 exactly; 100 ns later is outside
        c = {"start_epoch": E0 + 1, "client_wall_ms": 1000.0}
        edge = aggregate.parse_xe(xe_line("2026-01-01T00:00:02.0000000Z", "master", 1, 1, "x"))[0]
        past = aggregate.parse_xe(xe_line("2026-01-01T00:00:02.0000001Z", "master", 1, 1, "x"))[0]
        before = aggregate.parse_xe(xe_line("2026-01-01T00:00:00.9999999Z", "master", 1, 1, "x"))[0]
        self.assertTrue(aggregate.in_window(edge, c, 0))
        self.assertFalse(aggregate.in_window(past, c, 0))
        self.assertFalse(aggregate.in_window(before, c, 0))
        self.assertTrue(aggregate.in_window(past, c, 2e-7))  # float 1e-7 is just under 100 ns

    def test_database_name_with_edge_spaces_is_malformed_not_renamed(self):
        docs, xe, tdb = self.full()
        for bad_db in (" master", "master ", "\tmaster"):
            lines = list(xe)
            lines[0] = xe_line("2026-01-01T00:00:01", bad_db, 1000, 10, self.s1["sql"])
            md = self.assert_incomplete(docs, lines, tdb, "1 malformed Extended Events lines")
            self.assertIn("1 of 3 calls have no Extended Events row", md)

    def test_database_names_are_exact_not_case_folded(self):
        # case-sensitive server: Sales and sales are two databases with their own readings
        docs, xe, _ = self.full()
        docs[1]["calls"][0]["db"] = "Sales"
        docs[2]["calls"][0]["db"] = "sales"
        xe = [xe_line("2026-01-01T00:00:01", "master", 1000, 10, self.s1["sql"]),
              xe_line("2026-01-01T00:00:02", "Sales", 2000, 10, self.s1["sql"], run=2),
              xe_line("2026-01-01T00:00:03", "sales", 3000, 10, self.s1["sql"], run=3)]
        tdb = [{"check": self.s1["id"], "db": "master", "tempdb_kb": 0},
               {"check": self.s1["id"], "db": "Sales", "tempdb_kb": 8},
               {"check": self.s1["id"], "db": "sales", "tempdb_kb": 64}]
        rows, un = aggregate.join(docs, aggregate.parse_xe("\n".join(xe)), tdb)
        self.assertEqual(un, [])
        self.assertEqual([(r["db"], r["cpu_ms"], r["tempdb_kb"]) for r in rows],
                         [("master", 1.0, 0), ("Sales", 2.0, 8), ("sales", 3.0, 64)])
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe, tdb, ["--expect-runs", "3"])
        self.assertEqual(rc, 0, md)
        # only one of the two readings given: the other database has none (no case-folded borrow)
        md = self.assert_incomplete(docs, xe, tdb[:2], "1 check/db pairs have no tempdb reading")
        # XE row for a case-different name does not match the call
        xe[2] = xe_line("2026-01-01T00:00:03", "SALES", 3000, 10, self.s1["sql"], run=3)
        self.assert_incomplete(docs, xe, tdb, "1 of 3 calls have no Extended Events row")

    def test_call_run_ids_must_match_their_file(self):
        docs, xe, tdb = self.full()
        for d in docs:
            for c in d["calls"]:
                c["run"] = 1  # three files, but every call claims run 1
        md = self.assert_incomplete(docs, xe, tdb, "run 2: 1 calls carry another run id")
        self.assertIn("run 3: 1 calls carry another run id", md)

    def test_duplicate_run_files_are_incomplete(self):
        docs, xe, tdb = self.full(2)
        docs.append(self.doc(2))
        docs[2]["calls"][0]["start_epoch"] = E0 + 3
        xe.append(xe_line("2026-01-01T00:00:03", "master", 1000, 10, self.s1["sql"]))
        with tempfile.TemporaryDirectory() as d:
            # write the duplicate under a different file name
            paths = []
            for i, doc in enumerate(docs):
                p = os.path.join(d, f"c{i}.json")
                with open(p, "w") as f:
                    json.dump(doc, f)
                paths.append(p)
            xp, tp = os.path.join(d, "xe.txt"), os.path.join(d, "t.json")
            with open(xp, "w") as f:
                f.write("\n".join(xe + [xef(xe)]) + "\n")
            with open(tp, "w") as f:
                json.dump(tdb, f)
            rc = aggregate.main(["--strict", "--calls", *paths, "--xe", xp, "--tempdb", tp,
                                 "--csv", os.path.join(d, "o.csv"), "--summary", os.path.join(d, "s.md")])
            with open(os.path.join(d, "s.md")) as f:
                md = f.read()
        self.assertEqual(rc, 4)
        self.assertIn("duplicate run ids in calls files: [1, 2, 2]", md)

    def test_call_seq_gaps_or_repeats_are_incomplete(self):
        docs, xe, tdb = self.full()
        docs[0]["calls"][0]["seq"] = 2
        self.assert_incomplete(docs, xe, tdb, "run 1: call seq is not 1..1")

    def test_garbage_timestamps_are_malformed(self):
        docs, _, tdb = self.full()
        xe = [raw_line(ts, ("2000", "1000", "10", "0", "0", "1"), sql_hash(self.s1["sql"]))
              for ts in ("garbage", "2026-01-01 00:00:02", "2026-01-01T00:00:03.12345678Z")]
        md = self.assert_incomplete(docs, xe, tdb, "3 malformed Extended Events lines")
        self.assertIn("3 of 3 calls have no Extended Events row", md)

    def test_timestamps_sort_as_instants_not_strings(self):
        rows = aggregate.parse_xe("\n".join([
            raw_line("2026-01-01T00:00:01.5Z", ("1", "1", "0", "0", "0", "1"), sql_hash("b")),
            raw_line("2026-01-01T00:00:01.25Z", ("1", "1", "0", "0", "0", "1"), sql_hash("a")),
            raw_line("2026-01-01T00:00:01Z", ("1", "1", "0", "0", "0", "1"), sql_hash("z")),
        ]))
        self.assertEqual([r["text_sha256_utf16"] for r in rows], [sql_hash("z"), sql_hash("a"), sql_hash("b")])

    def test_setup_shaped_rows_with_null_row_count_are_not_setup(self):
        h = sql_hash("SET X ON")
        extra = [raw_line(f"2026-01-01T00:00:0{n - 1}.5", ("100", "0", "0", "0", "0", "NULL"), h) for n in (1, 2, 3)]
        docs, xe, tdb = self.full()
        md = self.assert_incomplete(docs, xe + extra, tdb, "3 Extended Events rows have a NULL metric")
        self.assertIn("3 Extended Events rows match no call", md)
        self.assertNotIn("setup batches", md)

    def test_invalid_client_wall_time_is_incomplete(self):
        for bad in (None, "40", True, -1.0, float("nan"), float("inf")):
            docs, xe, tdb = self.full()
            docs[1]["calls"][0]["client_wall_ms"] = bad
            self.assert_incomplete(docs, xe, tdb, "1 calls have no valid client wall time")
        docs, xe, tdb = self.full()
        del docs[0]["calls"][0]["client_wall_ms"]
        self.assert_incomplete(docs, xe, tdb, "1 calls have no valid client wall time")

    def test_invalid_start_epoch_is_incomplete(self):
        for bad in (None, "101", True, -1, float("nan"), float("inf"), float("-inf")):
            docs, xe, tdb = self.full()
            docs[1]["calls"][0]["start_epoch"] = bad
            self.assert_incomplete(docs, xe, tdb, "1 calls have no valid start_epoch")
        docs, xe, tdb = self.full()
        del docs[0]["calls"][0]["start_epoch"]
        self.assert_incomplete(docs, xe, tdb, "1 calls have no valid start_epoch")

    def test_reading_bounds(self):
        self.assertTrue(aggregate._reading(aggregate.MAX_READING))
        self.assertTrue(aggregate._reading(float(aggregate.MAX_READING)))
        for bad in (aggregate.MAX_READING + 1, 10 ** 309, 10 ** 400, 1e300):
            self.assertFalse(aggregate._reading(bad))  # never OverflowError

    def test_huge_values_are_incomplete_not_a_crash(self):
        # 10**309 overflows float(): rejected as invalid; summary must still be written
        cases = (("start_epoch", "1 calls have no valid start_epoch"),
                 ("client_wall_ms", "1 calls have no valid client wall time"))
        for field, want in cases:
            for huge in (10 ** 309, 10 ** 400):
                docs, xe, tdb = self.full()
                docs[1]["calls"][0][field] = huge
                self.assert_incomplete(docs, xe, tdb, want)
        docs, xe, tdb = self.full()  # two huge wall times on one check (median path)
        for n in (0, 1):
            docs[n]["calls"][0]["client_wall_ms"] = 10 ** 309
        self.assert_incomplete(docs, xe, tdb, "2 calls have no valid client wall time")
        docs, xe, _ = self.full()
        tdb = [{"check": self.s1["id"], "db": "master", "tempdb_kb": 10 ** 309}]
        self.assert_incomplete(docs, xe, tdb, "1 tempdb entries have no valid reading")

    def test_invalid_start_epoch_cannot_reorder_join(self):
        # run 3 claims to start before run 1 (negative / -Infinity): it must not take run 1's XE row
        for bad in (-1, float("-inf")):
            docs, xe, tdb = self.full()
            xe = [xe_line(f"2026-01-01T00:00:0{n}", "master", 1000 * n, 10, self.s1["sql"], run=n) for n in (1, 2, 3)]
            docs[2]["calls"][0]["start_epoch"] = bad
            rows, _ = aggregate.join(docs, aggregate.parse_xe("\n".join(xe)))
            self.assertEqual([(r["run"], r["cpu_ms"]) for r in rows], [(1, 1.0), (2, 2.0), (3, "")])

    def test_xe_result_other_than_ok_is_incomplete(self):
        for bad in ("Error", "Abort", "NULL", ""):
            docs, xe, tdb = self.full()
            xe[1] = SEP.join(["XE", "2026-01-01T00:00:02", "55", "master", "2000", "1000", "10", "0", "0", "1", bad,
                              sql_hash(self.s1["sql"]), host_hex(tok(2))])
            self.assert_incomplete(docs, xe, tdb, "1 Extended Events rows have a result other than OK")

    def test_setup_shaped_rows_with_bad_result_are_not_setup(self):
        h = sql_hash("SET X ON")
        for bad in ("Error", "NULL"):
            extra = [SEP.join(["XE", f"2026-01-01T00:00:0{n - 1}.5", "55", "master", "100", "0", "0", "0", "0", "0",
                               bad, h, host_hex(tok(n))]) for n in (1, 2, 3)]
            docs, xe, tdb = self.full()
            md = self.assert_incomplete(docs, xe + extra, tdb, "3 Extended Events rows have a result other than OK")
            self.assertIn("3 Extended Events rows match no call", md)
            self.assertNotIn("setup batches", md)

    def test_seven_digit_fractions_keep_their_order(self):
        rows = aggregate.parse_xe("\n".join([
            raw_line("2026-01-01T00:00:01.0080002Z", ("1", "1", "0", "0", "0", "1"), sql_hash("late")),
            raw_line("2026-01-01T00:00:01.0080001Z", ("1", "1", "0", "0", "0", "1"), sql_hash("early")),
            raw_line("2026-01-01T00:00:01.008Z", ("1", "1", "0", "0", "0", "1"), sql_hash("first")),
        ]))
        self.assertEqual([r["text_sha256_utf16"] for r in rows],
                         [sql_hash("first"), sql_hash("early"), sql_hash("late")])

    def test_unmatched_xe_row_is_incomplete(self):
        docs, xe, tdb = self.full(1)
        xe.append(xe_line("2026-01-01T00:00:09", "master", 5, 5, "SELECT 1"))
        self.assert_incomplete(docs, xe, tdb, "1 Extended Events rows match no call", ("--expect-runs", "1"))

    def test_per_connection_setup_batches_excluded_and_listed(self):
        docs, xe, tdb = self.full()
        for n in range(1, 4):  # two setup batches before every check row (check at :0n), same run token
            xe.append(xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET ANSI_NULLS ON", run=n))
            xe.append(xe_line(f"2026-01-01T00:00:0{n - 1}.6", "master", 1, 0, "SET TEXTSIZE 4096", run=n))
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, xe, tdb, ["--expect-runs", "3"])
        self.assertEqual(rc, 0)
        self.assertNotIn("INCOMPLETE", md)
        self.assertIn("## Likely per-connection setup batches", md)
        self.assertIn(sql_hash("SET TEXTSIZE 4096")[:16], md)
        self.assertIn("unmatched XE rows: 0", md)

    def test_setup_rows_pair_only_with_checks_of_their_own_run_token(self):
        # Three runs reuse session 55. Each setup row sits right before a check of ANOTHER
        # known run (tokens swapped): grouped by session id alone it would pass strict.
        docs, xe, tdb = self.full()
        for n in range(1, 4):
            xe.append(xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET ANSI_NULLS ON",
                              run=n % 3 + 1))
        md = self.assert_incomplete(docs, xe, tdb, "3 Extended Events rows match no call")
        self.assertNotIn("setup batches", md)

    def test_setup_rows_of_two_runs_on_a_reused_session_id(self):
        # Two runs, one reused SPID. Same-token setup rows pass; swapped tokens fail (exit 4).
        docs, xe, tdb = self.full(2)
        ok = xe + [xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET X ON", run=n) for n in (1, 2)]
        with tempfile.TemporaryDirectory() as d:
            rc, md = self.run_main(d, docs, ok, tdb, ["--expect-runs", "2"])
        self.assertEqual(rc, 0, md)
        swapped = xe + [xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET X ON", run=3 - n)
                        for n in (1, 2)]
        self.assert_incomplete(docs, swapped, tdb, "2 Extended Events rows match no call", ("--expect-runs", "2"))

    def assert_not_setup(self, xe_extra, n_unmatched):
        docs, xe, tdb = self.full()
        xe += xe_extra
        md = self.assert_incomplete(docs, xe, tdb, f"{n_unmatched} Extended Events rows match no call")
        self.assertNotIn("setup batches", md)

    # Each fixture row carries its own run's token (run=n), so only the property under
    # test (count, hash, cost, NULL, timing) can make it fail the setup split.
    def test_setup_split_needs_exactly_one_per_call(self):
        self.assert_not_setup([xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET ANSI_NULLS ON", run=n)
                               for n in (1, 2)], 2)

    def test_duplicate_check_rows_never_count_as_setup(self):
        self.assert_not_setup([xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 1000, 10, self.s1["sql"], run=n)
                               for n in (1, 2, 3)], 3)

    def test_duplicate_check_rows_zero_io_never_count_as_setup(self):
        self.assert_not_setup([xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, self.s1["sql"], run=n)
                               for n in (1, 2, 3)], 3)

    def test_zero_io_but_high_cpu_or_long_wait_is_not_setup(self):
        h = sql_hash("SET X ON")
        self.assert_not_setup([raw_line(f"2026-01-01T00:00:0{n - 1}.5", ("5000000", "5000000", "0", "0", "0", "0"), h,
                                        run=n) for n in (1, 2, 3)], 3)
        self.assert_not_setup([raw_line(f"2026-01-01T00:00:0{n - 1}.5", ("10000000", "0", "0", "0", "0", "0"), h,
                                        run=n) for n in (1, 2, 3)], 3)

    def test_null_metrics_are_not_zero_for_setup(self):
        h = sql_hash("SET X ON")
        self.assert_not_setup([raw_line(f"2026-01-01T00:00:0{n - 1}.5", ("100", "0", "NULL", "NULL", "NULL", "0"), h,
                                        run=n) for n in (1, 2, 3)], 3)

    def test_costly_unknown_batch_never_counts_as_setup(self):
        self.assert_not_setup([xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 1000000, 100000, "SELECT big",
                                       run=n) for n in (1, 2, 3)], 3)

    def test_unknown_batch_bunched_on_one_segment_is_not_setup(self):
        self.assert_not_setup([xe_line(f"2026-01-01T00:00:00.{k}", "master", 0, 0, "SET X ON")
                               for k in (1, 2, 3)], 3)

    def test_unknown_batch_after_last_check_is_not_setup(self):
        self.assert_not_setup([xe_line(f"2026-01-01T00:00:0{n - 1}.5", "master", 0, 0, "SET X ON", run=n)
                               for n in (1, 2)] + [xe_line("2026-01-01T00:00:09", "master", 0, 0, "SET X ON", run=3)],
                              3)


class FakeInner:
    """Answers the probes as a least-privilege login with one user database."""

    def query(self, sql, db="master"):
        runner.guard(sql)
        if sql == PRIV_PROBE["sql"]:
            n = len(PRIV_PROBE["cols"])
            return 0, SEP.join(["0"] * (n - 2) + ["1", "1"]) + "\n(1 row affected)\n", ""
        if sql.startswith(mc.DBLIST_PREFIX):
            return 0, "DemoShop\n(1 row affected)\n", ""
        if "IS_ROLEMEMBER('db_owner')" in sql:
            return 0, SEP.join(["0"] * 16) + "\n(1 row affected)\n", ""
        return 0, "(0 rows affected)\n", ""


class EndToEndTests(unittest.TestCase):
    """measure_collector calls JSON -> server-side hash of the SAME text -> strict aggregate passes."""

    def test_real_collector_calls_join_completely(self):
        ticks = iter(range(1000))
        conn = mc.TimedConn(FakeInner(), run=1, wall=lambda: E0 + next(ticks))
        runner.collect(conn)
        doc = {"run": 1, "complete": True, "incomplete_reasons": [], "check_errors": [], "skipped_dbs": [],
               "calls": conn.calls, "host_token": conn.host_token}
        xe, tdb = [], []
        for i, c in enumerate(conn.calls):
            # sqlcmd sends CRLF line ends plus a trailing newline before GO; the export normalises both.
            sent = c["sql"].replace("\n", "\r\n") + "\r\n"
            # Roll seconds into minutes: with 60+ calls a bare {i:02d} second makes '00:00:60' (malformed).
            xe.append(xe_line(f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}.000", c["db"], 100 + i, i, sent,
                              token=conn.host_token))
            tdb.append({"check": c["check"], "db": c["db"], "tempdb_kb": 0})
        with tempfile.TemporaryDirectory() as d:
            cp, xp, tp = (os.path.join(d, n) for n in ("calls-1.json", "xe.txt", "t.json"))
            with open(cp, "w") as f:
                json.dump(doc, f)
            with open(xp, "w") as f:
                f.write("\n".join(xe + [xef(xe)]) + "\n")
            with open(tp, "w") as f:
                json.dump(tdb, f)
            rc = aggregate.main(["--strict", "--expect-runs", "1", "--calls", cp, "--xe", xp, "--tempdb", tp,
                                 "--csv", os.path.join(d, "o.csv"), "--summary", os.path.join(d, "s.md")])
            with open(os.path.join(d, "s.md")) as f:
                md = f.read()
        self.assertEqual(rc, 0, md)
        self.assertIn(f"matched to Extended Events: {len(conn.calls)}", md)


class XeSqlTests(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(LOAD, name), encoding="utf-8") as f:
            return f.read()

    def test_export_sets_quoted_identifier_before_xml_methods(self):
        s = self.read("xe-export.sql")
        self.assertRegex(s, r"(?m)^SET QUOTED_IDENTIFIER ON;")
        self.assertLess(s.index("SET QUOTED_IDENTIFIER ON"), s.index(".value("))

    def test_export_columns_match_parser(self):
        s = self.read("xe-export.sql")
        body = s[s.index("SELECT\n"):s.index("FROM x")]
        # columns = 'XE' tag + 10 e.value() fields + hash; the hash itself reads batch_text with one more
        # e.value(), so the count of e.value( is len(XE_COLS) - 1.
        self.assertEqual(body.count("e.value("), len(aggregate.XE_COLS) - 1)
        self.assertEqual(len(aggregate.XE_COLS), 13)

    def test_export_hash_normalisation_matches_collector(self):
        s = self.read("xe-export.sql")
        self.assertIn("HASHBYTES('SHA2_256'", s)
        self.assertIn("NCHAR(13), N''", s)
        self.assertIn("NCHAR(10), N' '", s)
        self.assertIn("NCHAR(9), N' '", s)
        self.assertIn("LTRIM(RTRIM(", s)
        self.assertIn("'nvarchar(max)'", s)  # UTF-16 input, as mc.text_hash
        for t in ("a\r\nb\tc  ", "  x\ny "):
            self.assertEqual(mc.text_hash(t), sql_hash(t))

    def test_capture_is_scoped_to_reader_login_and_lossless(self):
        s = self.read("xe-start.sql")
        self.assertIn("sqlserver.sql_batch_completed", s)
        self.assertIn("WHERE sqlserver.server_principal_name = N'hc_reader'", s)
        self.assertIn("EVENT_RETENTION_MODE = NO_EVENT_LOSS", s)
        self.assertIn("ACTION (sqlserver.session_id, sqlserver.database_name", s)

    def test_capture_storage_is_bounded(self):
        s = re.sub(r"--[^\n]*", "", self.read("xe-start.sql"))
        self.assertRegex(s, r"max_file_size\s*=\s*50\b")
        m = re.search(r"max_rollover_files\s*=\s*(\d+)", s)
        if m is None:
            self.fail("no max_rollover_files: XE storage would be unbounded")
        self.assertTrue(1 <= int(m.group(1)) <= 5)

    def test_export_prints_file_count_trailer(self):
        s = self.read("xe-export.sql")
        self.assertIn("SELECT 'XEF', COUNT(DISTINCT file_name), COUNT(*)", s)
        rows, bad, tr = [], [], []
        rows = aggregate.parse_xe(SEP.join(["XEF", "1", "0"]), bad, tr)
        self.assertEqual((rows, bad, tr), ([], [], [(1, 0)]))

    def test_capture_and_export_carry_the_run_token(self):
        start = self.read("xe-start.sql")
        self.assertIn("sqlserver.client_hostname", start)
        exp = self.read("xe-export.sql")
        body = exp[exp.index("SELECT\n"):exp.index("FROM x")]
        self.assertTrue(body.rstrip().endswith(
            "CONVERT(varchar(512), CAST(\n"
            "    e.value('(event/action[@name=\"client_hostname\"]/value)[1]', 'nvarchar(128)') AS varbinary(256)), 2)"))
        self.assertEqual(aggregate.XE_COLS[-1], "host_token")
        self.assertEqual(aggregate.TOKEN_RE.pattern, r"^hcload-[0-9a-f]{16}$")
        self.assertTrue(aggregate._token(mc.new_run_token()))

    def test_stop_comment_names_the_driver_that_really_does_it(self):
        # The comments claim run-load.sh stops the capture from its EXIT trap; keep that true.
        for name in ("xe-start.sql", "xe-stop.sql"):
            s = self.read(name)
            self.assertNotIn("No driver ships in lab/load yet", s)
            self.assertIn("lab/load/run-load.sh", s)
        with open(os.path.join(ROOT, "lab", "load", "run-load.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.assertIn("trap cleanup EXIT", sh)
        self.assertIn("xe-stop.sql", sh[sh.index("xe_stop() {"):sh.index("trap cleanup EXIT")])

    def test_stop_is_idempotent(self):
        s = self.read("xe-stop.sql")
        self.assertIn("IF EXISTS (SELECT 1 FROM sys.dm_xe_sessions WHERE name = N'hc_load')", s)

    def test_lab_sql_has_no_writes_outside_the_event_session(self):
        for name in ("xe-start.sql", "xe-stop.sql", "xe-export.sql"):
            s = re.sub(r"--[^\n]*", "", self.read(name)).upper()
            for word in ("INSERT ", "UPDATE ", "DELETE ", "TRUNCATE ", "EXEC ", "XP_", "SP_CONFIGURE", "SHUTDOWN"):
                self.assertNotIn(word, s, f"{name}: {word}")
            self.assertNotIn("DROP DATABASE", s)
            self.assertNotIn("DROP TABLE", s)


if __name__ == "__main__":
    unittest.main()
