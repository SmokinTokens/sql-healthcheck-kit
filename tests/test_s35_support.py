"""S35: SQL Server version past Microsoft mainstream or extended support.

Offline proof only. The shipped SQL text is run unchanged on SQLite with fake
SERVERPROPERTY/PARSENAME/GETDATE/YEAR/MONTH/DAY functions, which proves the date table,
the edition filter and the state logic, not SQL Server execution. A lab run is still
needed before the sample shows S35 rows.
"""
import os
import re
import sqlite3
import sys
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kit_docs import kit_docs
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS  # noqa: E402
from sqlhc.runner import guard  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S35 = next(c for c in SERVER_CHECKS if c["id"] == "S35")

# Microsoft Lifecycle "Support Dates" (Fixed policy), read 2026-12-04 from
# https://learn.microsoft.com/lifecycle/products/<product> (see the comment in checks.py).
# Each value is the published last supported day (Pacific Time), as the "Ending Support in
# <year>" lists and the raw page data state it; the rendered product table shows the end
# instant (06:59:59 UTC of the next day), so it reads one day later. S35 fires on today > end.
LIFECYCLE = {
    9: ("SQL Server 2005", "2011-04-12", "2016-04-12"),
    10: ("SQL Server 2008 or 2008 R2", "2014-07-08", "2019-07-09"),
    11: ("SQL Server 2012", "2017-07-11", "2022-07-12"),
    12: ("SQL Server 2014", "2019-07-09", "2024-07-09"),
    13: ("SQL Server 2016", "2021-07-13", "2026-07-14"),
    14: ("SQL Server 2017", "2022-10-11", "2027-10-12"),
    15: ("SQL Server 2019", "2025-02-28", "2030-01-08"),
    16: ("SQL Server 2022", "2028-01-11", "2033-01-11"),
    17: ("SQL Server 2025", "2031-01-06", "2036-01-06"),
}


def run(version, today, engine_edition=3):
    """Run the shipped S35 SQL on SQLite for one ProductVersion string and one server date."""
    props = {"ProductVersion": version, "EngineEdition": engine_edition}
    with closing(sqlite3.connect(":memory:")) as con:
        con.create_function("SERVERPROPERTY", 1, lambda p: props.get(p))

        def parsename(name, part):
            if name is None:
                return None
            bits = name.split(".")
            if len(bits) > 4:
                return None
            bits = [None] * (4 - len(bits)) + bits
            return bits[4 - part]

        def tsql_like(pattern, value):
            # T-SQL LIKE: % _ and [...] / [^...] classes (SQLite's own LIKE has no classes,
            # so without this override the digits-only guard would pass everything).
            if pattern is None or value is None:
                return None
            rx, i = "", 0
            while i < len(pattern):
                ch = pattern[i]
                if ch == "%":
                    rx += ".*"
                elif ch == "_":
                    rx += "."
                elif ch == "[":
                    j = pattern.index("]", i)
                    body = pattern[i + 1:j]
                    rx += "[^" + body[1:] + "]" if body.startswith("^") else "[" + body + "]"
                    i = j
                else:
                    rx += re.escape(ch)
                i += 1
            return 1 if re.fullmatch(rx, value, re.S) else 0

        def strict_int(text):
            # SQL Server CAST(varchar AS int) fails on non-digits; SQLite would take a prefix.
            if text is None:
                return None
            if not re.fullmatch(r"\s*[+-]?\d+\s*", text) or abs(int(text)) > 2**31 - 1:
                raise ValueError("conversion failed: " + text)
            return int(text)

        con.create_function("PARSENAME", 2, parsename)
        con.create_function("like", 2, tsql_like)
        con.create_function("LEN", 1, lambda s: None if s is None else len(s.rstrip(" ")))
        con.create_function("ISNULL_", 2, lambda a, b: b if a is None else a)
        con.create_function("STRICT_INT", 1, strict_int)
        con.create_function("GETDATE", 0, lambda: today)
        con.create_function("YEAR", 1, lambda d: int(d[0:4]))
        con.create_function("MONTH", 1, lambda d: int(d[5:7]))
        con.create_function("DAY", 1, lambda d: int(d[8:10]))
        # Only two mechanical rewrites of the shipped text: SQLite has no 2-argument ISNULL, and
        # its CAST to int is lenient, so the one CAST of the parsed major uses a strict fake.
        sql = S35["sql"].replace("ISNULL(", "ISNULL_(")
        sql = sql.replace("CAST(p.major_text AS int)", "STRICT_INT(p.major_text)")
        assert sql.count("STRICT_INT(") == 1
        return [list(r) for r in con.execute(sql).fetchall()]


NOT_JUDGED = "not judged"


class S35CheckTests(unittest.TestCase):
    def test_shape_and_registries(self):
        guard(S35["sql"])
        self.assertEqual(S35["severity"], "medium")
        self.assertEqual(S35["area"], "Security")
        self.assertIn(S35["area"], AREA_RANK)
        self.assertEqual(S35["cols"], ["version", "release", "support_state",
                                       "mainstream_end", "extended_end", "note"])
        self.assertNotIn("S35", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S35"], ["release"])
        self.assertNotIn("S35", CAPPED)
        self.assertTrue(IMPACT["S35"].endswith("."))

    def test_no_network_no_catalog_reads(self):
        sql = S35["sql"]
        self.assertNotRegex(sql, r"\bsys\.|\bmsdb\b|\bdm_|https?:")
        # Older-version safe: no functions that SQL Server 2005-2008 R2 lacks.
        self.assertNotRegex(sql, r"(?i)\b(CONCAT|IIF|TRY_CAST|TRY_CONVERT|FORMAT|DATEFROMPARTS)\s*\(")

    def test_date_table_matches_cited_lifecycle(self):
        rows = re.findall(r"SELECT (\d+)(?: AS major)?, '([^']+)'(?: AS release_name)?, (\d{8})(?: AS ms_end)?, "
                          r"(\d{8})(?: AS ext_end)?,\s*'([^']+)'(?: AS mainstream_end)?, '([^']+)'", S35["sql"])
        got = {}
        for major, name, ms, ext, ms_txt, ext_txt in rows:
            self.assertEqual(ms, ms_txt.replace("-", ""), name)
            self.assertEqual(ext, ext_txt.replace("-", ""), name)
            got[int(major)] = (name, ms_txt, ext_txt)
        self.assertEqual(got, LIFECYCLE)
        for url in ("microsoft-sql-server-2005", "microsoft-sql-server-2008",
                    "microsoft-sql-server-2008-r2", "microsoft-sql-server-2012", "sql-server-2014",
                    "sql-server-2016", "sql-server-2017", "sql-server-2019", "sql-server-2022",
                    "sql-server-2025"):
            with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
                self.assertIn("learn.microsoft.com/lifecycle/products/" + url + "\n", f.read())

    def test_supported_versions_give_no_rows(self):
        self.assertEqual(run("16.0.4305.4", "2026-12-01"), [])
        self.assertEqual(run("17.0.1000.7", "2026-12-01"), [])
        self.assertEqual(run("15.0.4430.1", "2025-02-28"), [])  # 2019 last mainstream day

    def test_published_last_day_and_next_day(self):
        # Pinned from Microsoft's own "Ending Support in <year>" lists, independent of the
        # table above: (version, last supported day, next day, state on the next day).
        cases = (
            ("15.0.4430.1", "2025-02-28", "2025-03-01", "past mainstream support"),  # 2019 mainstream
            ("15.0.4430.1", "2030-01-08", "2030-01-09", "past extended support"),    # 2019 extended
            ("16.0.4135.4", "2028-01-11", "2028-01-12", "past mainstream support"),  # 2022 mainstream
            ("16.0.4135.4", "2033-01-11", "2033-01-12", "past extended support"),    # 2022 extended
            ("14.0.3456.2", "2027-10-12", "2027-10-13", "past extended support"),    # 2017 extended
            ("12.0.6024.0", "2024-07-09", "2024-07-10", "past extended support"),    # 2014 extended
            ("11.0.7001.0", "2022-07-12", "2022-07-13", "past extended support"),    # 2012 extended
        )
        for v, last, nxt, state in cases:
            on_last = run(v, last)
            if state == "past mainstream support":
                self.assertEqual(on_last, [], (v, last))
            else:
                self.assertEqual(on_last[0][2], "past mainstream support", (v, last))
            self.assertEqual(run(v, nxt)[0][2], state, (v, nxt))

    def test_past_mainstream(self):
        rows = run("15.0.4430.1", "2026-12-01")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r[:5], ["15.0.4430.1", "SQL Server 2019", "past mainstream support",
                                 "2025-02-28", "2030-01-08"])
        self.assertIn("still ships security updates", r[5])

    def test_past_extended_with_esu_caveat(self):
        r = run("13.0.6300.2", "2026-12-01")[0]
        self.assertEqual(r[1:3], ["SQL Server 2016", "past extended support"])
        self.assertIn("Extended Security Updates", r[5])
        self.assertIn("cannot see", r[5])
        for v, name in (("9.00.5000.00", "SQL Server 2005"), ("10.0.6000.29", "SQL Server 2008 or 2008 R2"),
                        ("10.50.6000.34", "SQL Server 2008 or 2008 R2"), ("11.0.7001.0", "SQL Server 2012"),
                        ("12.0.6024.0", "SQL Server 2014")):
            r = run(v, "2026-12-01")
            self.assertEqual(r[0][1:3], [name, "past extended support"], v)

    def test_end_date_is_the_last_supported_day_for_every_release(self):
        import datetime
        for major, (name, ms, ext) in LIFECYCLE.items():
            v = f"{major}.0.1000.1"
            for end, state_after, state_on in ((ms, "past mainstream support", None),
                                               (ext, "past extended support", "past mainstream support")):
                d = datetime.date.fromisoformat(end)
                day_before = (d - datetime.timedelta(days=1)).isoformat()
                day_after = (d + datetime.timedelta(days=1)).isoformat()
                on = run(v, end)
                if state_on is None:
                    self.assertEqual(on, [], (name, end))
                    self.assertEqual(run(v, day_before), [], (name, day_before))
                else:
                    self.assertEqual(on[0][2], state_on, (name, end))
                    self.assertEqual(run(v, day_before)[0][2], state_on, (name, day_before))
                self.assertEqual(run(v, day_after)[0][2], state_after, (name, day_after))

    def test_azure_and_unknown_editions_give_no_rows(self):
        for ed in (5, 6, 8, 9, 11, 12, None):
            self.assertEqual(run("12.0.2000.8", "2026-12-01", engine_edition=ed), [], ed)
            self.assertEqual(run("99.0.1.1", "2026-12-01", engine_edition=ed), [], ed)
        for ed in (2, 3, 4):  # Standard, Enterprise/Developer, Express
            self.assertEqual(len(run("12.0.6024.0", "2026-12-01", engine_edition=ed)), 1, ed)

    def test_unknown_or_malformed_major_gives_one_not_judged_row(self):
        # Never silent: a release the table does not hold is shown as not judged.
        for v in ("18.0.100.1", "8.00.2039.0", "13oops.0.0.0", "1300000000000.0.0.0", "abc",
                  "13.0.6300", "", None, "-13.0.1.1", " 13.0.1.1", "١٣.0.1.1"):
            rows = run(v, "2026-12-01")
            self.assertEqual(len(rows), 1, v)
            r = rows[0]
            self.assertEqual(r[1:5], ["not in date table", NOT_JUDGED, "", ""], v)
            self.assertEqual(r[0], "unknown" if v is None else v)
            self.assertIn("not checked", r[5])
            self.assertIn("Microsoft Lifecycle", r[5])
        # A normal four-part version with a digits-only major in the table is judged.
        self.assertEqual(run("13.0.6300.2", "2026-12-01")[0][2], "past extended support")

    def test_strict_int_fake_would_reject_unguarded_cast(self):
        # Proves the fake is strict: the guard, not SQLite leniency, keeps odd strings safe.
        sql = S35["sql"].replace("CASE WHEN LEN(p.major_text) BETWEEN 1 AND 3 AND p.major_text NOT LIKE '%[^0-9]%'\n   THEN ", "CASE WHEN 1 = 1 THEN ")
        self.assertNotEqual(sql, S35["sql"])
        orig = S35["sql"]
        try:
            S35["sql"] = sql
            with self.assertRaises(sqlite3.OperationalError):
                run("13oops.0.0.0", "2026-12-01")
        finally:
            S35["sql"] = orig

    def test_esu_wording_does_not_say_paid(self):
        texts = [S35["sql"], S35["fix"], IMPACT["S35"]]
        texts.append(kit_docs())
        for t in texts:
            self.assertNotRegex(t, r"(?i)paid Extended Security|paid ESU")
        r = run("12.0.6024.0", "2026-12-01")[0]
        self.assertIn("published extended support period has ended", r[5])
        self.assertNotIn("no longer ships security updates for this version unless", r[5])

    def test_fix_is_not_destructive_and_hedged(self):
        fix = S35["fix"]
        for phrase in ("application owner", "test it on a copy", "tested full backup",
                       "cannot be restored or attached on the older version",
                       "compatibility level", "cumulative update", "Extended Security Updates",
                       "server's own clock", "(S05 lists it)"):
            self.assertIn(phrase, fix)
        s05 = next(c for c in SERVER_CHECKS if c["id"] == "S05")
        self.assertIn("compatibility", s05["title"].lower())
        self.assertLess(fix.index("test it on a copy"), fix.index("Restoring a database"))
        self.assertNotRegex(fix, r"(?i)\b(drop|delete|detach|shutdown|uninstall)\b")

    def test_readme_row_and_cites(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S35 |", readme)
        self.assertIn("Extended Security Updates", readme)
        self.assertIn("learn.microsoft.com/lifecycle/products/sql-server-2016", readme)
        self.assertIn("not judged", readme)
        self.assertIn("day after", readme)


OLD = ["13.0.6300.2", "SQL Server 2016", "past extended support", "2021-07-13", "2026-07-14", "n"]
UNJ = ["18.0.100.1", "not in date table", NOT_JUDGED, "", "", "n"]
UNJ19 = ["19.0.1.1", "not in date table", NOT_JUDGED, "", "", "n"]


class FakeConn:
    """Returns the given S35 rows the way sqlcmd prints them (SEP-joined + row count)."""

    def __init__(self, rows):
        self.rows = rows

    def query(self, sql, db="master"):
        from sqlhc.runner import SEP
        lines = [SEP.join(r) for r in self.rows] + [f"({len(self.rows)} rows affected)"]
        return 0, "\n".join(lines) + "\n", ""


class S35CollectorTests(unittest.TestCase):
    """The collector stores a 'not judged' row as a check error, never as a finding."""

    def test_not_judged_becomes_error(self):
        from sqlhc.runner import run_check
        r = run_check(FakeConn([UNJ]), S35, "master")
        self.assertEqual(set(r), {"error"})
        self.assertTrue(r["error"].startswith("not judged:"))
        self.assertIn("Microsoft Lifecycle", r["error"])
        self.assertLessEqual(len(r["error"]), 200)

    def test_judged_row_stays_a_finding(self):
        from sqlhc.runner import run_check
        self.assertEqual(run_check(FakeConn([OLD]), S35, "master"), {"rows": [OLD]})
        self.assertEqual(run_check(FakeConn([]), S35, "master"), {"rows": []})

    def test_report_for_unknown_only_run_is_incomplete_not_a_finding(self):
        from sqlhc.html_report import render_html
        from sqlhc.runner import render_markdown
        server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
        server["S01"] = {"rows": [["18.0.100.1", "RTM", "Developer", "4", "8000", "500"]]}
        from sqlhc.runner import run_check
        server["S35"] = run_check(FakeConn([UNJ]), S35, "master")
        data = {"started": "2026-12-01T00:00:00", "secs": 1.0, "probe": {}, "powerful": [],
                "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                "full_query_text": False}
        md, counts, errors = render_markdown(data)
        self.assertEqual(counts, {"high": 0, "medium": 0, "low": 0})
        self.assertEqual([e[0] for e in errors], ["S35"])
        self.assertIn("INCOMPLETE", md)
        self.assertNotIn(IMPACT["S35"], md)
        self.assertNotIn("No findings. Nothing in this run needs action", md)
        page, _, _ = render_html(data)
        self.assertNotIn("past Microsoft&#x27;s mainstream", page)
        self.assertNotIn("past Microsoft's mainstream", page)
        self.assertIn("not judged", page)


class S35CompareTests(unittest.TestCase):
    """A run that could not judge the release must never make S35 fixed, new or changed."""

    def _status(self, before, after, raw=False):
        from sqlhc.compare import compare, open_after
        from sqlhc.runner import run_check

        def res(rows):
            r = {"rows": rows} if raw else run_check(FakeConn(rows), S35, "master")
            return {"started": "2026-12-01T10:00:00", "dbs": [],
                    "results": {"server": {"S35": r}, "db": {}}}
        a = res(after)
        diff = compare(res(before), a)
        self.opened = open_after(a)
        return sorted(x["status"] for x in diff["items"] if x["check"] == "S35")

    def test_upgrade_to_unknown_release_is_not_fixed(self):
        for raw in (False, True):  # collector output, and a hand-made run file with the raw row
            self.assertEqual(self._status([OLD], [UNJ], raw), ["unknown"], raw)
            self.assertEqual(self.opened["medium"], 0, raw)

    def test_unknown_release_before_is_not_new(self):
        for raw in (False, True):
            self.assertEqual(self._status([UNJ], [OLD], raw), ["unknown"], raw)
            self.assertEqual(self.opened["medium"], 1, raw)  # the after run's real finding

    def test_not_judged_both_sides_is_unknown_never_unchanged_or_changed(self):
        for raw in (False, True):
            self.assertEqual(self._status([UNJ], [UNJ], raw), ["unknown"], raw)
            self.assertEqual(self._status([UNJ], [UNJ19], raw), ["unknown"], raw)
            self.assertEqual(self.opened["medium"], 0, raw)

    def test_real_upgrade_to_supported_release_is_fixed(self):
        self.assertEqual(self._status([OLD], []), ["fixed"])
        self.assertEqual(self._status([], [OLD]), ["new"])
        self.assertEqual(self._status([OLD], [OLD]), ["unchanged"])


if __name__ == "__main__":
    unittest.main()
