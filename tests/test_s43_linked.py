"""S43: linked servers whose catch-all login mapping uses one fixed remote login.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.servers
and sys.linked_logins tables (attached as schema "sys"), with SERVERPROPERTY and
HAS_PERMS_BY_NAME as Python functions. This proves the row filter (catch-all fixed mapping
listed; self-credential, per-login, no-remote-login, non-linked and local rows not), the
rpc/data access labels and the fail-closed unknown row, not SQL Server execution. Lab proof 20
checks a planted loopback linked server on a real container.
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
from sqlhc.checks import DB_CHECKS, PRIV_PROBE, SERVER_CHECKS, TOO_POWERFUL  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import guard  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S43 = next(c for c in SERVER_CHECKS if c["id"] == "S43")
NOTE = "catch-all mapping: logins without their own mapping use this remote login for the link"
UNKNOWN = ["(linked servers)", "unknown", "unknown", "unknown", "unknown",
           "unknown: this login lacks VIEW ANY DEFINITION, or VIEW SERVER SECURITY STATE on SQL Server 2022+"]


def run(servers=(), logins=(), perms=("VIEW ANY DEFINITION", "VIEW SERVER SECURITY STATE"), major=16):
    """servers: (server_id, name, is_linked, rpc_out, data_access);
    logins: (server_id, local_principal_id, uses_self_credential, remote_name)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.servers (server_id INTEGER, name TEXT, is_linked INTEGER, "
                    "is_rpc_out_enabled INTEGER, is_data_access_enabled INTEGER)")
        con.execute("CREATE TABLE sys.linked_logins (server_id INTEGER, local_principal_id INTEGER, "
                    "uses_self_credential INTEGER, remote_name TEXT)")
        con.execute("INSERT INTO sys.servers VALUES (0, 'LOCAL', 0, 1, 0)")
        con.executemany("INSERT INTO sys.servers VALUES (?, ?, ?, ?, ?)", servers)
        con.executemany("INSERT INTO sys.linked_logins VALUES (?, ?, ?, ?)", logins)
        con.create_function("SERVERPROPERTY", 1, lambda p: str(major) if p == "ProductMajorVersion" and major else None)
        held = set(perms)
        con.create_function("HAS_PERMS_BY_NAME", 3, lambda a, b, p: 1 if p in held else 0)
        con.create_function("CONCAT", 2, lambda a, b: ("" if a is None else str(a)) + ("" if b is None else str(b)))
        return [[str(v) for v in r] for r in con.execute(S43["sql"]).fetchall()]


FIXED = [(5, "LinkA", 1, 1, 1)]
FIXED_LOGIN = [(5, 0, 0, "app_remote")]


class S43CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S43["sql"])
        self.assertEqual(S43["severity"], "medium")
        self.assertEqual(S43["area"], "Security")
        self.assertIn(S43["area"], AREA_RANK)
        self.assertEqual(S43["cols"], ["linked_server", "server_id", "remote_login", "rpc_out", "data_access", "note"])
        self.assertEqual(S43["unjudged"]["col"], "server_id")
        self.assertEqual(S43["unjudged"]["value"], "unknown")
        self.assertNotIn("S43", [c["id"] for c in DB_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))

    def test_never_reads_password(self):
        sql = S43["sql"].lower()
        for word in ("password", "pwd", "provider_string", "credential_id"):
            self.assertNotIn(word, sql)

    def test_catch_all_fixed_listed(self):
        self.assertEqual(run(FIXED, FIXED_LOGIN), [["LinkA", "5", "app_remote", "on", "on", NOTE]])

    def test_rpc_and_data_access_labels(self):
        rows = run([(5, "LinkA", 1, 0, 0), (6, "LinkB", 1, 1, 0)],
                   [(5, 0, 0, "r1"), (6, 0, 0, "r2")])
        self.assertEqual(rows, [["LinkA", "5", "r1", "off", "off", NOTE], ["LinkB", "6", "r2", "on", "off", NOTE]])

    def test_controls_not_listed(self):
        servers = [(5, "Self", 1, 1, 1), (6, "PerLogin", 1, 1, 1), (7, "NoRemote", 1, 1, 1),
                   (8, "OldRemote", 0, 1, 1), (9, "NoCatchAll", 1, 1, 1)]
        logins = [(5, 0, 1, None),            # default self-credential catch-all
                  (6, 300, 0, "app_remote"),   # per-login fixed mapping only
                  (7, 0, 0, None),             # catch-all, no login used
                  (8, 0, 0, "old_remote"),     # sp_addserver remote server, not a linked server
                  (0, 0, 0, "local_remote")]   # local server row
        self.assertEqual(run(servers, logins), [])
        self.assertEqual(run([], []), [])

    def test_per_login_next_to_catch_all_lists_once(self):
        rows = run(FIXED, FIXED_LOGIN + [(5, 300, 0, "other"), (5, 301, 1, None)])
        self.assertEqual(rows, [["LinkA", "5", "app_remote", "on", "on", NOTE]])

    def test_remote_login_named_unknown_is_a_row(self):
        rows = run(FIXED, [(5, 0, 0, "unknown")])
        self.assertEqual(rows, [["LinkA", "5", "unknown", "on", "on", NOTE]])

    def test_sorted(self):
        rows = run([(9, "b", 1, 1, 1), (4, "a", 1, 1, 1)], [(9, 0, 0, "x"), (4, 0, 0, "y")])
        self.assertEqual([r[0] for r in rows], ["a", "b"])

    def test_not_visible_is_unknown(self):
        self.assertEqual(run(FIXED, FIXED_LOGIN, perms=()), [UNKNOWN, ["LinkA", "5", "app_remote", "on", "on", NOTE]])
        self.assertEqual(run([], [], perms=("VIEW SERVER SECURITY STATE",)), [UNKNOWN])
        # SQL Server 2022+ (major 16) also needs VIEW SERVER SECURITY STATE.
        self.assertEqual(run([], [], perms=("VIEW ANY DEFINITION",), major=16), [UNKNOWN])
        self.assertEqual(run([], [], perms=("VIEW ANY DEFINITION",), major=17), [UNKNOWN])
        # Before 2022 VIEW ANY DEFINITION is enough.
        self.assertEqual(run([], [], perms=("VIEW ANY DEFINITION",), major=15), [])
        # Unknown version: treated as older, VIEW ANY DEFINITION still required.
        self.assertEqual(run([], [], perms=("VIEW ANY DEFINITION",), major=0), [])
        self.assertEqual(run([], [], perms=(), major=0), [UNKNOWN])


class S43TextTests(unittest.TestCase):
    @staticmethod
    def norm(s):
        return re.sub(r"\s+", " ", s)

    def test_fix_conservative_and_ordered(self):
        fix = S43["fix"]
        for phrase in ("Do not drop the linked server or its mapping at once", "record the current mappings",
                       "sp_helplinkedsrvlogin", "find with the owners", "On the remote server",
                       "agreed window", "@locallogin set", "@useself", "test the approved jobs and applications",
                       "also hides the linked server", "only after confirming nothing calls procedures",
                       "Never put the remote password", "does not read the stored password",
                       "does not connect to the remote server", "whether the remote login works",
                       "@server = N'<linked server>', @optname = N'rpc out'",
                       "then remove the fixed catch-all", "leaves every other login on the catch-all",
                       "no longer reaches the link as the fixed remote login",
                       "the stored mapping stays configured",
                       "rpc out and data access are both off"):
            self.assertIn(phrase, fix)
        self.assertLess(fix.index("Do not drop"), fix.index("record the current mappings"))
        self.assertLess(fix.index("record the current mappings"), fix.index("agreed window"))
        self.assertLess(fix.index("agreed window"), fix.index("sp_droplinkedsrvlogin"))
        # Per-login path: add mappings first, then drop the catch-all, then test.
        self.assertLess(fix.index("@locallogin set"), fix.index("then remove the fixed catch-all"))
        self.assertLess(fix.index("then remove the fixed catch-all"), fix.index("Then test the"))
        self.assertNotIn("unused until", fix)
        for bad in ("sp_dropserver", "DROP LOGIN", "droplogins"):
            self.assertNotIn(bad, fix)

    def test_impact(self):
        text = IMPACT["S43"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        for word in ("one fixed remote login", "may share", "if the link connects"):
            self.assertIn(word, text)
        self.assertNotIn("could not be read", text)

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S43"], ["server_id"])
        self.assertNotIn("S43", CAPPED)

    def test_compare(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S43"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 10:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S43")
        a = ["LinkA", "5", "app_remote", "on", "on", NOTE]
        self.assertEqual(st(res([a]), res([])), ["fixed"])
        self.assertEqual(st(res([]), res([a])), ["new"])
        # Rename, other remote login or rpc off on the same server_id: changed.
        for i, v in ((0, "LinkRenamed"), (2, "other_remote"), (3, "off")):
            b = list(a)
            b[i] = v
            self.assertEqual(st(res([a]), res([b])), ["changed"], i)
        # Same name, new server_id (dropped and recreated): fixed plus new.
        c = list(a)
        c[1] = "6"
        self.assertEqual(st(res([a]), res([c])), ["fixed", "new"])
        # Visibility lost or regained: unknown, never fixed or new.
        self.assertEqual(st(res([a]), res([UNKNOWN])), ["unknown"])
        self.assertEqual(st(res([UNKNOWN]), res([a])), ["unknown"])

    def test_runner_stores_unknown_as_error(self):
        from sqlhc.runner import SEP, run_check

        class FakeConn:
            def __init__(self, rows):
                self.out = "".join(SEP.join(r) + "\n" for r in rows)

            def query(self, sql, db):
                return 0, self.out, ""
        a = ["LinkA", "5", "app_remote", "on", "on", NOTE]
        self.assertEqual(run_check(FakeConn([UNKNOWN]), S43, "master"), {"error": S43["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([a, UNKNOWN]), S43, "master"), {"error": S43["unjudged"]["error"]})
        self.assertEqual(run_check(FakeConn([a]), S43, "master"), {"rows": [a]})
        # A remote login literally named 'unknown' is a real row, not the sentinel.
        u = ["LinkA", "5", "unknown", "on", "on", NOTE]
        self.assertEqual(run_check(FakeConn([u]), S43, "master"), {"rows": [u]})

    def test_readme(self):
        readme = self.norm(kit_docs())
        self.assertIn("| S43 |", readme)
        for phrase in ("S43 reads", "`local_principal_id` 0", "It never reads the stored password",
                       "Lab proof 20", "the reader's privilege guard still passes",
                       "stored as a check error", "`VIEW SERVER SECURITY STATE` on SQL Server 2022",
                       "cannot see whether the remote login works",
                       "a row is listed even when both are off", "removes the fixed catch-all"):
            self.assertIn(phrase, readme)
        self.assertIn(f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", readme)

    def test_seed_does_not_widen_reader(self):
        # seed-linked.sql grants nothing; the reader's guard still refuses ALTER ANY LINKED SERVER.
        with open(os.path.join(ROOT, "lab", "seed-linked.sql"), encoding="utf-8") as f:
            sql = f.read()
        self.assertNotRegex(sql, r"(?m)^\s*GRANT ")
        self.assertNotIn("hc_reader", sql)
        self.assertIn("alter_any_linked_server", TOO_POWERFUL)
        self.assertIn("VIEW ANY DEFINITION", PRIV_PROBE["sql"])
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertIn("GRANT VIEW ANY DEFINITION TO hc_reader;", f.read())

    def test_sample_has_real_s43_result(self):
        # Lab run 2026-12-05: only the planted catch-all mapping is listed; controls are not.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        s43 = sample["results"]["server"]["S43"]
        self.assertNotIn("error", s43)
        self.assertEqual([r[0] for r in s43["rows"]], ["LabLinkFixed"])


if __name__ == "__main__":
    unittest.main()
