"""S44/S45: enabled server-level logon triggers (S44) and DDL triggers (S45, context).

Offline proof only. The shipped SQL text runs on SQLite against fake sys.server_triggers and
sys.server_trigger_events tables (attached as schema "sys"), with CONVERT(varchar(19), x, 120)
and HAS_PERMS_BY_NAME as Python functions. This proves the row filters (enabled LOGON listed
by S44; enabled non-LOGON listed by S45; disabled listed by neither), the event count and the
fail-closed unknown row, not SQL Server execution. Lab proof 21 checks planted triggers on a
real container.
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
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import guard, render_markdown  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S44 = next(c for c in SERVER_CHECKS if c["id"] == "S44")
S45 = next(c for c in SERVER_CHECKS if c["id"] == "S45")
NOTE = "enabled LOGON trigger: runs at every login; a ROLLBACK or a failing error in it rejects the login, sysadmin too"
UNKNOWN44 = ["(server triggers)", "unknown", "unknown", "unknown", "unknown",
             "unknown: this login lacks VIEW ANY DEFINITION, so server triggers are hidden"]
UNKNOWN45 = ["(server triggers)", "unknown", "unknown", "unknown", "unknown", "unknown"]
D1 = "2026-12-01 10:00:00"
D2 = "2026-12-02 11:30:00"


def run(chk, triggers=(), events=(), perms=("VIEW ANY DEFINITION",)):
    """triggers: (object_id, name, type_desc, is_disabled, create_date, modify_date);
    events: (object_id, type_desc)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.server_triggers (object_id INTEGER, name TEXT, type_desc TEXT, "
                    "is_disabled INTEGER, create_date TEXT, modify_date TEXT)")
        con.execute("CREATE TABLE sys.server_trigger_events (object_id INTEGER, type_desc TEXT)")
        con.executemany("INSERT INTO sys.server_triggers VALUES (?, ?, ?, ?, ?, ?)", triggers)
        con.executemany("INSERT INTO sys.server_trigger_events VALUES (?, ?)", events)
        held = set(perms)
        con.create_function("HAS_PERMS_BY_NAME", 3, lambda a, b, p: 1 if p in held else 0)
        con.create_function("CONCAT", 2, lambda a, b: ("" if a is None else str(a)) + ("" if b is None else str(b)))
        con.create_function("CONVERT_120", 1, lambda d: d)
        sql = chk["sql"]
        # CONVERT(varchar(19), x, 120) has no SQLite form; map it to a pass-through on the stored text.
        sql2 = re.sub(r"CONVERT\(varchar\(19\), ([a-z_.]+), 120\)", r"CONVERT_120(\1)", sql)
        assert sql2.count("CONVERT_120(") == sql.count("CONVERT(")
        return [[str(v) for v in r] for r in con.execute(sql2).fetchall()]


LOGON = (101, "trg_logon", "SQL_TRIGGER", 0, D1, D2)
DDL = (102, "trg_ddl", "SQL_TRIGGER", 0, D1, D1)
OFF = (103, "trg_logon_off", "SQL_TRIGGER", 1, D1, D1)
OFF_DDL = (104, "trg_ddl_off", "SQL_TRIGGER", 1, D1, D1)
EVENTS = [(101, "LOGON"), (102, "CREATE_DATABASE"), (102, "ALTER_LOGIN"), (103, "LOGON"), (104, "DROP_LOGIN")]
ROW44 = ["trg_logon", "101", "SQL_TRIGGER", D1, D2, NOTE]
ROW45 = ["trg_ddl", "102", "SQL_TRIGGER", "2", D1, D1]


class S44S45CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        for chk in (S44, S45):
            guard(chk["sql"])
            self.assertIn(chk["area"], AREA_RANK)
            self.assertEqual(chk["unjudged"]["col"], "object_id")
            self.assertEqual(chk["unjudged"]["value"], "unknown")
            self.assertNotIn(chk["id"], [c["id"] for c in DB_CHECKS])
        self.assertEqual((S44["severity"], S44["area"]), ("medium", "Security"))
        self.assertEqual((S45["severity"], S45["area"]), ("info", "Inventory"))
        self.assertEqual(S44["cols"], ["trigger", "object_id", "type", "created", "modified", "note"])
        self.assertEqual(S45["cols"], ["trigger", "object_id", "type", "ddl_events", "created", "modified"])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))

    def test_never_reads_body(self):
        for chk in (S44, S45):
            sql = chk["sql"].lower().replace("view any definition", "")
            for word in ("object_definition", "sql_modules", "definition", "assembly_modules"):
                self.assertNotIn(word, sql)

    def test_s44_lists_enabled_logon_only(self):
        rows = run(S44, [LOGON, DDL, OFF, OFF_DDL], EVENTS)
        self.assertEqual(rows, [ROW44])

    def test_s45_lists_enabled_non_logon_only(self):
        rows = run(S45, [LOGON, DDL, OFF, OFF_DDL], EVENTS)
        self.assertEqual(rows, [ROW45])

    def test_logon_plus_ddl_trigger_is_s44_not_s45(self):
        both = (105, "trg_both", "SQL_TRIGGER", 0, D1, D1)
        ev = [(105, "LOGON"), (105, "CREATE_LOGIN")]
        self.assertEqual(run(S44, [both], ev), [["trg_both", "105", "SQL_TRIGGER", D1, D1, NOTE]])
        self.assertEqual(run(S45, [both], ev), [])

    def test_clr_trigger_listed_with_type(self):
        clr = (106, "clr_logon", "CLR_TRIGGER", 0, D1, D1)
        clr_ddl = (107, "clr_ddl", "CLR_TRIGGER", 0, D1, D1)
        self.assertEqual(run(S44, [clr], [(106, "LOGON")]), [["clr_logon", "106", "CLR_TRIGGER", D1, D1, NOTE]])
        self.assertEqual(run(S45, [clr_ddl], [(107, "ALTER_DATABASE")]),
                         [["clr_ddl", "107", "CLR_TRIGGER", "1", D1, D1]])

    def test_none_and_disabled_only(self):
        for chk in (S44, S45):
            self.assertEqual(run(chk), [])
            self.assertEqual(run(chk, [OFF, OFF_DDL], EVENTS), [])

    def test_sorted(self):
        a = (201, "b_logon", "SQL_TRIGGER", 0, D1, D1)
        b = (202, "a_logon", "SQL_TRIGGER", 0, D1, D1)
        rows = run(S44, [a, b], [(201, "LOGON"), (202, "LOGON")])
        self.assertEqual([r[0] for r in rows], ["a_logon", "b_logon"])

    def test_trigger_named_unknown_is_a_row(self):
        t = (301, "unknown", "SQL_TRIGGER", 0, D1, D1)
        self.assertEqual(run(S44, [t], [(301, "LOGON")]), [["unknown", "301", "SQL_TRIGGER", D1, D1, NOTE]])

    def test_not_visible_is_unknown(self):
        self.assertEqual(run(S44, [LOGON], EVENTS[:1], perms=()), [UNKNOWN44, ROW44])
        self.assertEqual(run(S44, perms=()), [UNKNOWN44])
        self.assertEqual(run(S45, perms=()), [UNKNOWN45])
        self.assertEqual(run(S44, perms=("VIEW SERVER STATE",)), [UNKNOWN44])


class S44TextTests(unittest.TestCase):
    @staticmethod
    def norm(s):
        return re.sub(r"\s+", " ", s)

    def test_fix_conservative_and_ordered(self):
        fix = S44["fix"]
        for phrase in ("Do not drop or disable a listed logon trigger at once", "record its definition",
                       "this report never reads it", "find its owner and purpose", "EXECUTE AS",
                       "error 3969", "error 17892", "for sysadmin members too", "SQL Server error log",
                       "dedicated administrator connection (DAC)", "minimal configuration (-f)",
                       "non-production server", "agreed window", "administrator session kept open",
                       "confirm normal logins still work", "never reads the trigger body",
                       "cannot tell whether the trigger blocks anyone", "Disabled logon triggers are not listed"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("Do not drop"), fix.index("record its definition"))
        self.assertLess(fix.index("record its definition"), fix.index("Before any change, confirm"))
        self.assertLess(fix.index("Before any change, confirm"), fix.index("Test the change"))
        self.assertLess(fix.index("Test the change"), fix.index("agreed window"))
        for bad in ("DROP TRIGGER", "DISABLE TRIGGER", "sp_settriggerorder", "-m "):
            self.assertNotIn(bad, fix)
        self.assertNotIn("fix", S45)

    def test_impact(self):
        for cid in ("S44", "S45"):
            text = IMPACT[cid]
            self.assertLessEqual(len(text), 220, cid)
            self.assertTrue(text.endswith("."), cid)
        self.assertIn("every login", IMPACT["S44"])
        self.assertIn("does not read their code", IMPACT["S44"])
        self.assertIn("context", IMPACT["S45"])

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S44"], ["object_id"])
        self.assertNotIn("S44", CAPPED)
        self.assertNotIn("S45", KEY_COLS)

    @staticmethod
    def res(s44_rows=None, s45=None, s44=None):
        server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
        server["S44"] = s44 if s44 is not None else {"rows": s44_rows or []}
        if s45 is not None:
            server["S45"] = s45
        return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 10:00:00",
                "secs": 1, "dbs": [], "skipped_dbs": [],
                "results": {"server": server, "db": {}}, "full_query_text": False}

    def test_compare(self):
        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S44")
        a = list(ROW44)
        self.assertEqual(st(self.res([a]), self.res([])), ["fixed"])
        self.assertEqual(st(self.res([]), self.res([a])), ["new"])
        for i, v in ((0, "renamed"), (4, "2026-12-03 09:00:00")):
            b = list(a)
            b[i] = v
            self.assertEqual(st(self.res([a]), self.res([b])), ["changed"], i)
        c = list(a)
        c[1] = "999"
        self.assertEqual(st(self.res([a]), self.res([c])), ["fixed", "new"])
        self.assertEqual(st(self.res([a]), self.res([UNKNOWN44])), ["unknown"])
        self.assertEqual(st(self.res([UNKNOWN44]), self.res([a])), ["unknown"])
        # S45 is context: compare never reports it.
        items = compare(self.res(s45={"rows": [ROW45]}), self.res(s45={"rows": []}))["items"]
        self.assertNotIn("S45", {x["check"] for x in items})

    def test_runner_stores_unknown_as_error(self):
        from sqlhc.runner import SEP, run_check

        class FakeConn:
            def __init__(self, rows):
                self.out = "".join(SEP.join(r) + "\n" for r in rows)

            def query(self, sql, db):
                return 0, self.out, ""
        self.assertEqual(run_check(FakeConn([UNKNOWN44]), S44, "master"), {"error": S44["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([ROW44, UNKNOWN44]), S44, "master"),
                         {"error": S44["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([ROW44]), S44, "master"), {"rows": [ROW44]})
        self.assertEqual(run_check(FakeConn([UNKNOWN45]), S45, "master"), {"error": S45["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([ROW45]), S45, "master"), {"rows": [ROW45]})
        u = ["unknown", "301", "SQL_TRIGGER", D1, D1, NOTE]
        self.assertEqual(run_check(FakeConn([u]), S44, "master"), {"rows": [u]})

    def _data(self, s45):
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["results"]["server"]["S45"] = s45
        return data

    def test_s45_shown_in_context_not_findings(self):
        from sqlhc.html_report import render_html
        data = self._data({"rows": [ROW45]})
        md, _, _ = render_markdown(data)
        ctx = md.index("## Context (no action implied)")
        self.assertIn("### S45 Enabled server-level DDL triggers (context)", md[ctx:])
        self.assertIn("trg\\_ddl", md[ctx:])
        self.assertNotIn("S45 [", md)
        page, _, _ = render_html(data)
        self.assertIn("S45 Enabled server-level DDL triggers (context)</h3><table", page)

    def test_s45_error_is_not_an_empty_table(self):
        from sqlhc.html_report import render_html
        data = self._data({"error": S45["unjudged"]["error"]})
        md, _, errors = render_markdown(data)
        sec = md[md.index("### S45 "):]
        sec = sec[:sec.index("###", 4)]
        self.assertIn("Not available:", sec)
        self.assertNotIn("| trigger |", sec)
        self.assertIn("S45", [cid for cid, _ in errors])
        page, _, _ = render_html(data)
        self.assertIn("S45 Enabled server-level DDL triggers (context)</h3><p>Not available:", page)

    def test_readme(self):
        readme = self.norm(kit_docs())
        self.assertIn("| S44 |", readme)
        self.assertIn("| S01, S12, S14, S45, D06 |", readme)
        for phrase in ("S44 and S45 read", "error 17892", "Neither reads the trigger body",
                       "Disabled triggers are not listed", "stored as a check error",
                       "dedicated administrator connection (DAC)", "Lab proof 21",
                       "it cannot block a login", "The sample report shows the lab result: S44 lists"):
            self.assertIn(phrase, readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)

    def test_sample_has_real_s44_s45_result(self):
        # Lab run 2026-12-06: enabled logon trigger in S44; DDL trigger and the CDC-created trigger in S45; disabled one in neither.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            server = json.load(f)["results"]["server"]
        for cid in ("S44", "S45"):
            self.assertNotIn("error", server[cid])
        self.assertEqual([r[0] for r in server["S44"]["rows"]], ["lab_logon_allow"])
        self.assertEqual([r[0] for r in server["S45"]["rows"]], ["lab_ddl_createdb", "tr_MScdc_db_ddl_event"])
        self.assertNotIn({}, list(server.values()))


if __name__ == "__main__":
    unittest.main()
