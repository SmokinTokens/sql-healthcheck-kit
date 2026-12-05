"""Offline tests for lab/assert-owner.py and lab/seed-owner.sql (the S33 lab proof gate)."""
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_spec = importlib.util.spec_from_file_location("assert_owner", os.path.join(ROOT, "lab", "assert-owner.py"))
assert _spec is not None and _spec.loader is not None
aown = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aown)

from sqlhc.checks import SERVER_CHECKS  # noqa: E402

OTHER = "owned by an enabled login other than sa"
NOLOGIN = "owner has no login on this server"
ROW_LOGIN = ["OwnerLogin", "lab_db_owner", "SQL_LOGIN", OTHER]
ROW_GONE = ["OwnerGone", "NO LOGIN", "NONE", NOLOGIN]


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class AssertOwnerTests(unittest.TestCase):
    def run_on(self, s33, gone="NOLOGIN", raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s33 is None else {"S33": s33}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = aown.main(p, gone)
        return rc, buf.getvalue()

    def test_pass_nologin(self):
        rc, out = self.run_on({"rows": [ROW_GONE, ROW_LOGIN]})
        self.assertEqual(rc, 0, out)
        self.assertIn("proof:", out)
        self.assertIn("OwnerGone listed", out)

    def test_pass_sa_after_attach_says_offline_only(self):
        rc, out = self.run_on({"rows": [ROW_LOGIN]}, gone="SA")
        self.assertEqual(rc, 0, out)
        self.assertIn("offline only", out)

    def test_nologin_missing_gone_fails(self):
        rc, out = self.run_on({"rows": [ROW_LOGIN]})
        self.assertEqual(rc, 1)
        self.assertIn("OwnerGone", out)

    def test_sa_but_gone_listed_fails(self):
        rc, out = self.run_on({"rows": [ROW_GONE, ROW_LOGIN]}, gone="SA")
        self.assertEqual(rc, 1)
        self.assertIn("OwnerGone", out)

    def test_wrong_gone_label_fails(self):
        rc, _ = self.run_on({"rows": [["OwnerGone", "NO LOGIN", "NONE", OTHER], ROW_LOGIN]})
        self.assertEqual(rc, 1)

    def test_missing_or_wrong_login_row_fails(self):
        for rows in ([ROW_GONE], [ROW_GONE, ["OwnerLogin", "lab_db_owner", "SQL_LOGIN", NOLOGIN]],
                     [ROW_GONE, ["OwnerLogin", "sa", "SQL_LOGIN", OTHER]]):
            rc, out = self.run_on({"rows": rows})
            self.assertEqual(rc, 1, rows)
            self.assertIn("OwnerLogin", out)

    def test_negative_controls_fail_when_listed(self):
        for db in ("OwnerDisabled", "OwnerSnap", "OwnerSa", "DemoShop"):
            rc, out = self.run_on({"rows": [ROW_GONE, ROW_LOGIN, [db, "x", "SQL_LOGIN", OTHER]]})
            self.assertEqual(rc, 1, db)
            self.assertIn(db, out)

    def test_unexpected_database_fails_without_echoing_name(self):
        rc, out = self.run_on({"rows": [ROW_GONE, ROW_LOGIN, ["SecretDb", "x", "SQL_LOGIN", OTHER]]})
        self.assertEqual(rc, 1)
        self.assertIn("unexpected", out)
        self.assertNotIn("SecretDb", out)

    def test_duplicate_row_fails(self):
        rc, out = self.run_on({"rows": [ROW_GONE, ROW_LOGIN, ROW_LOGIN]})
        self.assertEqual(rc, 1)
        self.assertIn("more than once", out)

    def test_error_fails(self):
        rc, out = self.run_on({"error": "permission denied"})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_bad_shapes_fail(self):
        for bad in (None, "x", {"rows": "x"}, {"rows": [["OwnerLogin", "lab_db_owner", "SQL_LOGIN"]]},
                    {"rows": [["OwnerLogin", "lab_db_owner", "SQL_LOGIN", 1]]}):
            rc, _ = self.run_on(bad)
            self.assertEqual(rc, 1, bad)

    def test_bad_gone_state_and_json_fail(self):
        self.assertEqual(self.run_on({"rows": [ROW_LOGIN]}, gone="OTHER")[0], 1)
        self.assertEqual(self.run_on({"rows": [ROW_LOGIN]}, gone="")[0], 1)
        self.assertEqual(self.run_on(None, raw="{not json")[0], 1)
        self.assertEqual(self.run_on(None, raw="[]")[0], 1)
        self.assertEqual(self.run_on(None, raw='{"results": {"server": []}}')[0], 1)

    def test_gate_labels_match_s33_sql(self):
        sql = next(c for c in SERVER_CHECKS if c["id"] == "S33")["sql"]
        for label in (OTHER, NOLOGIN, "NO LOGIN", "NONE"):
            self.assertIn("'" + label + "'", sql)
        self.assertEqual(aown.OTHER, OTHER)
        self.assertEqual(aown.NOLOGIN, NOLOGIN)


class SeedOwnerTests(unittest.TestCase):
    """The seed plants exactly the owners the gate expects, with no literal secrets."""

    def setUp(self):
        self.sql = read("lab", "seed-owner.sql")

    def test_owners_planted(self):
        s = self.sql
        self.assertIn("ALTER AUTHORIZATION ON DATABASE::OwnerLogin TO lab_db_owner;", s)
        self.assertIn("ALTER AUTHORIZATION ON DATABASE::OwnerDisabled TO lab_db_owner_off;", s)
        self.assertIn("ALTER LOGIN lab_db_owner_off DISABLE;", s)
        self.assertIn("N'ALTER AUTHORIZATION ON DATABASE::OwnerSa TO ' + QUOTENAME(@sa)", s)
        self.assertIn("SUSER_SNAME(0x01)", s)  # sa by SID, so a renamed sa still works
        self.assertIn("AS SNAPSHOT OF OwnerLogin", s)
        self.assertNotIn("lab_db_owner_off ENABLE", s)

    def test_snapshot_made_by_non_sa_owner_and_grant_revoked(self):
        s = self.sql
        ex = s.index("EXECUTE AS LOGIN = 'lab_db_owner';")
        self.assertLess(s.index("GRANT CREATE ANY DATABASE TO lab_db_owner;"), ex)
        self.assertLess(ex, s.index("AS SNAPSHOT OF OwnerLogin"))
        self.assertLess(s.index("AS SNAPSHOT OF OwnerLogin"), s.index("REVERT;"))
        self.assertLess(s.index("REVERT;"), s.index("REVOKE CREATE ANY DATABASE FROM lab_db_owner;"))
        self.assertIn("THROW 50035", s)

    def test_gone_owner_via_15174_then_detach_attach(self):
        s = self.sql
        order = [s.index("ALTER AUTHORIZATION ON DATABASE::OwnerGone TO lab_gone_owner;"),
                 s.index("IF ERROR_NUMBER() = 15174"),
                 s.index("THROW 50030"),
                 s.index("EXEC sp_detach_db @dbname = N'OwnerGone';"),
                 s.index("DROP LOGIN lab_gone_owner;\nGO"),
                 s.index("FOR ATTACH;"),
                 s.index("THROW 50036")]
        self.assertEqual(order, sorted(order))

    def test_runs_once_and_fails_loudly(self):
        s = self.sql
        self.assertLess(s.index("THROW 50029"), s.index("CREATE LOGIN lab_db_owner"))
        for n in range(50029, 50037):
            self.assertIn(f"THROW {n},", s)

    def test_no_literal_passwords(self):
        # Every PASSWORD is a random @pw spliced in with QUOTENAME, never a literal.
        hits = list(re.finditer(r"PASSWORD\s*=\s*(.{0,20})", self.sql))
        self.assertEqual(len(hits), 3)
        for m in hits:
            self.assertTrue(m.group(1).startswith("' + QUOTENAME(@pw"), m.group(0))
        self.assertEqual(self.sql.count("CONVERT(nvarchar(36), NEWID()) + N'-'"), 3)
        code = re.sub(r"--[^\n]*", "", self.sql)  # comments may name it
        self.assertNotIn("sp_executesql", code)  # Msg 17750 on BIN2 servers

    def test_wired_into_lab(self):
        sh = read("lab", "run-lab.sh")
        self.assertLess(sh.index('as_sa "$HERE/seed-owner.sql"'), sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        state = sh.index("ok: OwnerGone owner after attach")
        self.assertIn("SUSER_SNAME(owner_sid) IS NULL THEN 'NOLOGIN'", sh[:state])
        self.assertIn("owner_sid = 0x01 THEN 'SA'", sh[:state])
        self.assertIn('case "$GONE" in NOLOGIN|SA)', sh[:state])
        self.assertLess(state, sh.index('python3 "$HERE/assert-owner.py" "$OUT/results.json" "$GONE"'))


if __name__ == "__main__":
    unittest.main()
