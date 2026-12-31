"""S32: no enabled, unfiltered SQL Agent alert notifying an enabled operator for
severity 19-25 or errors 823/824/825.

Offline proof only. The relational tests run a mechanically adapted copy of the
shipped query in SQLite (T-SQL-only spellings swapped one for one); they prove the
row logic, not that SQL Server accepts the query. A lab run is still needed.
"""
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kit_docs import kit_docs
from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import findings_of, guard, render_markdown, rows_of  # noqa: E402
from sqlhc.summary import IMPACT  # noqa: E402

S32 = next(c for c in SERVER_CHECKS if c["id"] == "S32")
GRANTED = {
    "sysalerts": {"id", "message_id", "severity", "enabled", "database_name", "event_description_keyword"},
    "sysnotifications": {"alert_id", "operator_id", "notification_method"},
    "sysoperators": {"id", "enabled"},
}
ALIAS = {"a": "sysalerts", "n": "sysnotifications", "o": "sysoperators"}
ALL = ["severity 19", "severity 20", "severity 21", "severity 22", "severity 23", "severity 24",
       "severity 25", "error 823", "error 824", "error 825"]


def grant_code():
    with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
        return "\n".join(line.split("--", 1)[0] for line in f.read().splitlines())


def to_sqlite(sql):
    """One-for-one swaps of T-SQL-only spellings; every swap must hit exactly as often as expected."""
    swaps = [
        (r"^;WITH c AS \(\n SELECT v\.kind, v\.num FROM \(VALUES (.*?)\) v \(kind, num\)\),",
         r"WITH c(kind, num) AS (VALUES \1),", 1, re.S | re.M),
        (r"msdb\.dbo\.", "", 3, 0),
        (r"\bISNULL\(", "IFNULL(", 2, 0),
        (r"N'", "'", None, 0),
        (r"c\.kind \+ ' ' \+ CAST\(c\.num AS varchar\(3\)\)", "c.kind || ' ' || CAST(c.num AS text)", 1, 0),
        (r"@@VERSION", ":version", 2, 0),
        (r"CAST\(SERVERPROPERTY\('EngineEdition'\) AS int\)", ":edition", 1, 0),
    ]
    for pat, rep, n, flags in swaps:
        sql, hits = re.subn(pat, rep, sql, flags=flags)
        if n is not None:
            assert hits == n, (pat, hits)
    return sql


class S32Db:
    def __init__(self, case):
        self.db = sqlite3.connect(":memory:")
        case.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE sysalerts (id int, message_id int, severity int, enabled int,"
            " database_name text, event_description_keyword text);"
            "CREATE TABLE sysnotifications (alert_id int, operator_id int, notification_method int);"
            "CREATE TABLE sysoperators (id int, enabled int);")
        self.next_id = 1

    def alert(self, msg=0, sev=0, enabled=1, db=None, kw=None, ops=(), method=1):
        aid = self.next_id
        self.next_id += 1
        self.db.execute("INSERT INTO sysalerts VALUES (?,?,?,?,?,?)", (aid, msg, sev, enabled, db, kw))
        for op in ops:
            self.db.execute("INSERT INTO sysnotifications VALUES (?,?,?)", (aid, op, method))
        return aid

    def operator(self, oid, enabled=1):
        self.db.execute("INSERT INTO sysoperators VALUES (?,?)", (oid, enabled))

    def run(self, version="Microsoft SQL Server 2022 (RTM) ... on Windows Server 2022", edition=3):
        rows = self.db.execute(to_sqlite(S32["sql"]), {"version": version, "edition": edition}).fetchall()
        return [[str(x) for x in r] for r in rows]


def full_cover(t, op=1):
    for sev in range(19, 26):
        t.alert(sev=sev, ops=[op])
    for msg in (823, 824, 825):
        t.alert(msg=msg, ops=[op])


class S32ShapeTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S32["sql"])
        self.assertEqual(S32["severity"], "medium")
        self.assertEqual(S32["area"], "Configuration")
        self.assertEqual(S32["cols"], ["condition", "issue", "enabled_alerts"])
        self.assertIn("S32", IMPACT)

    def test_reads_only_granted_alert_columns(self):
        objs = set(re.findall(r"\bmsdb\.dbo\.(\w+)", S32["sql"]))
        self.assertEqual(objs, set(GRANTED))
        self.assertNotRegex(S32["sql"], r"\bsys\.")
        for alias, col in re.findall(r"\b(a|n|o)\.(\w+)", S32["sql"]):
            self.assertIn(col, GRANTED[ALIAS[alias]], f"{alias}.{col}")
        # Names, e-mail/pager addresses and free text never leave the server.
        for bad in ("name", "email_address", "pager_address", "netsend_address", "notification_message",
                    "job_id", "performance_condition"):
            self.assertNotRegex(S32["sql"], rf"\.{bad}\b", bad)
        self.assertNotRegex(S32["sql"], r"SELECT\s+\*|COUNT\(\s*\*\s*\)|\w\.\*")

    def test_grant_script_matches_columns_read(self):
        code = grant_code()
        for table, cols in GRANTED.items():
            m = re.search(rf"GRANT SELECT \(([^)]*)\) ON dbo\.{table} TO hc_reader", code)
            self.assertIsNotNone(m, table)
            assert m is not None
            self.assertEqual({x.strip() for x in m.group(1).split(",")}, cols, table)
        self.assertNotIn("sysmail", code.lower())
        self.assertNotIn("sqlagentreaderrole", code.lower())

    def test_conditions_cover_severity_19_to_25_and_823_824_825(self):
        sql = S32["sql"]
        for sev in range(19, 26):
            self.assertIn(f"('severity', {sev})", sql)
        for msg in (823, 824, 825):
            self.assertIn(f"('error', {msg})", sql)
        self.assertIn("a.message_id = 0 AND a.severity = c.num", sql)

    def test_advice_is_owner_first_and_honest(self):
        fix = S32["fix"]
        self.assertLess(fix.index("Agree with the server's owner"), fix.index("sp_add_alert"))
        for phrase in ("Database Mail", "test message", "delay", "only run a job",
                       "does not verify that logging, Database Mail or the operator's address", "Linux",
                       "never fire"):
            self.assertIn(phrase, fix)
        for bad in ("sp_delete_alert", "sp_update_alert", "drop", "DROP"):
            self.assertNotIn(bad, fix)

    def test_r1_advice_names_overlap_event_log_and_unproven_delivery(self):
        fix = S32["fix"]
        for phrase in ("severity 24 alert also fires for error 824", "Windows application log",
                       "does not prove that any alert fires", "confirm that with the owner"):
            self.assertIn(phrase, fix)
        # IMPACT describes missing definitions, never a proven delivery failure.
        self.assertIn("missing or name no enabled operator", IMPACT["S32"])
        for bad in ("No working", "will go unnoticed", "never reaches"):
            self.assertNotIn(bad, IMPACT["S32"])

    def test_readme_check_count_matches_registries(self):
        from sqlhc.checks import DB_CHECKS
        readme = kit_docs()
        self.assertIn(f"| Checks | {len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks |", readme)
        self.assertIn("| S32 |", readme)
        self.assertIn("Windows application log", readme)

    def test_compare_key_is_condition_and_uncapped(self):
        self.assertEqual(KEY_COLS["S32"], ["condition"])
        self.assertNotIn("S32", CAPPED)


class S32RelationalTests(unittest.TestCase):
    """Adapted query in SQLite: row logic only, not SQL Server proof."""

    def test_empty_msdb_lists_all_ten(self):
        rows = S32Db(self).run()
        self.assertEqual([r[0] for r in rows], ALL)
        self.assertEqual({r[1] for r in rows}, {"no enabled alert"})
        self.assertEqual({r[2] for r in rows}, {"0"})

    def test_full_cover_with_enabled_operator_is_clean(self):
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        self.assertEqual(t.run(), [])

    def test_disabled_alert_does_not_cover(self):
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        t.db.execute("UPDATE sysalerts SET enabled = 0 WHERE message_id = 824")
        self.assertEqual(t.run(), [["error 824", "no enabled alert", "0"]])

    def test_alert_without_notification_or_with_disabled_operator(self):
        t = S32Db(self)
        t.operator(1)
        t.operator(2, enabled=0)
        full_cover(t)
        t.db.execute("DELETE FROM sysnotifications WHERE alert_id = 1")   # severity 19
        t.db.execute("UPDATE sysnotifications SET operator_id = 2 WHERE alert_id = 2")  # severity 20
        t.db.execute("UPDATE sysnotifications SET operator_id = 99 WHERE alert_id = 3")  # missing op
        self.assertEqual(t.run(), [["severity 19", "enabled alert notifies no enabled operator", "1"],
                                   ["severity 20", "enabled alert notifies no enabled operator", "1"],
                                   ["severity 21", "enabled alert notifies no enabled operator", "1"]])

    def test_zero_method_notification_does_not_cover(self):
        # Warden r1 on PR #27: notification_method 0 means every method is off, so an
        # association to an enabled operator with method 0 must not count as coverage.
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        t.db.execute("UPDATE sysnotifications SET notification_method = 0 WHERE alert_id = 1")  # sev 19
        self.assertEqual(t.run(), [["severity 19", "enabled alert notifies no enabled operator", "1"]])

    def test_zero_method_beside_a_real_method_still_covers(self):
        t = S32Db(self)
        t.operator(1)
        t.operator(2)
        full_cover(t)
        t.db.execute("INSERT INTO sysnotifications VALUES (1, 2, 0)")
        self.assertEqual(t.run(), [])

    def test_every_documented_method_covers(self):
        for method in (1, 2, 4, 7):
            t = S32Db(self)
            t.operator(1)
            full_cover(t)
            t.db.execute("UPDATE sysnotifications SET notification_method = ?", (method,))
            self.assertEqual(t.run(), [], method)

    def test_lab_shape_zero_method_plus_disabled_operator(self):
        # Mirrors lab/seed-alerts.sql error 824: disabled operator by e-mail, enabled operator
        # with method 0 -> not covered (the lab itself is Linux, so only offline proves this).
        t = S32Db(self)
        t.operator(1)
        t.operator(2, enabled=0)
        full_cover(t)
        t.db.execute("UPDATE sysnotifications SET operator_id = 2 WHERE alert_id = 9")  # error 824
        t.db.execute("INSERT INTO sysnotifications VALUES (9, 1, 0)")
        self.assertEqual(t.run(), [["error 824", "enabled alert notifies no enabled operator", "1"]])

    def test_sql_requires_nonzero_method(self):
        self.assertIn("n.notification_method <> 0", S32["sql"])

    def test_filtered_alert_does_not_cover(self):
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        t.db.execute("UPDATE sysalerts SET database_name = 'Sales' WHERE severity = 22")
        t.db.execute("UPDATE sysalerts SET event_description_keyword = 'disk' WHERE message_id = 825")
        self.assertEqual(t.run(), [["severity 22", "only database- or keyword-filtered alerts", "1"],
                                   ["error 825", "only database- or keyword-filtered alerts", "1"]])

    def test_empty_string_filters_count_as_unfiltered(self):
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        t.db.execute("UPDATE sysalerts SET database_name = '', event_description_keyword = ''")
        self.assertEqual(t.run(), [])

    def test_one_good_alert_among_bad_ones_covers(self):
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        t.alert(msg=823, enabled=0)
        t.alert(msg=823, db="Sales", ops=[1])
        self.assertEqual(t.run(), [])

    def test_error_alert_needs_message_id_not_severity(self):
        # An error-number alert has severity 0; a severity alert has message_id 0.
        # A row with message_id 824 must not cover severity 24, and vice versa.
        t = S32Db(self)
        t.operator(1)
        t.alert(msg=824, ops=[1])
        t.alert(sev=24, ops=[1])
        rows = t.run()
        names = [r[0] for r in rows]
        self.assertNotIn("error 824", names)
        self.assertNotIn("severity 24", names)
        self.assertEqual(len(rows), 8)

    def test_count_shows_enabled_alerts_only(self):
        t = S32Db(self)
        t.alert(sev=19)
        t.alert(sev=19)
        t.alert(sev=19, enabled=0)
        rows = {r[0]: r for r in t.run()}
        self.assertEqual(rows["severity 19"][1:], ["enabled alert notifies no enabled operator", "2"])

    def test_express_returns_nothing(self):
        self.assertEqual(S32Db(self).run(edition=4), [])

    def test_linux_lists_every_condition_even_when_covered(self):
        t = S32Db(self)
        t.operator(1)
        full_cover(t)
        rows = t.run(version="Microsoft SQL Server 2022 (RTM-CU20) ... on Linux (Ubuntu 22.04.5 LTS)")
        self.assertEqual([r[0] for r in rows], ALL)
        self.assertEqual({r[1] for r in rows}, {"Linux: Agent alerts are not supported"})
        self.assertEqual({r[2] for r in rows}, {"1"})


class S32ReportTests(unittest.TestCase):
    def run_data(self, s32):
        server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
        server["S01"] = {"rows": [["16.0.1", "RTM", "Developer", "4", "8000", "300"]]}
        server["S32"] = s32
        return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-11-30T00:00:00", "secs": 1.0,
                "probe": {}, "powerful": [], "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                "full_query_text": False}

    def test_lab_shaped_output_parses_and_renders(self):
        out = "severity 19\x1fno enabled alert\x1f0\nerror 825\x1fenabled alert notifies no enabled operator\x1f1\n\n(2 rows affected)\n"
        d = [0]
        rows = rows_of(out, len(S32["cols"]), d)
        self.assertEqual(d[0], 0)
        data = self.run_data({"rows": rows})
        self.assertEqual([f[0]["id"] for f in findings_of(data)], ["S32"])
        md, counts, errors = render_markdown(data)
        self.assertEqual(errors, [])
        self.assertEqual(counts["medium"], 1)
        self.assertIn("S32 [MEDIUM]", md)

    def test_permission_error_is_not_clean(self):
        # Missing grants: Msg 229/230. The report must list S32 as an error, never clean.
        data = self.run_data({"error": "Msg 229, Level 14: The SELECT permission was denied on the object"})
        md, _, errors = render_markdown(data)
        self.assertEqual([cid for cid, _ in errors], ["S32"])
        self.assertNotIn("S32", [f[0]["id"] for f in findings_of(data)])

    def test_compare_issue_change_is_changed_and_error_is_unknown(self):
        before = self.run_data({"rows": [["severity 19", "no enabled alert", "0"]]})
        after = self.run_data({"rows": [["severity 19", "enabled alert notifies no enabled operator", "1"]]})
        items = [x for x in compare(before, after)["items"] if x["check"] == "S32"]
        self.assertEqual([x["status"] for x in items], ["changed"])
        fixed = [x for x in compare(before, self.run_data({"rows": []}))["items"] if x["check"] == "S32"]
        self.assertEqual([x["status"] for x in fixed], ["fixed"])
        err = [x for x in compare(before, self.run_data({"error": "denied"}))["items"] if x["check"] == "S32"]
        self.assertEqual([x["status"] for x in err], ["unknown"])


if __name__ == "__main__":
    unittest.main()
