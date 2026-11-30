"""S34: surface-area features turned on (sys.configurations).

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations (attached as schema "sys"), which proves the filter and note logic,
not SQL Server execution. A lab run is still needed before the sample shows S34 rows.
"""
import os
import re
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import guard  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S34 = next(c for c in SERVER_CHECKS if c["id"] == "S34")
S07 = next(c for c in SERVER_CHECKS if c["id"] == "S07")

# Defaults on a fresh SQL Server 2017+ instance (Microsoft Learn option pages).
DEFAULTS = {
    "xp_cmdshell": 0, "Ole Automation Procedures": 0, "Ad Hoc Distributed Queries": 0,
    "clr enabled": 0, "clr strict security": 1, "remote admin connections": 0,
    "max server memory (MB)": 2147483647, "show advanced options": 0,
}


def run(overrides=None, pending=None, drop=()):
    """Run the shipped S34 SQL on SQLite. overrides: value_in_use (and value); pending: value only."""
    conf = dict(DEFAULTS)
    conf.update(overrides or {})
    con = sqlite3.connect(":memory:")
    con.execute("ATTACH DATABASE ':memory:' AS sys")
    con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
    for name, val in conf.items():
        if name in drop:
            continue
        cfg = (pending or {}).get(name, val)
        con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)", (name, cfg, val))
    for name, cfg in (pending or {}).items():
        if name not in conf:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, 0)", (name, cfg))
    return [list(r) for r in con.execute(S34["sql"]).fetchall()]


class S34CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S34["sql"])
        self.assertEqual(S34["severity"], "medium")
        self.assertEqual(S34["area"], "Security")
        self.assertIn(S34["area"], AREA_RANK)
        self.assertEqual(S34["cols"], ["setting", "value_in_use", "configured", "state", "note"])
        self.assertNotIn("S34", [c["id"] for c in DB_CHECKS])

    def test_reads_only_sys_configurations(self):
        sql = S34["sql"]
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", sql)), {"configurations"})
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        self.assertIn("on SQL Server 2022 and later it needs `VIEW SERVER PERFORMANCE STATE`", readme)
        self.assertNotIn("any login can read it", readme)
        self.assertNotRegex(sql, r"SELECT\s+\*")
        self.assertNotRegex(sql, r"\bmsdb\b|\bdm_")

    def test_no_overlap_with_s07(self):
        names = set(re.findall(r"'([^']+)'", S07["sql"]))
        for n in ("xp_cmdshell", "Ole Automation Procedures", "Ad Hoc Distributed Queries",
                  "clr enabled", "clr strict security", "remote admin connections"):
            self.assertIn(n, S34["sql"])
            self.assertNotIn(n, names)

    def test_defaults_give_no_rows(self):
        self.assertEqual(run(), [])

    def test_each_feature_listed_with_note(self):
        for name, phrase in (("xp_cmdshell", "operating-system commands"),
                             ("Ole Automation Procedures", "sp_OACreate"),
                             ("Ad Hoc Distributed Queries", "OPENROWSET"),
                             ("remote admin connections", "often set on purpose")):
            rows = run({name: 1})
            self.assertEqual(len(rows), 1, name)
            self.assertEqual(rows[0][:4], [name, "1", "1", "on"])
            self.assertIn(phrase, rows[0][4])
            # Notes describe what the setting allows, never a capability already in use.
            self.assertTrue(rows[0][4].startswith("setting allows "), name)

    def test_notes_do_not_overclaim(self):
        rows = run({"xp_cmdshell": 1, "remote admin connections": 1})
        notes = {r[0]: r[4] for r in rows}
        # xp_cmdshell identity depends on the caller: proxy credential for non-sysadmins.
        self.assertIn("xp_cmdshell proxy credential", notes["xp_cmdshell"])
        self.assertNotIn("runs operating-system commands as the SQL Server service account",
                         notes["xp_cmdshell"])
        # DAC: sysadmin only, and Express needs trace flag 7806; no listener claim.
        self.assertIn("sysadmin only", notes["remote admin connections"])
        self.assertIn("trace flag 7806", notes["remote admin connections"])
        self.assertNotIn("accepts clients", notes["remote admin connections"])

    def test_clr_only_when_strict_security_off_or_absent(self):
        self.assertEqual(run({"clr enabled": 1}), [])  # strict security on: not listed
        rows = run({"clr enabled": 1, "clr strict security": 0})
        self.assertEqual(rows, [["clr enabled", "1", "1", "on",
                                 "setting allows user CLR assemblies when clr strict security is off; "
                                 "state covers both settings; "
                                 "clr strict security value_in_use 0, configured 0"]])
        rows = run({"clr enabled": 1}, drop=("clr strict security",))  # before SQL Server 2017
        self.assertEqual(len(rows), 1)
        self.assertIn("before SQL Server 2017", rows[0][4])
        # strict security off alone (CLR disabled) is no finding: nothing can load.
        self.assertEqual(run({"clr strict security": 0}), [])

    def test_pending_reconfigure_is_listed_for_every_feature(self):
        for name in ("xp_cmdshell", "Ole Automation Procedures", "Ad Hoc Distributed Queries",
                     "remote admin connections", "clr enabled"):
            base = {"clr strict security": 0} if name == "clr enabled" else {}
            rows = run(base, pending={name: 1})
            self.assertEqual(rows[0][:4], [name, "0", "1", "off until RECONFIGURE (configured on)"], name)
            rows = run(dict(base, **{name: 1}), pending={name: 0})  # turned off, not yet applied
            self.assertEqual(rows[0][:4], [name, "1", "0", "on until RECONFIGURE (configured off)"], name)

    def test_clr_pending_strict_security_change_is_judged_per_side(self):
        # CLR on now with strict security on now, but strict security configured off:
        # RECONFIGURE would open the risk, so the row shows as pending.
        rows = run({"clr enabled": 1}, pending={"clr strict security": 0})
        self.assertEqual(rows[0][:4], ["clr enabled", "1", "1", "off until RECONFIGURE (configured on)"])
        # CLR off now / configured on, strict security off now / configured on:
        # RECONFIGURE turns both on, so no risk on either side and no row.
        self.assertEqual(run({"clr strict security": 0},
                             pending={"clr enabled": 1, "clr strict security": 1}), [])
        # CLR on with strict security off now, strict security configured on: risk ends at RECONFIGURE.
        rows = run({"clr enabled": 1, "clr strict security": 0}, pending={"clr strict security": 1})
        self.assertEqual(rows[0][:4], ["clr enabled", "1", "1", "on until RECONFIGURE (configured off)"])
        # Both risky on both sides.
        rows = run({"clr enabled": 1, "clr strict security": 0})
        self.assertEqual(rows[0][3], "on")
        # Before SQL Server 2017 (no strict security row), CLR pending on is listed as pending.
        rows = run(pending={"clr enabled": 1}, drop=("clr strict security",))
        self.assertEqual(rows[0][:4], ["clr enabled", "0", "1", "off until RECONFIGURE (configured on)"])

    def test_clr_row_shows_strict_security_values_and_flags_differ(self):
        differ = " (differs: clr strict security waits for RECONFIGURE)"
        # Only strict security pending (configured off, in use on): clr enabled values are
        # 1/1, so the note must carry the strict-security pair that explains the state.
        rows = run({"clr enabled": 1}, pending={"clr strict security": 0})
        self.assertEqual(rows[0][:4], ["clr enabled", "1", "1", "off until RECONFIGURE (configured on)"])
        self.assertTrue(rows[0][4].endswith("clr strict security value_in_use 1, configured 0" + differ))
        # Other direction: strict security off in use, configured on.
        rows = run({"clr enabled": 1, "clr strict security": 0}, pending={"clr strict security": 1})
        self.assertEqual(rows[0][:4], ["clr enabled", "1", "1", "on until RECONFIGURE (configured off)"])
        self.assertTrue(rows[0][4].endswith("clr strict security value_in_use 0, configured 1" + differ))
        # Strict security same on both sides: values shown, no differ flag.
        rows = run({"clr enabled": 1, "clr strict security": 0}, pending={"clr enabled": 0})
        self.assertEqual(rows[0][:4], ["clr enabled", "1", "0", "on until RECONFIGURE (configured off)"])
        self.assertTrue(rows[0][4].endswith("clr strict security value_in_use 0, configured 0"))
        self.assertNotIn("differs", rows[0][4])
        # Before SQL Server 2017 there is no strict-security pair to show.
        rows = run({"clr enabled": 1}, drop=("clr strict security",))
        self.assertNotIn("value_in_use", rows[0][4])
        # Non-CLR rows never carry the strict-security pair.
        rows = run({"xp_cmdshell": 1}, pending={"clr strict security": 0})
        self.assertEqual([r[0] for r in rows], ["xp_cmdshell"])
        self.assertNotIn("clr strict security", rows[0][4])

    def test_every_value_cast_from_sql_variant(self):
        # sys.configurations value/value_in_use are sql_variant: every use must be CAST (Msg 257).
        sql = S34["sql"]
        bare = re.findall(r"(?<!CAST\()\b[cs]\.value(?:_in_use)?\b(?! AS)", sql)
        self.assertEqual(bare, [])

    def test_unrelated_settings_and_case_ignored(self):
        self.assertEqual(run({"show advanced options": 1}), [])
        # Documented names are matched in exact case; a lookalike row is not a finding.
        self.assertEqual(run(pending={"XP_CMDSHELL_X": 1}), [])

    def test_all_on_sorted_by_name(self):
        rows = run({"xp_cmdshell": 1, "Ole Automation Procedures": 1, "Ad Hoc Distributed Queries": 1,
                    "clr enabled": 1, "clr strict security": 0, "remote admin connections": 1})
        self.assertEqual([r[0] for r in rows], sorted(r[0] for r in rows))
        self.assertEqual(len(rows), 5)

    def test_advice_never_destructive(self):
        fix = re.sub(r"\s+", " ", S34["fix"])
        first = fix.split(".")[0]
        self.assertIn("Do not turn a feature off before you know who uses it", first)
        for phrase in ("ask the owners", "approved, tested change", "turning it on only for that task",
                       "list the user assemblies in each database (sys.assemblies) first",
                       "unloads every user assembly",
                       "sign each one with a certificate or asymmetric key that has a matching login "
                       "granted UNSAFE ASSEMBLY in master",
                       "(SQL Server 2017 and later) add the approved assembly's SHA2-512 hash with "
                       "sys.sp_add_trusted_assembly", "then test the workload",
                       "keep it and limit who can reach",
                       "waiting for RECONFIGURE", "does not show whether a feature is in use"):
            self.assertIn(phrase, fix)
        # Order: find callers before changing; inventory assemblies before signing/trusting.
        self.assertLess(fix.index("ask the owners"), fix.index("sp_configure and RECONFIGURE"))
        self.assertLess(fix.index("list the user assemblies"), fix.index("Before that change"))
        self.assertLess(fix.index("Before that change"), fix.index("UNSAFE ASSEMBLY"))
        for bad in ("DROP ASSEMBLY", "drop the assembly", "immediately disable", "restart"):
            self.assertNotIn(bad.lower(), fix.lower())

    def test_impact_hedged(self):
        text = IMPACT["S34"]
        self.assertIn("confirm with their owners", text)
        self.assertLessEqual(len(text), 220)
        self.assertIn("before changing anything", text)
        self.assertNotIn("compromised", text)
        # True for any single-row result, DAC-only or pending-only included.
        self.assertIn("allow, now or after RECONFIGURE,", text)
        self.assertIn("remote admin connections", text)
        for over in ("let SQL code reach", "misused login", "can run"):
            self.assertNotIn(over, text)

    def test_compare_key_and_not_capped(self):
        self.assertEqual(KEY_COLS["S34"], ["setting"])
        self.assertNotIn("S34", CAPPED)

        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S34"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-11-30 01:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "results": {"server": server, "db": {}},
                    "full_query_text": False}

        on = run({"xp_cmdshell": 1})[0]
        pend = run({"xp_cmdshell": 1}, pending={"xp_cmdshell": 0})[0]
        items = [x for x in compare(res([on]), res([]))["items"] if x["check"] == "S34"]
        self.assertEqual([x["status"] for x in items], ["fixed"])  # a live setting, not history
        items = [x for x in compare(res([on]), res([pend]))["items"] if x["check"] == "S34"]
        self.assertEqual([x["status"] for x in items], ["changed"])

    def test_readme_documents_s34(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = re.sub(r"\s+", " ", f.read())
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("| S34 |", readme)
        self.assertIn("S34 has offline tests only so far", readme)
        for slug in ("xp-cmdshell-server-configuration-option",
                     "ole-automation-procedures-server-configuration-option",
                     "ad-hoc-distributed-queries-server-configuration-option",
                     "clr-enabled-server-configuration-option", "clr-strict-security",
                     "remote-admin-connections-server-configuration-option"):
            self.assertIn(slug, readme)
            self.assertIn(slug, source)


if __name__ == "__main__":
    unittest.main()
