"""S33: database owner has no login, or is an enabled login other than sa.

Offline proof only: the query shape, advice wording, IMPACT and compare keys. The real
SQL still needs a disposable lab run (seed an owner-less and a non-sa-owned database).
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, WINDOWED, compare  # noqa: E402
from sqlhc.runner import findings_of, guard  # noqa: E402
from sqlhc.summary import IMPACT, top_findings  # noqa: E402

S33 = next(c for c in SERVER_CHECKS if c["id"] == "S33")


def norm(sql):
    return re.sub(r"\s+", " ", sql)


class S33CheckTests(unittest.TestCase):
    def test_shape(self):
        guard(S33["sql"])
        self.assertEqual(S33["severity"], "low")
        self.assertEqual(S33["area"], "Security")
        self.assertEqual(S33["cols"], ["database", "owner", "owner_type", "issue"])
        self.assertNotIn("S33", {c["id"] for c in DB_CHECKS})  # instance-level: one query
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S10") + 1], "S33")
        self.assertEqual(len(ids), len(set(ids)))

    def test_sql_matches_owner_by_sid_with_left_join(self):
        sql = norm(S33["sql"])
        self.assertIn("FROM sys.databases d LEFT JOIN sys.server_principals sp ON sp.sid = d.owner_sid", sql)
        # Owner with no login: the LEFT JOIN found nothing.
        self.assertIn("sp.sid IS NULL OR", sql)
        # sa by principal_id 1 (renamed sa still counts), not by name.
        self.assertIn("sp.principal_id <> 1", sql)
        self.assertNotRegex(sql, r"sp\.name\s*(<>|=|NOT IN)\s*'sa'")
        # Disabled dedicated owner logins are a documented pattern: not listed.
        self.assertIn("sp.is_disabled = 0", sql)

    def test_scope_user_databases_no_snapshots(self):
        sql = norm(S33["sql"])
        self.assertIn("d.database_id > 4", sql)
        self.assertIn("d.source_database_id IS NULL", sql)
        self.assertIn("ORDER BY d.name", sql)
        self.assertNotIn("TOP", sql)  # full list: one row per user database at most

    def test_issue_labels(self):
        sql = S33["sql"]
        self.assertIn("'owner has no login on this server'", sql)
        self.assertIn("'owned by an enabled login other than sa'", sql)
        self.assertIn("ISNULL(sp.name, 'NO LOGIN')", sql)

    def test_advice_conservative_and_ordered(self):
        fix = S33["fix"]
        self.assertTrue(fix.startswith("Change nothing until the database's owner agrees."))
        steps = ["First record the current owner SID", "approved rollback plan", "leave it",
                 "through a group login", "Before changing ownership, review",
                 "cross-database ownership chaining", "test these paths with the proposed owner",
                 "ALTER AUTHORIZATION ON DATABASE::<database> TO <login>",
                 "loses the dbo mapping", "then test", "Msg 15110", "do not drop that user"]
        pos = [fix.index(s) for s in steps]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("change window", fix)
        self.assertNotIn("cannot be set back", fix)  # too absolute: a group-login Windows owner exists
        self.assertIn("Do not use the deprecated sp_changedbowner", fix)
        self.assertIn("TRUSTWORTHY ON (S04)", fix)
        for bad in ("DROP USER", "DROP LOGIN", "DROP DATABASE", "sp_dropuser", "ALTER AUTHORIZATION ON SCHEMA",
                    "allow updates", "TRUSTWORTHY OFF"):
            self.assertNotIn(bad, fix)

    def test_impact_hedged(self):
        text = IMPACT["S33"]
        self.assertIn("confirm each owner is intended before changing anything", text)
        self.assertNotIn("must", text)

    def test_compare_keys(self):
        self.assertEqual(KEY_COLS["S33"], ["database"])
        self.assertNotIn("S33", CAPPED)
        self.assertNotIn("S33", WINDOWED)

        def run(rows, dbs=("Sales",)):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S33"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-11-30 01:00:00",
                    "secs": 1, "dbs": list(dbs), "skipped_dbs": [],
                    "results": {"server": server, "db": {d: {} for d in dbs}}, "full_query_text": False}

        a = ["Sales", "NO LOGIN", "NONE", "owner has no login on this server"]
        b = ["Sales", "app_owner", "SQL_LOGIN", "owned by an enabled login other than sa"]
        st = [x["status"] for x in compare(run([a]), run([b]))["items"] if x["check"] == "S33"]
        self.assertEqual(st, ["changed"])
        st = [x["status"] for x in compare(run([a]), run([]))["items"] if x["check"] == "S33"]
        self.assertEqual(st, ["fixed"])
        # Database not checked in the after run (offline): unknown, never fixed.
        st = [x["status"] for x in compare(run([a]), run([], dbs=()))["items"] if x["check"] == "S33"]
        self.assertEqual(st, ["unknown"])

    def test_finding_reaches_summary(self):
        server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
        server["S33"] = {"rows": [["Sales", "NO LOGIN", "NONE", "owner has no login on this server"]]}
        data = {"results": {"server": server, "db": {}}, "dbs": [], "skipped_dbs": []}
        found = findings_of(data)
        self.assertEqual([f[0]["id"] for f in found], ["S33"])
        self.assertEqual([f[0]["id"] for f in top_findings(found)], ["S33"])
        # Security ranks below Recoverability: an S02 finding comes first.
        server["S02"] = {"rows": [["Sales", "NEVER"]]}
        self.assertEqual([f[0]["id"] for f in top_findings(findings_of(data))][:2], ["S02", "S33"])


if __name__ == "__main__":
    unittest.main()
