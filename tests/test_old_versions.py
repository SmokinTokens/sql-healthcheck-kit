"""S72, S74 and the linked server seed on SQL Server 2017 and 2019. Offline only.

The shipped SQL runs unchanged on SQLite against a fake sys.configurations. This proves the row rules
and how the collector stores the answer, not SQL Server execution.
"""
import copy
import os
import re
import sqlite3
import sys
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc import runner  # noqa: E402
from sqlhc.checks import DB_PRIV_PROBE, PRIV_PROBE, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import compare  # noqa: E402
from sqlhc.runner import SEP, collect, render_markdown, run_check  # noqa: E402

CHECK = {c["id"]: c for c in SERVER_CHECKS}
S72, S74 = CHECK["S72"], CHECK["S74"]
CLEANER, PREALLOC = "ADR Cleaner Thread Count", "ADR Preallocation Factor"
TEMP, BACK = "tempdb metadata memory-optimized", "backup compression algorithm"

# (name, value, value_in_use, is_dynamic, minimum, maximum)
CLEANER_ROW = (CLEANER, 1, 1, 1, 1, 32767)
PREALLOC_ROW = (PREALLOC, 4, 4, 1, 0, 32767)
PREALLOC_SET = (PREALLOC, 8, 8, 1, 0, 32767)
TEMP_ROW = (TEMP, 0, 0, 0, 0, 1)
TEMP_SET = (TEMP, 1, 1, 0, 0, 1)
BACK_ROW = (BACK, 0, 0, 1, 0, 3)

# check, the setting that 2019 has, the setting that 2019 does not have
BOTH = ((S72, PREALLOC_ROW, PREALLOC_SET, CLEANER_ROW), (S74, TEMP_ROW, TEMP_SET, BACK_ROW))


def server(major, rows):
    """An open connection; the caller closes it."""
    con = sqlite3.connect(":memory:")
    con.create_function("SERVERPROPERTY", 1,
                        lambda p: str(major) if p == "ProductMajorVersion" and major else None)
    con.execute("ATTACH DATABASE ':memory:' AS sys")
    con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                "is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)")
    con.execute("CREATE TABLE sys.databases (name TEXT, is_accelerated_database_recovery_on INTEGER)")
    con.executemany("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", rows)
    return con


def output(rows):
    return "".join(SEP.join(r) + "\n" for r in rows) + f"\n({len(rows)} rows affected)\n"


class Conn:
    """Runs the check's real SQL on the fake server and prints it like sqlcmd."""
    def __init__(self, major, rows, junk=""):
        self.major, self.rows, self.junk, self.asked = major, rows, junk, 0

    def query(self, sql, db):
        self.asked += 1
        with closing(server(self.major, self.rows)) as con:
            found = [[str(v) for v in r] for r in con.execute(sql).fetchall()]
        return 0, self.junk + output(found), ""


def server_rows(chk, major, rows):
    with closing(server(major, rows)) as con:
        return con.execute(chk["sql"]).fetchall()


def judge(chk, major, rows, **kw):
    return run_check(Conn(major, rows, **kw), chk, "master", major=major)


class Sql2019Tests(unittest.TestCase):
    def test_present_setting_is_judged_and_the_other_is_named(self):
        for chk, default, changed, _absent in BOTH:
            with self.subTest(chk["id"]):
                got = judge(chk, 15, [changed])
                self.assertEqual([r[0] for r in got["rows"]], [changed[0]])
                self.assertEqual(got["error"], chk["part"]["error"])
                self.assertIn("is not on this version", got["error"])

    def test_default_value_is_not_a_clean_result(self):
        for chk, default, _changed, _absent in BOTH:
            with self.subTest(chk["id"]):
                self.assertEqual(judge(chk, 15, [default]), {"rows": [], "error": chk["part"]["error"]})

    def test_the_error_names_both_settings(self):
        for chk, present, absent in ((S72, PREALLOC, CLEANER), (S74, TEMP, BACK)):
            text = chk["part"]["error"]
            self.assertIn(absent + " is not on this version", text)
            self.assertIn("only " + present + " was judged", text)

    def test_present_setting_missing_or_unreadable_is_not_judged(self):
        for chk, default, _changed, _absent in BOTH:
            name, *_rest, dyn, lo, hi = default
            for rows in ([], [(name, None, None, dyn, lo, hi)], [(name, 99999, 99999, dyn, lo, hi)],
                         [(name, 0, 0, None, lo, hi)], [default, default]):
                with self.subTest(check=chk["id"], rows=rows):
                    got = judge(chk, 15, rows)
                    self.assertTrue(got["error"].startswith(chk["unjudged"]["error"]))
                    if chk["id"] == "S74":
                        self.assertEqual(got["rows"], [])

    def test_other_setting_that_is_there_but_bad_is_not_judged(self):
        # "Not on this version" means no row at all. A broken or doubled row is unreadable.
        for chk, default, _changed, other in BOTH:
            name, _value, _in_use, dyn, lo, hi = other
            for rows in ([default, (name, None, None, dyn, lo, hi)], [default, other, other],
                         [default, (name, 99999, 99999, dyn, lo, hi)]):
                with self.subTest(check=chk["id"], rows=rows):
                    got = judge(chk, 15, rows)
                    self.assertTrue(got["error"].startswith(chk["unjudged"]["error"]))
                    if chk["id"] == "S74":
                        self.assertEqual(got["rows"], [])

    def test_a_build_with_both_settings_judges_both_with_no_error(self):
        for chk, _default, changed, other in BOTH:
            with self.subTest(chk["id"]):
                got = judge(chk, 15, [changed, other])
                self.assertNotIn("error", got)
                self.assertEqual([r[0] for r in got["rows"]], [changed[0]])

    def test_placeholder_row_is_never_kept_when_lines_are_dropped(self):
        for chk, _default, changed, _absent in BOTH:
            with self.subTest(chk["id"]):
                conn = Conn(15, [changed])
                real = conn.query

                def query(sql, db):
                    rc, out, err = real(sql, db)
                    body, count = out.rsplit("\n(", 1)
                    n = int(count.split()[0]) + 1
                    return rc, f"odd line\n{body}\n({n} rows affected)\n", err

                conn.query = query
                got = run_check(conn, chk, "master", major=15)
                self.assertEqual([r[0] for r in got["rows"]], [changed[0]])
                self.assertIn("could not be parsed", got["error"])
                self.assertIn("is not on this version", got["error"])


class Sql2022And2025Tests(unittest.TestCase):
    def test_a_missing_setting_is_still_not_judged(self):
        for major in (16, 17, 12, None):
            for chk, default, changed, other in BOTH:
                for rows in ([default], [changed], [other], []):
                    with self.subTest(major=major, check=chk["id"], rows=rows):
                        got = judge(chk, major, rows)
                        self.assertTrue(got["error"].startswith(chk["unjudged"]["error"]))
                        if chk["id"] == "S74":
                            self.assertEqual(got["rows"], [[str(v) for v in r] for r in
                                             server_rows(chk, major, rows) if r[1] != "unknown"])

    def test_both_settings_give_rows_only(self):
        for major in (16, 17):
            for chk, default, changed, other in BOTH:
                with self.subTest(major=major, check=chk["id"]):
                    self.assertEqual(judge(chk, major, [default, other]), {"rows": []})
                    got = judge(chk, major, [changed, other])
                    self.assertEqual(set(got), {"rows"})
                    self.assertEqual([r[0] for r in got["rows"]], [changed[0]])


class Sql2017Tests(unittest.TestCase):
    def test_plain_answer_and_the_sql_is_not_sent(self):
        for major in (13, 14):
            for chk in (S72, S74):
                with self.subTest(major=major, check=chk["id"]):
                    conn = Conn(major, [])
                    got = run_check(conn, chk, "master", major=major)
                    self.assertEqual(got, {"error": chk["absent_on"]["error"]})
                    self.assertTrue(got["error"].startswith("not on this version: "))
                    self.assertEqual(conn.asked, 0)

    def test_every_other_version_sends_the_sql(self):
        # Azure SQL reports major 12 and has settings of its own, so 12 is never skipped.
        for major in (None, 12, 15, 16, 17):
            for chk, default, _changed, other in BOTH:
                with self.subTest(major=major, check=chk["id"]):
                    conn = Conn(major, [default, other])
                    run_check(conn, chk, "master", major=major)
                    self.assertEqual(conn.asked, 1)

    def test_only_s72_and_s74_have_version_rules(self):
        self.assertEqual([c["id"] for c in SERVER_CHECKS if "absent_on" in c or "part" in c], ["S72", "S74"])


class MajorTests(unittest.TestCase):
    def test_major_comes_from_s01(self):
        def s01(version):
            return {"rows": [[version, "RTM", "Developer", "4", "8000", "1"]]}
        for text, want in (("14.0.3580.5", 14), ("15.0.4520.7", 15), ("16.0.4305", 16), ("12.0.2000.8", 12)):
            self.assertEqual(runner.major_of(s01(text)), want, text)
        for bad in (None, {}, {"rows": []}, {"error": "x"}, s01("NULL"), s01(""), s01("14"), s01("v14.0.1")):
            self.assertIsNone(runner.major_of(bad), bad)


class Server:
    """A whole fake server for collect(): no user database, every other check is empty."""
    def __init__(self, version, rows):
        self.version = version
        self.check = Conn(int(version.split(".")[0]), rows)
        self.asked = []

    def query(self, sql, db="master"):
        for probe in (PRIV_PROBE, DB_PRIV_PROBE):
            if sql == probe["sql"]:
                return 0, output([["0"] * len(probe["cols"])]), ""
        if sql == CHECK["S01"]["sql"]:
            return 0, output([[self.version, "RTM", "Developer Edition", "4", "8000", "500"]]), ""
        for chk in (S72, S74):
            if sql == chk["sql"]:
                self.asked.append(chk["id"])
                return self.check.query(sql, db)
        return 0, output([]), ""


class ReportTests(unittest.TestCase):
    def test_2017_report_says_not_on_this_version(self):
        conn = Server("14.0.3580.5", [])
        data = collect(conn)
        self.assertEqual(conn.asked, [])
        for chk in (S72, S74):
            self.assertEqual(data["results"]["server"][chk["id"]], {"error": chk["absent_on"]["error"]})
        md, _counts, errors = render_markdown(data)
        self.assertIn("## Check errors", md)
        self.assertEqual({c for c, _ in errors}, {"S72", "S74"})
        self.assertEqual(md.count("not on this version"), 2)

    def test_2019_report_lists_the_finding_and_the_missing_setting(self):
        data = collect(Server("15.0.4520.7", [PREALLOC_SET, TEMP_SET]))
        md, counts, errors = render_markdown(data)
        self.assertEqual(counts["low"], 2)
        self.assertEqual({c for c, _ in errors}, {"S72", "S74"})
        self.assertEqual(md.count("is not on this version"), 2)
        self.assertNotIn("| absent |", md)

    def test_2019_report_with_defaults_is_not_clean(self):
        data = collect(Server("15.0.4520.7", [PREALLOC_ROW, TEMP_ROW]))
        md = render_markdown(data)[0]
        self.assertIn("INCOMPLETE", md)
        self.assertNotIn("Nothing in this run needs action", md)

    def test_compare_never_calls_a_partly_judged_check_fixed(self):
        before = collect(Server("15.0.4520.7", [PREALLOC_SET, TEMP_SET]))
        after = collect(Server("15.0.4520.7", [PREALLOC_ROW, TEMP_ROW]))
        items = [x for x in compare(before, after)["items"] if x["check"] in ("S72", "S74")]
        self.assertEqual({x["status"] for x in items}, {"unknown"})


class StampTests(unittest.TestCase):
    def test_version_rules_change_the_kit_hash(self):
        base = runner.kit_stamp()["checks_sha256"]
        for chk in (S72, S74):
            for key in ("part", "absent_on"):
                saved = copy.deepcopy(chk[key])
                try:
                    chk[key]["error"] += " x"
                    self.assertNotEqual(runner.kit_stamp()["checks_sha256"], base, (chk["id"], key))
                finally:
                    chk[key] = saved
        self.assertEqual(runner.kit_stamp()["checks_sha256"], base)


class LinkedSeedTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "seed-linked.sql"), encoding="utf-8") as f:
            self.batches = [b for b in re.split(r"(?m)^GO$", f.read()) if "sp_addlinkedserver" in b]

    def test_every_linked_server_takes_the_version_provider(self):
        self.assertEqual(len(self.batches), 3)
        for batch in self.batches:
            self.assertEqual(batch.count("@provider = @provider"), 1)
            self.assertNotIn("@provider = N'", batch)
            self.assertLess(batch.index("DECLARE @provider"), batch.index("sp_addlinkedserver"))

    def test_sqlncli_on_2017_only(self):
        for batch in self.batches:
            found = re.search(r"DECLARE @provider sysname = (CASE .*? END);", batch, re.S)
            self.assertIsNotNone(found)
            sql = "SELECT " + found.group(1).replace("N'", "'")
            for major in (13, 14, 15, 16, 17, None):
                with closing(server(major, [])) as con:
                    got = con.execute(sql).fetchone()[0]
                self.assertEqual(got, "SQLNCLI" if major == 14 else "MSOLEDBSQL", major)


if __name__ == "__main__":
    unittest.main()
