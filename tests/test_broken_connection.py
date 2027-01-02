"""Offline tests: the connection breaks, or the server stops answering, during a run.

A stand-in answers the queries, so these tests show what the collector does with an error or with
no answer. They do not show what a real server or network does.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlhc import runner  # noqa: E402
from sqlhc.checks import DB_CHECKS, DB_PRIV_PROBE, PRIV_PROBE, SERVER_CHECKS  # noqa: E402
from sqlhc.html_report import render_html  # noqa: E402

LOST = "Sqlcmd: Error: Microsoft ODBC Driver 18 for SQL Server : Login timeout expired."
NO_ANSWER = "no answer in 120 s, so sqlcmd was stopped"
NOT_SENT = "not run: earlier queries got no answer, so no more were sent"
INCOMPLETE = "The assessment is INCOMPLETE: %d check(s) could not run, so this summary may miss risks."
LAST_SERVER_CHECK = 1 + len(SERVER_CHECKS)  # query 1 is the rights probe
FIRST_DB_CHECK = LAST_SERVER_CHECK + 1 + 3 + 1 + 1  # database list, 3 system databases, Shop


def text(*rows):
    return "".join(runner.SEP.join(r) + "\n" for r in rows) + "\n(%d rows affected)\n" % len(rows)


class Conn:
    """Answers every query; from number `first` on (up to `last`) it fails in one way."""

    def __init__(self, how=None, first=0, last=10 ** 6, dbs=("Shop",), rights=None):
        self.how, self.first, self.last, self.dbs, self.rights = how, first, last, dbs, rights or {}
        self.asked = []

    def query(self, sql, db="master"):
        self.asked.append((sql, db))
        if self.how and self.first <= len(self.asked) <= self.last:
            if self.how == "hang":
                raise subprocess.TimeoutExpired("sqlcmd", 120)
            return 1, "", self.how + "\nsecond line\n"
        if sql == PRIV_PROBE["sql"]:
            return 0, text(["0"] * len(PRIV_PROBE["cols"])), ""
        if sql == DB_PRIV_PROBE["sql"]:
            return 0, text([self.rights.get(db, "0")] + ["0"] * (len(DB_PRIV_PROBE["cols"]) - 1)), ""
        if "HAS_DBACCESS(name) = 1" in sql:
            return 0, text(*[[d] for d in self.dbs]), ""
        if sql == next(c for c in SERVER_CHECKS if c["id"] == "S02")["sql"]:
            return 0, text(["Shop", "FULL", "NEVER"]), ""
        return 0, text(), ""


def collect(conn, **options):
    """As main() does it."""
    return runner.collect(runner.HangLimit(conn), **options)


def refusal(conn):
    try:
        collect(conn)
    except SystemExit as e:
        return str(e)
    raise AssertionError("the collector did not refuse")


class RightsNotReadTests(unittest.TestCase):
    """Case 1: the cut comes before the rights in the databases are read."""

    def test_a_cut_names_the_sqlcmd_error_and_does_not_blame_the_login(self):
        said = refusal(Conn(LOST, LAST_SERVER_CHECK))
        self.assertIn("refusing to run: could not read the rights of the login in master, msdb, model (%s)" % LOST, said)
        self.assertIn("Test the connection", said)
        for wrong in ("can change", "probe failed", "least-privilege", "--allow-powerful-login", "second line"):
            self.assertNotIn(wrong, said)

    def test_a_cut_at_each_place_before_the_database_checks_gives_no_report(self):
        for first in range(1, FIRST_DB_CHECK):
            with self.subTest(first=first):
                self.assertIn(LOST, refusal(Conn(LOST, first)))

    def test_one_failed_probe_is_enough_to_refuse(self):
        for place in range(LAST_SERVER_CHECK + 2, FIRST_DB_CHECK):
            db = ("master", "msdb", "model", "Shop")[place - LAST_SERVER_CHECK - 2]
            for how, reason in ((LOST, LOST), ("hang", NO_ANSWER)):
                with self.subTest(db=db, how=how):
                    self.assertIn("could not read the rights of the login in %s (%s)" % (db, reason),
                                  refusal(Conn(how, place, place)))

    def test_an_answer_that_cannot_be_read_is_refused(self):
        for value in ("", "NULL", "2"):
            with self.subTest(value=value):
                said = refusal(Conn(rights={"Shop": value}))
                self.assertIn("could not read the rights of the login in Shop (", said)
                self.assertNotIn("can change", said)

    def test_too_many_rights_are_still_named_and_keep_their_advice(self):
        said = refusal(Conn(rights={"Shop": "1"}))
        self.assertEqual(said, "refusing to run: login can change Shop (%s). Use a least-privilege login "
                               "(sql/grant-reader.sql) or pass --allow-powerful-login." % DB_PRIV_PROBE["cols"][0])

    def test_both_reasons_are_named(self):
        said = refusal(Conn(LOST, FIRST_DB_CHECK - 1, rights={"master": "1"}))
        self.assertIn("login can change master (%s)" % DB_PRIV_PROBE["cols"][0], said)
        self.assertIn("could not read the rights of the login in Shop (%s)" % LOST, said)


class IncompleteReportTests(unittest.TestCase):
    """Case 2: the cut comes during the database checks."""

    def pages(self, data):
        return runner.render_markdown(data)[0], render_html(data)[0]

    def test_incomplete_stands_above_the_top_findings(self):
        data = collect(Conn(LOST, FIRST_DB_CHECK + 4))
        for page in self.pages(data):
            self.assertEqual(page.count(INCOMPLETE % (len(DB_CHECKS) - 4)), 1)
            self.assertLess(page.index("INCOMPLETE"), page.index("category-prioritized findings"))

    def test_incomplete_stands_above_a_summary_without_findings(self):
        data = collect(Conn(LOST, FIRST_DB_CHECK))
        data["results"]["server"]["S02"] = {"rows": []}
        for page in self.pages(data):
            self.assertLess(page.index(INCOMPLETE % len(DB_CHECKS)), page.index("No findings from the checks"))

    def test_a_full_run_does_not_say_incomplete(self):
        for page in self.pages(collect(Conn())):
            self.assertIn("category-prioritized findings", page)
            self.assertNotIn("INCOMPLETE", page)


class HangTests(unittest.TestCase):
    """Case 3: a query gets no answer."""

    def test_one_hang_is_an_error_of_that_check_only(self):
        for place, where, cid in ((5, "server", SERVER_CHECKS[3]["id"]), (FIRST_DB_CHECK + 4, "db", DB_CHECKS[4]["id"])):
            with self.subTest(cid=cid):
                conn = Conn("hang", place, place)
                data = collect(conn)
                self.assertEqual(runner.errors_of(data), [(cid if where == "server" else "Shop/" + cid, NO_ANSWER)])
                self.assertEqual(len(conn.asked), FIRST_DB_CHECK - 1 + len(DB_CHECKS))

    def test_a_dead_server_costs_two_waits_and_keeps_the_earlier_results(self):
        conn = Conn("hang", FIRST_DB_CHECK + 4, dbs=("Shop", "Shop2"))
        # One more database has one more rights probe, so Shop's fourth check is the first to hang.
        data = collect(conn)
        self.assertEqual(len(conn.asked), FIRST_DB_CHECK + 5)
        errors = runner.errors_of(data)
        self.assertEqual([e for _, e in errors], [NO_ANSWER] * 2 + [NOT_SENT] * (2 * len(DB_CHECKS) - 5))
        self.assertEqual(data["results"]["server"]["S02"]["rows"], [["Shop", "FULL", "NEVER"]])
        self.assertIn(INCOMPLETE % len(errors), runner.render_markdown(data)[0])

    def test_a_dead_server_during_the_server_checks_gives_no_report(self):
        conn = Conn("hang", 10)
        self.assertIn("could not read the rights of the login in master, msdb, model (%s)" % NOT_SENT, refusal(conn))
        self.assertEqual(len(conn.asked), 11)

    def test_a_hang_of_the_first_query_has_a_clear_text(self):
        self.assertEqual(refusal(Conn("hang", 1)), "could not connect or run the privilege probe: " + NO_ANSWER)

    def test_only_a_good_answer_starts_the_count_again(self):
        class Mixed(Conn):
            steps = ["hang", "ok", "hang", "error", "hang"]

            def query(self, sql, db="master"):
                n = len(self.asked) - FIRST_DB_CHECK + 1
                how = self.steps[n] if 0 <= n < len(self.steps) else "ok"
                self.how, self.first = {"hang": "hang", "error": LOST, "ok": None}[how], 0
                return super().query(sql, db)
        conn = Mixed()
        errors = [e for _, e in runner.errors_of(collect(conn))]
        self.assertEqual(errors, [NO_ANSWER, NO_ANSWER, LOST, NO_ANSWER] + [NOT_SENT] * (len(DB_CHECKS) - 5))

    def test_allow_powerful_login_does_not_hide_a_dead_server(self):
        conn = Conn("hang", FIRST_DB_CHECK)
        data = collect(conn, allow_powerful=True)
        self.assertEqual((len(runner.errors_of(data)), len(conn.asked)), (len(DB_CHECKS), FIRST_DB_CHECK + 1))

    def test_the_program_writes_the_report_and_no_traceback(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        out, printed = os.path.join(folder, "out"), io.StringIO()
        with mock.patch.object(runner, "Sqlcmd", lambda *a, **k: Conn("hang", FIRST_DB_CHECK + 4)), \
                contextlib.redirect_stdout(printed):
            self.assertEqual(runner.main(["--server", "x", "--user", "u", "--out", out]), 1)
        self.assertEqual(sorted(os.listdir(out)), ["report.html", "report.md", "results.json"])
        self.assertEqual(json.loads(printed.getvalue())["errors"], len(DB_CHECKS) - 4)

    @unittest.skipIf(os.name == "nt", "needs a shell script")
    def test_a_real_program_that_hangs_is_stopped(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        fake, starts = os.path.join(folder, "sqlcmd"), os.path.join(folder, "starts")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\necho x >> "%s"\nexec sleep 60\n' % starts)
        os.chmod(fake, 0o500)
        conn = runner.HangLimit(runner.Sqlcmd("x", windows_auth=True, sqlcmd=fake, timeout=1))
        begin = time.monotonic()
        got = [conn.query("SELECT 1") for _ in range(5)]
        self.assertLess(time.monotonic() - begin, 30)
        self.assertEqual(got, [(1, "", NO_ANSWER.replace("120", "1"))] * 2 + [(1, "", NOT_SENT)] * 3)
        with open(starts) as f:
            self.assertEqual(f.read(), "x\n" * 2)


if __name__ == "__main__":
    unittest.main()
