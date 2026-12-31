"""S49: enabled SQL Agent proxies for CmdExec, PowerShell or ActiveScripting granted to non-sysadmins.

Offline proof only. The relational tests run a mechanically adapted copy of the shipped query in
SQLite (T-SQL-only spellings swapped one for one, each swap counted) against fake msdb proxy
tables and server/msdb principals. They prove the row filter (sysadmin role and sysadmin logins
excluded; disabled, grantee-less and other-subsystem proxies not listed), the labels and the
fail-closed unknown row, not SQL Server execution. Lab proof 23 runs it on a real container.
"""
import json
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kit_docs import kit_docs
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S49 = next(c for c in SERVER_CHECKS if c["id"] == "S49")
GRANTED = {
    "sysproxies": {"proxy_id", "name", "credential_id", "enabled"},
    "sysproxysubsystem": {"proxy_id", "subsystem_id"},
    "sysproxylogin": {"proxy_id", "sid", "flags"},
}
ALIAS = {"p": "sysproxies", "ps": "sysproxysubsystem", "pl": "sysproxylogin"}
WIN = ("recorded proxy grant not excluded as the sysadmin role or a direct sysadmin member; effective "
       "rights, Agent role membership and job-step execution are not checked")
LINUX = ("Linux: these Agent subsystems are not supported here, so no job step can use this proxy "
         "on this server")
UNKNOWN = ["(proxies)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown",
           "unknown: this login lacks VIEW ANY DEFINITION, so logins, roles and credentials are hidden"]
WINVER = "Microsoft SQL Server 2022 (RTM) - 16.0 ... on Windows Server 2022 Datacenter"
LINVER = "Microsoft SQL Server 2022 (RTM-CU28) - 16.0 ... on Linux (Ubuntu 22.04.5 LTS)"


def grant_code():
    with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
        return "\n".join(line.split("--", 1)[0] for line in f.read().splitlines())


def to_sqlite(sql):
    """One-for-one swaps of T-SQL-only spellings; every swap must hit exactly as often as expected."""
    swaps = [
        (r"msdb\.dbo\.", "", 6),
        (r"msdb\.sys\.database_principals", "msdb_database_principals", 1),
        (r"\bsys\.(server_principals|credentials|server_role_members)\b", r"\1", 4),
        (r"CONVERT\(varchar\(200\), pl\.sid, 1\)", "HEXSID(pl.sid)", 1),
        (r"(?<![A-Za-z0-9_])N'", "'", None),
        (r"@@VERSION", ":version", 1),
    ]
    for pat, rep, n in swaps:
        sql, hits = re.subn(pat, rep, sql)
        if n is not None:
            assert hits == n, (pat, hits)
    return sql


def _concat(*args):
    return "".join("" if a is None else str(a) for a in args)


def _stuff(s, start, length, rep):
    if s is None:
        return None
    if start < 1 or start > len(s):
        return None   # T-SQL STUFF returns NULL when start is beyond the string
    return s[:start - 1] + rep + s[start - 1 + length:]


class Db:
    """Fake server: logins/roles, msdb roles, credentials and the three msdb proxy tables."""

    def __init__(self, case, perms=("VIEW ANY DEFINITION",)):
        self.db = sqlite3.connect(":memory:")
        case.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE sysproxies (proxy_id int, name text, credential_id int, enabled int,"
            " description text, user_sid blob);"
            "CREATE TABLE sysproxysubsystem (subsystem_id int, proxy_id int);"
            "CREATE TABLE sysproxylogin (proxy_id int, sid blob, flags int);"
            "CREATE TABLE server_principals (principal_id int, name text, sid blob, type text);"
            "CREATE TABLE server_role_members (role_principal_id int, member_principal_id int);"
            "CREATE TABLE msdb_database_principals (principal_id int, name text, sid blob, type text);"
            "CREATE TABLE credentials (credential_id int, name text, credential_identity text);")
        held = set(perms)
        self.db.create_function("HAS_PERMS_BY_NAME", 3, lambda a, b, p: 1 if p in held else 0)
        self.db.create_function("CONCAT", -1, _concat)
        self.db.create_function("STUFF", 4, _stuff)
        self.db.create_function("HEXSID", 1, lambda b: "0x" + bytes(b).hex().upper())
        # Built-in server principals: sysadmin role (3), sa login (1), public role (2).
        self.server(3, "sysadmin", b"\x03", "R")
        self.server(2, "public", b"\x02", "R")
        self.server(1, "sa", b"\x01", "S")
        self.member(3, 1)
        self.db.execute("INSERT INTO msdb_database_principals VALUES (0, 'public', ?, 'R')", (b"\x00",))
        self.db.execute("INSERT INTO credentials VALUES (65536, 'cred', 'DOMAIN\\svc_jobs')")

    def server(self, pid, name, sid, typ="S"):
        self.db.execute("INSERT INTO server_principals VALUES (?,?,?,?)", (pid, name, sid, typ))

    def member(self, role, member):
        self.db.execute("INSERT INTO server_role_members VALUES (?,?)", (role, member))

    def msdb_role(self, pid, name, sid):
        self.db.execute("INSERT INTO msdb_database_principals VALUES (?,?,?, 'R')", (pid, name, sid))

    def proxy(self, pid, name, subs=(3,), enabled=1, cred=65536, grants=()):
        self.db.execute("INSERT INTO sysproxies VALUES (?,?,?,?, 'secret-free text', ?)",
                        (pid, name, cred, enabled, b"\x99"))
        for s in subs:
            self.db.execute("INSERT INTO sysproxysubsystem VALUES (?,?)", (s, pid))
        for sid, flags in grants:
            self.db.execute("INSERT INTO sysproxylogin VALUES (?,?,?)", (pid, sid, flags))

    def run(self, version=WINVER):
        rows = self.db.execute(to_sqlite(S49["sql"]), {"version": version}).fetchall()
        return [[str(x) for x in r] for r in rows]


def row(proxy, pid, subs, grantee, gtype, sid, cred="cred", ident="DOMAIN\\svc_jobs", note=WIN):
    return [proxy, str(pid), subs, grantee, gtype, "0x" + sid.hex().upper(), cred, ident, note]


class S49ShapeTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S49["sql"])
        self.assertEqual(S49["severity"], "medium")
        self.assertEqual(S49["area"], "Security")
        self.assertIn(S49["area"], AREA_RANK)
        self.assertEqual(S49["cols"], ["proxy", "proxy_id", "subsystems", "grantee", "grantee_type",
                                       "grantee_sid", "credential", "credential_identity", "note"])
        self.assertEqual(S49["unjudged"], {"col": "proxy_id", "value": "unknown",
                                           "error": S49["unjudged"]["error"]})
        self.assertTrue(S49["unjudged"]["error"].startswith("not judged:"))
        self.assertNotIn("S49", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))

    def test_reads_only_granted_proxy_columns(self):
        sql = S49["sql"]
        self.assertEqual(set(re.findall(r"\bmsdb\.dbo\.(\w+)", sql)), set(GRANTED))
        for alias, col in re.findall(r"\b(p|ps|pl)\.(\w+)", sql):
            self.assertIn(col, GRANTED[ALIAS[alias]], f"{alias}.{col}")
        for bad in ("description", "user_sid", "secret", "password", "credential_date_created",
                    "sysjobsteps", "sysproxies p, ", "command"):
            self.assertNotIn(bad, sql)
        self.assertNotRegex(sql, r"SELECT\s+\*|COUNT\(\s*\*\s*\)|\w\.\*")

    def test_grant_script_matches_columns_read(self):
        code = grant_code()
        for table, cols in GRANTED.items():
            m = re.search(rf"GRANT SELECT \(([^)]*)\) ON dbo\.{table} TO hc_reader", code)
            self.assertIsNotNone(m, table)
            assert m is not None
            self.assertEqual({x.strip() for x in m.group(1).split(",")}, cols, table)
        for role in ("sqlagentreaderrole", "sqlagentuserrole", "sqlagentoperatorrole", "sysjobsteps",
                     "alter any credential"):
            self.assertNotIn(role, code.lower())

    def test_subsystem_ids_are_microsofts(self):
        # sp_grant_proxy_to_subsystem: 2 ActiveX Script, 3 Operating System (CmdExec), 12 PowerShell.
        sql = S49["sql"]
        self.assertIn("ps.subsystem_id = 3) THEN ', CmdExec'", sql)
        self.assertIn("ps.subsystem_id = 12) THEN ', PowerShell'", sql)
        self.assertIn("ps.subsystem_id = 2) THEN ', ActiveScripting'", sql)
        self.assertIn("ps.subsystem_id IN (2, 3, 12)", sql)


class S49RowTests(unittest.TestCase):
    def test_login_and_msdb_role_listed(self):
        t = Db(self)
        t.server(300, "app_user", b"\x30")
        t.msdb_role(16400, "etl_role", b"\x41")
        t.proxy(1, "OsProxy", subs=(3, 12), grants=[(b"\x30", 0), (b"\x41", 2)])
        self.assertEqual(t.run(), [row("OsProxy", 1, "CmdExec, PowerShell", "app_user", "login", b"\x30"),
                                   row("OsProxy", 1, "CmdExec, PowerShell", "etl_role", "msdb role", b"\x41")])

    def test_msdb_public_and_non_sysadmin_server_role_listed(self):
        t = Db(self)
        t.server(10, "processadmin", b"\x0a", "R")
        t.proxy(1, "P", subs=(2,), grants=[(b"\x00", 2), (b"\x0a", 1)])
        self.assertEqual(t.run(), [row("P", 1, "ActiveScripting", "processadmin", "server role", b"\x0a"),
                                   row("P", 1, "ActiveScripting", "public", "msdb role", b"\x00")])

    def test_all_three_subsystems_in_fixed_order(self):
        t = Db(self)
        t.server(300, "u", b"\x30")
        t.proxy(1, "P", subs=(12, 2, 3, 11), grants=[(b"\x30", 0)])
        self.assertEqual(t.run()[0][2], "CmdExec, PowerShell, ActiveScripting")

    def test_sysadmin_grants_not_listed(self):
        t = Db(self)
        t.server(300, "dba", b"\x30")
        t.member(3, 300)                       # dba is a direct sysadmin member
        t.proxy(1, "P", grants=[(b"\x03", 1), (b"\x01", 0), (b"\x30", 0)])
        self.assertEqual(t.run(), [])

    def test_nested_role_sysadmin_still_listed_with_neutral_note(self):
        # ops -> nested_admins (user-defined server role) -> sysadmin: effectively sysadmin, but
        # only direct membership is resolved, so the row stays and the note claims nothing more.
        t = Db(self)
        t.server(300, "ops", b"\x30")
        t.server(400, "nested_admins", b"\x40", "R")
        t.member(400, 300)
        t.member(3, 400)
        t.proxy(1, "P", grants=[(b"\x30", 0)])
        rows = t.run()
        self.assertEqual(rows, [row("P", 1, "CmdExec", "ops", "login", b"\x30")])
        self.assertNotIn("not sysadmin", rows[0][8].replace("not excluded as the sysadmin role", ""))

    def test_member_of_other_role_still_listed(self):
        t = Db(self)
        t.server(300, "ops", b"\x30")
        t.server(10, "serveradmin", b"\x0a", "R")
        t.member(10, 300)
        t.proxy(1, "P", grants=[(b"\x30", 0)])
        self.assertEqual(t.run(), [row("P", 1, "CmdExec", "ops", "login", b"\x30")])

    def test_controls_not_listed(self):
        t = Db(self)
        t.server(300, "u", b"\x30")
        t.proxy(1, "NoGrant")                                        # no grantee
        t.proxy(2, "Off", enabled=0, grants=[(b"\x30", 0)])          # disabled
        t.proxy(3, "Snap", subs=(4,), grants=[(b"\x30", 0)])         # Snapshot only
        t.proxy(4, "Ssis", subs=(11,), grants=[(b"\x30", 0)])        # SSIS only
        t.proxy(5, "NoSubsystem", subs=(), grants=[(b"\x30", 0)])    # no subsystem at all
        self.assertEqual(t.run(), [])
        self.assertEqual(Db(self).run(), [])

    def test_principal_without_match_and_hidden_credential(self):
        t = Db(self)
        t.proxy(7, "P", cred=99, grants=[(b"\xab\xcd", 0), (b"\x03", 2), (b"\x00", 7), (b"\xee", 1)])
        rows = t.run()
        nf, hid = "(principal not found)", ("(credential not visible)", "(not visible)")
        # A dropped login: still listed (sysproxylogin keeps the row), SID in grantee_sid.
        self.assertIn(row("P", 7, "CmdExec", nf, "login", b"\xab\xcd", *hid), rows)
        # flags 2 must match an msdb role, never a server principal with the same sid.
        self.assertIn(row("P", 7, "CmdExec", nf, "msdb role", b"\x03", *hid), rows)
        # Undocumented flags value: shown, never silently dropped.
        self.assertIn(row("P", 7, "CmdExec", nf, "unknown flags 7", b"\x00", *hid), rows)
        # An unresolved flags 1 sid is kept: only a resolved sysadmin role is excluded.
        self.assertIn(row("P", 7, "CmdExec", nf, "server role", b"\xee", *hid), rows)
        self.assertEqual(len(rows), 4)

    def test_login_named_like_a_fallback_label_keeps_its_own_sid(self):
        t = Db(self)
        t.server(300, "(principal not found)", b"\x30")
        t.proxy(1, "P", grants=[(b"\x30", 0), (b"\x31", 0)])
        rows = t.run()
        self.assertEqual([r[3] for r in rows], ["(principal not found)"] * 2)
        self.assertEqual(sorted(r[5] for r in rows), ["0x30", "0x31"])

    def test_linux_note(self):
        t = Db(self)
        t.server(300, "u", b"\x30")
        t.proxy(1, "P", grants=[(b"\x30", 0)])
        self.assertEqual(t.run(LINVER), [row("P", 1, "CmdExec", "u", "login", b"\x30", note=LINUX)])

    def test_sorted_by_proxy_then_grantee(self):
        t = Db(self)
        t.server(300, "zed", b"\x30")
        t.server(301, "amy", b"\x31")
        t.proxy(2, "B", grants=[(b"\x30", 0)])
        t.proxy(1, "A", grants=[(b"\x30", 0), (b"\x31", 0)])
        self.assertEqual([(r[0], r[3]) for r in t.run()], [("A", "amy"), ("A", "zed"), ("B", "zed")])

    def test_not_visible_is_unknown(self):
        t = Db(self, perms=())
        self.assertEqual(t.run(), [UNKNOWN])
        t.server(300, "u", b"\x30")
        t.proxy(1, "P", grants=[(b"\x30", 0)])
        self.assertEqual(t.run(), [UNKNOWN, row("P", 1, "CmdExec", "u", "login", b"\x30")])


class S49TextTests(unittest.TestCase):
    @staticmethod
    def norm(s):
        return re.sub(r"\s+", " ", s)

    def test_fix_conservative_and_ordered(self):
        fix = S49["fix"]
        for phrase in ("Do not delete or disable the proxy at once", "msdb.dbo.sysjobsteps.proxy_id",
                       "agree with their owners", "cut it down to the least", "in an agreed window",
                       "sp_revoke_login_from_proxy", "jobs owned by a removed login that use this proxy then fail",
                       "move those steps first", "public above all", "sp_revoke_proxy_from_subsystem",
                       "Never put the credential secret", "does not test the credential",
                       "Windows group or a nested server role is still listed", "Agent role membership in msdb",
                       "match it by grantee_sid"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("Do not delete"), fix.index("First list the job steps"))
        self.assertLess(fix.index("First list the job steps"), fix.index("in an agreed window"))
        self.assertLess(fix.index("in an agreed window"), fix.index("sp_revoke_login_from_proxy"))
        for bad in ("sp_delete_proxy", "DROP CREDENTIAL", "DROP LOGIN", "sp_update_proxy", "@enabled = 0"):
            self.assertNotIn(bad, fix)

    def test_impact(self):
        text = IMPACT["S49"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for word in ("msdb records", "not excluded as sysadmin-role or direct-member grants",
                     "effective privileges and job-step execution capability are not established"):
            self.assertIn(word, text)
        # Metadata only: true for Linux, nested-role sysadmin and unresolved-principal rows too.
        for bad in ("non-sysadmin", "not sysadmin", "can run", "will run", "may run", "may be able"):
            self.assertNotIn(bad, text)

    def test_notes_claim_no_effective_rights(self):
        for note in (s for s in re.findall(r"THEN '([^']*)'|ELSE '([^']*)' END", S49["sql"])
                     for s in s if s and ("Linux" in s or "recorded" in s)):
            for bad in ("non-sysadmin", "not sysadmin", "may run", "can run"):
                self.assertNotIn(bad, note)
        self.assertIn(WIN, S49["sql"])
        self.assertIn(LINUX, S49["sql"])

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S49"], ["proxy_id", "grantee_type", "grantee_sid"])
        self.assertNotIn("S49", CAPPED)

    def test_compare(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S49"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 10:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S49")
        a = row("P", 1, "CmdExec", "u", "login", b"\x30")
        self.assertEqual(st(res([a]), res([])), ["fixed"])
        self.assertEqual(st(res([]), res([a])), ["new"])
        # Renamed proxy or principal, other subsystems, credential or note: changed.
        for i, v in ((0, "Renamed"), (2, "CmdExec, PowerShell"), (3, "u_renamed"), (6, "cred2"), (7, "other"),
                     (8, LINUX)):
            b = list(a)
            b[i] = v
            self.assertEqual(st(res([a]), res([b])), ["changed"], i)
        # Same name, another SID (login dropped and recreated): fixed plus new.
        c = list(a)
        c[5] = "0x31"
        self.assertEqual(st(res([a]), res([c])), ["fixed", "new"])
        # Two unresolved principals share the display label but never the key.
        n1 = row("P", 1, "CmdExec", "(principal not found)", "login", b"\x30")
        n2 = row("P", 1, "CmdExec", "(principal not found)", "login", b"\x31")
        self.assertEqual(st(res([n1]), res([n2])), ["fixed", "new"])
        # A login and an msdb role of the same name are different rows.
        d = list(a)
        d[4] = "msdb role"
        self.assertEqual(st(res([a]), res([a, d])), ["new", "unchanged"])
        self.assertEqual(st(res([a]), res([UNKNOWN])), ["unknown"])
        self.assertEqual(st(res([UNKNOWN]), res([a])), ["unknown"])

    def test_runner_stores_unknown_as_error(self):
        class FakeConn:
            def __init__(self, rows):
                self.out = "".join(SEP.join(r) + "\n" for r in rows)

            def query(self, sql, db):
                return 0, self.out, ""
        a = row("P", 1, "CmdExec", "unknown", "login", b"\x30")   # a login literally named 'unknown'
        self.assertEqual(run_check(FakeConn([UNKNOWN]), S49, "master"), {"error": S49["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([a, UNKNOWN]), S49, "master"), {"error": S49["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([a]), S49, "master"), {"rows": [a]})

    def test_readme(self):
        readme = self.norm(kit_docs())
        self.assertIn("| S49 |", readme)
        for phrase in ("S49 (medium) reads", "column-level `SELECT`", "never `description` or `user_sid`",
                       "Lab proof 23", "not judged", "no secret", "Linux", "offline tests only",
                       "direct members", "nested server role", "`SQLAgentUserRole`", "`grantee_sid`",
                       "both directions"):
            self.assertIn(phrase, readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)

    def test_sample_has_real_s49_result(self):
        # Lab run 2026-12-05: LabProxyCmd's two grants (msdb role, login) listed; controls not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s49 = json.load(f)["results"]["server"]["S49"]
        self.assertNotIn("error", s49)
        self.assertEqual(sorted((r[0], r[3]) for r in s49["rows"]),
                         [("LabProxyCmd", "lab_s49_role"), ("LabProxyCmd", "lab_s49_user")])

    def test_seed_does_not_widen_reader(self):
        with open(os.path.join(ROOT, "lab", "seed-proxies.sql"), encoding="utf-8") as f:
            sql = f.read()
        self.assertNotRegex(sql, r"(?m)^\s*GRANT ")
        self.assertNotIn("hc_reader", sql)


if __name__ == "__main__":
    unittest.main()
