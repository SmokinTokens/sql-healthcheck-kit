"""S42: server permissions granted to the public server role beyond Microsoft's defaults.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake
sys.server_permissions, sys.server_principals and sys.endpoints tables (attached as schema
"sys"). This proves the row filter (defaults left out, DENY ignored, grant option listed), the
securable names and the fail-closed unknown row, not SQL Server execution. Lab proof 19
checks a planted GRANT VIEW SERVER STATE TO public on a real container.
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
from sqlhc.checks import DB_CHECKS, PRIV_PROBE, SERVER_CHECKS, TOO_POWERFUL  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import guard  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S42 = next(c for c in SERVER_CHECKS if c["id"] == "S42")
NOTE = "granted to public; every login is a member of public"
NOTE_W = "granted to public WITH GRANT OPTION; every login is a member of public"
UNKNOWN = ["unknown", "unknown", "unknown", "unknown", "(public role)",
           "unknown: the public server role is not visible in sys.server_principals"]
CLASS = {100: "SERVER", 101: "SERVER_PRINCIPAL", 105: "ENDPOINT", 108: "AVAILABILITY GROUP"}
STATE = {"G": "GRANT", "W": "GRANT_WITH_GRANT_OPTION", "D": "DENY"}
# Microsoft's defaults on public: VIEW ANY DATABASE on the server, CONNECT on endpoints 2-5.
DEFAULTS = [(100, 0, "VIEW ANY DATABASE", "G")] + [(105, e, "CONNECT", "G") for e in (2, 3, 4, 5)]


def run(perms=(), public=True, public_id=2, endpoints=None, principals=None):
    """perms: (class, major_id, permission_name, state[, grantee]) rows; grantee defaults to public."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.server_permissions (class INTEGER, class_desc TEXT, major_id INTEGER, "
                    "minor_id INTEGER, grantee_principal_id INTEGER, grantor_principal_id INTEGER, type TEXT, "
                    "permission_name TEXT, state TEXT, state_desc TEXT)")
        con.execute("CREATE TABLE sys.server_principals (principal_id INTEGER, name TEXT, type TEXT)")
        con.execute("CREATE TABLE sys.endpoints (endpoint_id INTEGER, name TEXT)")
        prin = [(1, "sa", "S"), (3, "sysadmin", "R"), (300, "app_login", "S")]
        if public:
            prin.append((public_id, "public", "R"))
        prin += list(principals or [])
        con.executemany("INSERT INTO sys.server_principals VALUES (?, ?, ?)", prin)
        eps = endpoints if endpoints is not None else [
            (1, "Dedicated Admin Connection"), (2, "TSQL Local Machine"), (3, "TSQL Named Pipes"),
            (4, "TSQL Default TCP"), (5, "TSQL Default VIA"), (65536, "Mirroring")]
        con.executemany("INSERT INTO sys.endpoints VALUES (?, ?)", eps)
        for row in perms:
            cls, major, name, state = row[:4]
            grantee = row[4] if len(row) > 4 else public_id
            con.execute("INSERT INTO sys.server_permissions VALUES (?, ?, ?, 0, ?, 1, 'XX', ?, ?, ?)",
                        (cls, CLASS[cls], major, grantee, name, state, STATE[state]))
        return [[str(v) for v in r] for r in con.execute(S42["sql"]).fetchall()]


class S42CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S42["sql"])
        self.assertEqual(S42["severity"], "medium")
        self.assertEqual(S42["area"], "Security")
        self.assertIn(S42["area"], AREA_RANK)
        self.assertEqual(S42["cols"], ["permission", "state", "class", "securable_id", "securable", "note"])
        self.assertEqual(S42["unjudged"]["col"], "state")
        self.assertEqual(S42["unjudged"]["value"], "unknown")
        self.assertNotIn("S42", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))

    def test_defaults_only_is_clean(self):
        self.assertEqual(run(DEFAULTS), [])
        self.assertEqual(run([]), [])

    def test_extra_server_grant_listed(self):
        rows = run(DEFAULTS + [(100, 0, "VIEW SERVER STATE", "G")])
        self.assertEqual(rows, [["VIEW SERVER STATE", "GRANT", "SERVER", "0", "(server)", NOTE]])

    def test_grant_option_listed_even_on_a_default(self):
        perms = [(100, 0, "VIEW ANY DATABASE", "W")] + DEFAULTS[1:] + [(105, 4, "CONNECT", "W")]
        rows = run(perms)
        self.assertEqual(rows, [
            ["CONNECT", "GRANT_WITH_GRANT_OPTION", "ENDPOINT", "4", "TSQL Default TCP", NOTE_W],
            ["VIEW ANY DATABASE", "GRANT_WITH_GRANT_OPTION", "SERVER", "0", "(server)", NOTE_W]])

    def test_deny_not_listed(self):
        self.assertEqual(run(DEFAULTS + [(100, 0, "VIEW SERVER STATE", "D"), (100, 0, "ALTER TRACE", "D")]), [])

    def test_connect_on_non_default_endpoint_listed(self):
        rows = run(DEFAULTS + [(105, 65536, "CONNECT", "G"), (105, 1, "CONNECT", "G")])
        self.assertEqual(rows, [["CONNECT", "GRANT", "ENDPOINT", "1", "Dedicated Admin Connection", NOTE],
                                ["CONNECT", "GRANT", "ENDPOINT", "65536", "Mirroring", NOTE]])

    def test_unnamed_endpoint_and_principal(self):
        rows = run(DEFAULTS + [(105, 70000, "CONNECT", "G"), (101, 999, "IMPERSONATE", "G"),
                               (101, 300, "IMPERSONATE", "G")])
        self.assertEqual(rows, [["CONNECT", "GRANT", "ENDPOINT", "70000", "(name not visible)", NOTE],
                                ["IMPERSONATE", "GRANT", "SERVER_PRINCIPAL", "300", "app_login", NOTE],
                                ["IMPERSONATE", "GRANT", "SERVER_PRINCIPAL", "999", "(name not visible)", NOTE]])

    def test_other_class(self):
        rows = run([(108, 65537, "CONNECT", "G")])
        self.assertEqual(rows, [["CONNECT", "GRANT", "AVAILABILITY GROUP", "65537", "(name not read)", NOTE]])

    def test_other_grantees_not_listed(self):
        self.assertEqual(run([(100, 0, "CONTROL SERVER", "G", 300), (100, 0, "ALTER TRACE", "W", 3)]), [])

    def test_user_principal_named_public_ignored(self):
        # Only the role (type R) counts; a principal_id lookup by name alone could be fooled.
        rows = run([(100, 0, "ALTER TRACE", "G", 400)], principals=[(400, "public", "S")])
        self.assertEqual(rows, [])

    def test_public_not_visible_is_unknown(self):
        self.assertEqual(run([], public=False), [UNKNOWN])
        self.assertEqual(run([(100, 0, "VIEW SERVER STATE", "G")], public=False), [UNKNOWN])

    def test_public_id_not_assumed(self):
        rows = run([(100, 0, "ALTER TRACE", "G")], public_id=77)
        self.assertEqual(rows, [["ALTER TRACE", "GRANT", "SERVER", "0", "(server)", NOTE]])

    def test_sorted(self):
        rows = run([(100, 0, "VIEW SERVER STATE", "G"), (100, 0, "ALTER TRACE", "G"),
                    (100, 0, "CONNECT ANY DATABASE", "G")])
        self.assertEqual([r[0] for r in rows], ["ALTER TRACE", "CONNECT ANY DATABASE", "VIEW SERVER STATE"])


class S42TextTests(unittest.TestCase):
    @staticmethod
    def norm(s):
        return re.sub(r"\s+", " ", s)

    def test_fix_conservative_and_ordered(self):
        fix = S42["fix"]
        for phrase in ("Do not revoke at once", "every login is a member of public",
                       "record the current rows", "user-defined server role",
                       "agreed window", "CASCADE also removes", "leave its default",
                       "does not list DENY rows", "keep the plain GRANT",
                       "removing only the grant option", "a DENY to a login still wins"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("Do not revoke at once"), fix.index("record the current rows"))
        self.assertLess(fix.index("record the current rows"), fix.index("then revoke it from public"))
        self.assertNotIn("REVOKE CONNECT", fix)
        # A default held WITH GRANT OPTION: only the grant option is reviewed, never the base grant.
        d = fix.index("For a default")
        self.assertLess(fix.index("keep the plain GRANT", d), fix.index("only the grant option", d))
        self.assertNotIn("then revoke it from public", fix[d:])

    def test_impact(self):
        text = IMPACT["S42"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for word in ("granted to the public role", "every login", "without a DENY"):
            self.assertIn(word, text)
        # The unknown branch is a check error, so IMPACT never has to describe it.
        self.assertNotIn("could not be read", text)

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S42"], ["permission", "class", "securable_id"])
        self.assertNotIn("S42", CAPPED)

    def test_compare(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S42"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 10:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S42")
        g = ["VIEW SERVER STATE", "GRANT", "SERVER", "0", "(server)", NOTE]
        w = ["VIEW SERVER STATE", "GRANT_WITH_GRANT_OPTION", "SERVER", "0", "(server)", NOTE_W]
        self.assertEqual(st(res([g]), res([w])), ["changed"])
        self.assertEqual(st(res([g]), res([])), ["fixed"])
        self.assertEqual(st(res([]), res([g])), ["new"])
        # Visibility lost or regained: unknown, never fixed or new.
        self.assertEqual(st(res([g]), res([UNKNOWN])), ["unknown"])
        self.assertEqual(st(res([UNKNOWN]), res([g])), ["unknown"])
        # Two principals that both show the fallback name stay apart (keyed by numeric id).
        a = ["IMPERSONATE", "GRANT", "SERVER_PRINCIPAL", "301", "(name not visible)", NOTE]
        b = ["IMPERSONATE", "GRANT", "SERVER_PRINCIPAL", "999", "(name not visible)", NOTE]
        self.assertEqual(st(res([a]), res([b])), ["fixed", "new"])
        # A rename of the same principal is changed, not fixed plus new.
        c = ["IMPERSONATE", "GRANT", "SERVER_PRINCIPAL", "301", "app_login", NOTE]
        self.assertEqual(st(res([a]), res([c])), ["changed"])

    def test_runner_stores_unknown_as_error(self):
        from sqlhc.runner import SEP, run_check

        class FakeConn:
            def __init__(self, rows):
                self.out = "".join(SEP.join(r) + "\n" for r in rows)

            def query(self, sql, db):
                return 0, self.out, ""
        self.assertEqual(run_check(FakeConn([UNKNOWN]), S42, "master"), {"error": S42["unjudged"]["error"]})
        g = ["VIEW SERVER STATE", "GRANT", "SERVER", "0", "(server)", NOTE]
        self.assertEqual(run_check(FakeConn([g]), S42, "master"), {"rows": [g]})

    def test_readme(self):
        readme = self.norm(kit_docs())
        self.assertIn("| S42 |", readme)
        for phrase in ("S42 reads", "endpoint_id` 2 to 5", "`DENY` rows restrict access and are not listed",
                       "Lab proof 19", "the reader's privilege guard still passes",
                       "a `DENY` to a login still wins", "stored as a check error",
                       "reviews removing only the grant option"):
            self.assertIn(phrase, readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)

    def test_seed_grant_does_not_trip_reader_guard(self):
        # The lab seed grants VIEW SERVER STATE to public; the reader already holds it and the
        # guard does not refuse it, so the reader's run still passes its own privilege probe.
        i = PRIV_PROBE["cols"].index("view_server_state")
        self.assertIn("VIEW SERVER STATE", PRIV_PROBE["sql"])
        self.assertNotIn(PRIV_PROBE["cols"][i], TOO_POWERFUL)
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertIn("GRANT VIEW SERVER STATE TO hc_reader;", f.read())


    def test_sample_has_real_s42_result(self):
        # Lab run 2026-12-05: only the planted GRANT VIEW SERVER STATE TO public is listed.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s42 = sample["results"]["server"]["S42"]
        self.assertNotIn("error", s42)
        self.assertEqual([r[0] for r in s42["rows"]], ["VIEW SERVER STATE"])

if __name__ == "__main__":
    unittest.main()
