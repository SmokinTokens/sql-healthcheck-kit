"""S53: stored procedures in master marked to run at every service start.

Offline proof only. The shipped SQL text is run on SQLite against fake sys.procedures,
sys.schemas and sys.configurations tables (attached as schema "sys"), with two mechanical
adaptations: 'master.sys.' becomes 'sys.' (SQLite has no three-part names) and
CONVERT(varchar(19), x, 120) becomes a pass-through on the stored text. This proves the row
filter (is_auto_executed only), the option notes and the fail-closed unknown rows, not SQL
Server execution. Lab proof 27 checks a marked procedure and an unmarked control on a real
container.
"""
import json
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
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S53 = next(c for c in SERVER_CHECKS if c["id"] == "S53")
OPT = "scan for startup procs"
NOTE_ON = ("marked startup: runs with sysadmin permissions at each service start while scan for "
           "startup procs is configured 1")
NOTE_OFF = ("marked startup, but scan for startup procs is configured 0: it does not run at service "
            "start while the option stays 0; turning the option on re-arms it")
NOTE_NO_OPT = "unknown: no scan for startup procs value in sys.configurations"
NOTE_HIDDEN = ("unknown: this login cannot be shown to see every procedure in master (VIEW ANY DEFINITION, "
               "VIEW DEFINITION on master or its dbo schema missing, or a VIEW DEFINITION or CONTROL deny in master)")
ALL_PERMS = ((None, None, "VIEW ANY DEFINITION"), ("master", "DATABASE", "VIEW DEFINITION"),
             ("dbo", "SCHEMA", "VIEW DEFINITION"))
D1, D2 = "2026-12-05 09:00:00", "2026-12-05 09:30:00"
# (object_id, name, schema_id, type_desc, is_auto_executed, create_date, modify_date)
MARKED = (901, "lab_s53_startup", 1, "SQL_STORED_PROCEDURE", 1, D1, D2)
PLAIN = (902, "lab_s53_plain", 1, "SQL_STORED_PROCEDURE", 0, D1, D1)
SCHEMAS = [(1, "dbo"), (5, "ops")]


def adapt(sql):
    out = sql.replace("master.sys.", "sys.")
    out = re.sub(r"CONVERT\(varchar\(19\), ([a-z_.]+), 120\)", r"CONVERT_120(\1)", out)
    assert out.count("CONVERT_120(") == sql.count("CONVERT(")
    assert "master." not in out
    return out


def run(procs=(MARKED, PLAIN), in_use=0, cfg=None, option=True, perms=ALL_PERMS, denies=()):
    """perms: (securable, class, permission) triples HAS_PERMS_BY_NAME answers 1 for.
    denies: (class, state, permission_name) rows in master.sys.database_permissions."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.procedures (object_id INTEGER, name TEXT, schema_id INTEGER, "
                    "type_desc TEXT, is_auto_executed INTEGER, create_date TEXT, modify_date TEXT)")
        con.execute("CREATE TABLE sys.schemas (schema_id INTEGER, name TEXT)")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("CREATE TABLE sys.database_permissions (class INTEGER, state TEXT, permission_name TEXT)")
        con.execute("INSERT INTO sys.database_permissions VALUES (0, 'G', 'CONNECT')")
        con.executemany("INSERT INTO sys.database_permissions VALUES (?, ?, ?)", denies)
        con.executemany("INSERT INTO sys.procedures VALUES (?, ?, ?, ?, ?, ?, ?)", procs)
        con.executemany("INSERT INTO sys.schemas VALUES (?, ?)", SCHEMAS)
        con.execute("INSERT INTO sys.configurations VALUES ('cost threshold for parallelism', 5, 5)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)",
                        (OPT, in_use if cfg is None else cfg, in_use))
        held = set(perms)
        con.create_function("HAS_PERMS_BY_NAME", 3, lambda a, b, p: 1 if (a, b, p) in held else 0)
        con.create_function("CONVERT_120", 1, lambda d: d)
        return [[str(v) for v in r] for r in con.execute(adapt(S53["sql"])).fetchall()]


def row(name="lab_s53_startup", oid="901", in_use="1", cfg="1", note=NOTE_ON, schema="dbo",
        created=D1, modified=D2):
    return [schema, name, oid, "SQL_STORED_PROCEDURE", created, modified, in_use, cfg, note]


class FakeConn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S53CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S53["sql"])
        self.assertEqual(S53["severity"], "medium")
        self.assertEqual(S53["area"], "Security")
        self.assertIn(S53["area"], AREA_RANK)
        self.assertEqual(S53["cols"], ["schema", "procedure", "object_id", "type", "created", "modified",
                                       "scan_in_use", "scan_configured", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S53"), 1)
        self.assertNotIn("S53", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S53"], ["schema", "procedure"])
        self.assertNotIn("S53", CAPPED)
        self.assertEqual(S53["unjudged"]["col"], "scan_in_use")
        self.assertEqual(S53["unjudged"]["value"], "unknown")

    def test_never_reads_the_body(self):
        sql = S53["sql"].lower()
        for bad in ("object_definition", "sql_modules", "all_sql_modules", "syscomments", "sp_helptext"):
            self.assertNotIn(bad, sql)
        # Startup procedures live in master; the check reads master's catalog explicitly.
        self.assertIn("FROM master.sys.procedures p", S53["sql"])
        self.assertIn("JOIN master.sys.schemas sc", S53["sql"])
        self.assertIn("WHERE p.is_auto_executed = 1", S53["sql"])

    def test_marked_listed_control_not(self):
        self.assertEqual(run(in_use=1), [row()])
        self.assertEqual(run(procs=(PLAIN,), in_use=1), [])

    def test_option_off_note(self):
        self.assertEqual(run(in_use=0), [row(in_use="0", cfg="0", note=NOTE_OFF)])

    def test_note_follows_configured_value(self):
        # Marked procs set the option to configured 1 at once; value_in_use changes at restart.
        self.assertEqual(run(in_use=0, cfg=1), [row(in_use="0", cfg="1", note=NOTE_ON)])
        self.assertEqual(run(in_use=1, cfg=0), [row(in_use="1", cfg="0", note=NOTE_OFF)])

    def test_schema_and_order(self):
        other = (903, "a_first", 5, "SQL_STORED_PROCEDURE", 1, D1, D1)
        got = run(procs=(MARKED, PLAIN, other), in_use=1)
        self.assertEqual([(r[0], r[1]) for r in got], [("dbo", "lab_s53_startup"), ("ops", "a_first")])

    def test_missing_option_is_unknown(self):
        got = run(option=False)
        self.assertIn(["(server option)", "scan for startup procs"] + ["unknown"] * 6 + [NOTE_NO_OPT], got)
        self.assertIn(row(in_use="unknown", cfg="unknown", note=NOTE_NO_OPT), got)

    def test_without_view_any_definition_is_unknown(self):
        hidden = [["(master procedures)", "(not visible to this login)"] + ["unknown"] * 6 + [NOTE_HIDDEN]]
        self.assertEqual(run(procs=(), in_use=1, perms=()), hidden)
        self.assertEqual(run(procs=(), in_use=1), [])
        # Each visibility permission missing on its own fails closed (a narrower deny makes
        # HAS_PERMS_BY_NAME return 0 for that scope while the server probe still says 1).
        for missing in ALL_PERMS:
            held = tuple(x for x in ALL_PERMS if x != missing)
            self.assertEqual(run(procs=(), in_use=1, perms=held), hidden, missing)

    def test_deny_in_master_fails_closed(self):
        hidden = [["(master procedures)", "(not visible to this login)"] + ["unknown"] * 6 + [NOTE_HIDDEN]]
        # Object (1), schema (3) or database (0) deny of VIEW DEFINITION or CONTROL, any grantee.
        for cls in (0, 1, 3):
            for perm in ("VIEW DEFINITION", "CONTROL"):
                got = run(in_use=1, denies=[(cls, "D", perm)])
                self.assertIn(hidden[0], got, (cls, perm))
        # Grants, other denies and other classes do not.
        for d in ((1, "G", "VIEW DEFINITION"), (1, "D", "EXECUTE"), (4, "D", "VIEW DEFINITION"),
                  (1, "W", "VIEW DEFINITION")):
            self.assertEqual(run(in_use=1, denies=[d]), [row()], d)
        sql = S53["sql"]
        self.assertIn("FROM master.sys.database_permissions dp", sql)
        self.assertIn("HAS_PERMS_BY_NAME('master', 'DATABASE', 'VIEW DEFINITION')", sql)
        self.assertIn("HAS_PERMS_BY_NAME('dbo', 'SCHEMA', 'VIEW DEFINITION')", sql)

    def test_unknown_rows_become_check_error(self):
        for rows in (run(option=False), run(procs=(), perms=()), run(in_use=1, perms=()),
                     run(in_use=1, denies=[(1, "D", "VIEW DEFINITION")])):
            self.assertTrue(rows)
            self.assertEqual(run_check(FakeConn(rows), S53, "master"), {"error": S53["unjudged"]["error"]}, rows)
        self.assertTrue(S53["unjudged"]["error"].startswith("not judged:"))
        rows = run(in_use=1)
        self.assertEqual(run_check(FakeConn(rows), S53, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            for r in run(in_use=in_use, cfg=cfg):
                self.assertIn(r[6], ("0", "1"))

    def test_impact_line(self):
        text = IMPACT["S53"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for phrase in ("sysadmin permissions", "once scan for startup procs is on", "does not read their code"):
            self.assertIn(phrase, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S53["fix"])
        order = ["Do not unmark or drop a listed procedure at once",
                 "Find its owner and purpose first",
                 "same permissions as members of the sysadmin role",
                 "possible security incident",
                 "keep the evidence",
                 "this report never reads it",
                 "compare the created and modified dates",
                 "review who is a sysadmin member",
                 "If the owners agree it is not needed",
                 "@OptionValue = 'off' (needs sysadmin) before you change or drop the procedure",
                 "sets scan for startup procs back to 0 on its own",
                 "Setting scan for startup procs to 0 alone leaves the mark in place",
                 "re-arms every marked procedure",
                 "it never reads the procedure body"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("DROP PROCEDURE", "KILL", "restart the service", "WITH OVERRIDE", "OBJECT_DEFINITION",
                    "sp_helptext"):
            self.assertNotIn(bad, fix)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S53 |", readme)
        self.assertIn("Lab proof 27 (`lab/seed-startup.sql`, `lab/assert-startup.py`)", readme)
        self.assertIn("sp-procoption-transact-sql", readme)
        self.assertIn("configure-the-scan-for-startup-procs-server-configuration-option", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 57)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)
        self.assertIn("The sample report shows the lab result: S53 lists `dbo.lab_s53_startup` only.", readme)

    def test_sample_has_real_s53_result(self):
        # Lab run 2026-12-05: only the planted startup procedure listed; the unmarked control is not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s53 = json.load(f)["results"]["server"]["S53"]
        self.assertNotIn("error", s53)
        self.assertEqual([(r[0], r[1]) for r in s53["rows"]], [("dbo", "lab_s53_startup")])

    def test_compare(self):
        def res(s53):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S53"] = s53
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted((x["status"], (x["after"] or x["before"])[1])
                          for x in compare(before, after)["items"] if x["check"] == "S53")
        on, off = row(), row(in_use="0", cfg="0", note=NOTE_OFF)
        # Option moved, same procedure: changed, not fixed plus new.
        self.assertEqual(st(res({"rows": [on]}), res({"rows": [off]})), [("changed", "lab_s53_startup")])
        # Recreated with new dates and object_id: still the same item, changed.
        again = row(oid="955", created=D2, modified=D2)
        self.assertEqual(st(res({"rows": [on]}), res({"rows": [again]})), [("changed", "lab_s53_startup")])
        # Unmarked: fixed. Newly marked: new.
        self.assertEqual(st(res({"rows": [on]}), res({"rows": []})), [("fixed", "lab_s53_startup")])
        self.assertEqual(st(res({"rows": []}), res({"rows": [on]})), [("new", "lab_s53_startup")])
        # A not-judged run (stored as an error) is never read as fixed.
        err = {"error": S53["unjudged"]["error"]}
        self.assertNotIn("fixed", [s for s, _ in st(res({"rows": [on]}), res(err))])


if __name__ == "__main__":
    unittest.main()
