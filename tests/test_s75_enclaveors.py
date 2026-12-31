"""S75: column encryption enclave type set, or openrowset auto_create_statistics turned off.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake sys.configurations table
(attached as schema "sys"). This proves the row filter, the range read from each row's own minimum and
maximum, the detail, pending and note columns and the fail-closed unknown row, not SQL Server execution.
There is no lab proof for S75: SQL Server 2022 on Linux refuses sp_configure for this option (Msg 15392).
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

S75 = next(c for c in SERVER_CHECKS if c["id"] == "S75")
ENCLAVE, ORS = "column encryption enclave type", "openrowset auto_create_statistics"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_ENCLAVE_OFF = "no secure enclave in use; a configured enclave type is not in use yet"
NOTE_ENCLAVE_ON = ("informational: an enclave type for Always Encrypted with secure enclaves is in use; this does "
                   "not prove the enclave started (Microsoft says sys.dm_column_encryption_enclave then has "
                   "exactly one row) or that any column uses it; client drivers must also turn on enclave "
                   "computations, and Microsoft lists HGS attestation or no attestation for SQL Server VBS "
                   "enclaves; may be deliberate")
NOTE_ORS_OFF = ("off in use: OPENROWSET queries over external files may then run without automatically created "
                "column statistics, which can give the optimizer poorer estimates; Microsoft Learn has no page "
                "for this option, so its exact scope is not documented; automatic creation is synchronous, so "
                "it may be off on purpose; may be deliberate")
NOTE_ORS_ON = "on (1) in use; a configured value is not in use yet"
NOTE_ORS_OTHER = "unassessed value in use; Microsoft Learn has no page for this option; may be deliberate"
NOTE_UNK = ("unknown: openrowset auto_create_statistics has no single sys.configurations row, or column encryption "
            "enclave type has more than one, or a value is outside the minimum and maximum on its own row, or no "
            "is_dynamic 0 or 1")
UNKNOWN = ["(sys.configurations)"] + ["unknown"] * 6 + [NOTE_UNK]
VBS = "VBS (virtualization-based security)"
NONE_ENC = "no secure enclave"
# Ranges as the Learn table gives them (enclave type) or a 2022 build reports them (openrowset); the check
# reads them from the row.
ENCLAVE_RANGE, ORS_RANGE = (0, 2), (0, 1)


def run(enclave=(0, 0), ors=(1, 1), enclave_dyn=0, ors_dyn=1, enclave_range=ENCLAVE_RANGE,
        ors_range=ORS_RANGE, skip=(), extra=()):
    """Each option is (value_in_use, value). skip leaves an option out; extra adds raw rows
    (name, value, value_in_use, is_dynamic, minimum, maximum)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)")
        # Neighbouring options other checks own; S75 must never read them.
        con.execute("INSERT INTO sys.configurations VALUES ('polybase enabled', 1, 1, 0, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('allow polybase export', 1, 1, 1, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('tempdb metadata memory-optimized', 1, 0, 0, 0, 1)")
        for name, (iu, cfg), dyn, (lo, hi) in ((ENCLAVE, enclave, enclave_dyn, enclave_range),
                                               (ORS, ors, ors_dyn, ors_range)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", (name, cfg, iu, dyn, lo, hi))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", row)
        rows = [[str(v) for v in r] for r in con.execute(S75["sql"]).fetchall()]
    return sorted(rows, key=lambda r: r[0].lower())


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows)

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        self.assertEqual(run(skip=(ENCLAVE,)), [])

    def test_openrowset_off_in_use(self):
        self.assertEqual(run(ors=(0, 0)), [[ORS, "0", "0", "1", "off", "off", "none", NOTE_ORS_OFF]])

    def test_openrowset_pending_both_ways(self):
        self.assertEqual(run(ors=(1, 0)), [[ORS, "1", "0", "1", "on", "off", RECONF, NOTE_ORS_ON]])
        self.assertEqual(run(ors=(1, 0), ors_dyn=0), [[ORS, "1", "0", "1", "on", "off", RESTART, NOTE_ORS_ON]])
        self.assertEqual(run(ors=(0, 1)), [[ORS, "0", "1", "1", "off", "on", RECONF, NOTE_ORS_OFF]])

    def test_openrowset_unassessed_value_when_a_row_allows_it(self):
        self.assertEqual(run(ors=(2, 2), ors_range=(0, 2)),
                         [[ORS, "2", "2", "1", "unassessed value 2", "unassessed value 2", "none", NOTE_ORS_OTHER]])

    def test_enclave_vbs_in_use_and_pending_restart(self):
        self.assertEqual(run(enclave=(1, 1)), [[ENCLAVE, "1", "1", "0", VBS, VBS, "none", NOTE_ENCLAVE_ON]])
        self.assertEqual(run(enclave=(0, 1)),
                         [[ENCLAVE, "0", "1", "0", NONE_ENC, VBS, RESTART, NOTE_ENCLAVE_OFF]])
        self.assertEqual(run(enclave=(1, 0)),
                         [[ENCLAVE, "1", "0", "0", VBS, NONE_ENC, RESTART, NOTE_ENCLAVE_ON]])
        self.assertEqual(run(enclave=(0, 1), enclave_dyn=1)[0][6], RECONF)

    def test_enclave_other_value_is_unassessed_not_sgx(self):
        rows = run(enclave=(2, 2))
        self.assertEqual(rows[0][4:6], ["unassessed enclave type 2", "unassessed enclave type 2"])
        self.assertNotIn("SGX", rows[0][4] + rows[0][5])

    def test_both_listed_in_name_order(self):
        rows = run(enclave=(1, 1), ors=(0, 0))
        self.assertEqual([r[0] for r in rows], [ENCLAVE, ORS])

    def test_range_comes_from_the_row(self):
        # Enclave 3 is outside Learn's 0-2 but inside a row that says 0-3: listed, not unknown.
        self.assertEqual(run(enclave=(3, 3), enclave_range=(0, 3))[0][1:3], ["3", "3"])
        # Outside the row's own range: unknown.
        self.assertEqual(run(enclave=(3, 3)), [UNKNOWN])

    def test_fail_closed_unknown_rows(self):
        cases = [dict(skip=(ORS,)), dict(skip=(ORS, ENCLAVE)),
                 dict(extra=[(ORS, 1, 1, 1, 0, 1)]), dict(extra=[(ORS, 0, 0, 1, 0, 1)]),
                 dict(extra=[(ORS, None, None, 1, 0, 1)]), dict(extra=[(ORS, 9, 9, 1, 0, 1)]),
                 dict(extra=[(ENCLAVE, 0, 0, 0, 0, 2)]), dict(extra=[(ENCLAVE, None, None, 0, 0, 2)]),
                 dict(extra=[(ENCLAVE, 9, 9, 0, 0, 2)])]
        for name, prefix in ((ENCLAVE, "enclave"), (ORS, "ors")):
            for value in ((None, 0), (0, None), (-1, 0), (0, 9)):
                cases.append({prefix: value})
            for dyn in (None, -1, 2):
                cases.append({prefix + "_dyn": dyn})
            for bounds in ((None, 1), (0, None), (2, 1)):
                cases.append({prefix + "_range": bounds})
        for kw in cases:
            rows = run(**kw)
            self.assertTrue(any(r[1] == "unknown" for r in rows), kw)
            self.assertIn(UNKNOWN, rows, kw)
            self.assertEqual(run_check(Conn(rows), S75, "master"), {"error": S75["unjudged"]["error"]}, kw)

    def test_valid_row_plus_bad_duplicate_is_unknown(self):
        # A sentinel that counted only in-range rows would let these pass clean.
        self.assertIn(UNKNOWN, run(extra=[(ORS, 5, 5, 1, 0, 1)]))
        self.assertIn(UNKNOWN, run(extra=[(ORS, None, None, None, None, None)]))

    def test_lookalike_names_are_ignored(self):
        self.assertEqual(run(extra=[(ORS + " x", 0, 0, 1, 0, 1), ("column encryption enclave", 1, 1, 0, 0, 2),
                                    ("auto_create_statistics", 0, 0, 1, 0, 1)]), [])

    def test_listed_rows_judge_clean(self):
        rows = run(enclave=(1, 1), ors=(0, 0))
        out = run_check(Conn(rows), S75, "master")
        self.assertNotIn("error", out)
        self.assertEqual(out["rows"], rows)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        guard(S75["sql"])
        self.assertEqual(S75["cols"], ["option", "value_in_use", "configured", "default_value", "in_use_detail",
                                       "configured_detail", "pending", "note"])
        self.assertEqual(S75["severity"], "low")
        self.assertEqual(S75["area"], "Configuration")
        self.assertIn(S75["area"], AREA_RANK)
        self.assertEqual(S75["unjudged"]["col"], "value_in_use")
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S74") + 1], "S75")
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        self.assertEqual(len(SERVER_CHECKS + DB_CHECKS), 84)

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S75["sql"])), {"sys.configurations"})
        self.assertNotIn("dm_column_encryption_enclave", re.sub(r"'[^']*'", "''", S75["sql"]))

    def test_no_other_check_reads_these_options(self):
        for other in SERVER_CHECKS + DB_CHECKS:
            if other["id"] != "S75":
                self.assertNotIn(ENCLAVE, other["sql"], other["id"])
                self.assertNotIn(ORS, other["sql"], other["id"])

    def test_compare_and_impact(self):
        self.assertEqual(KEY_COLS["S75"], ["option"])
        self.assertNotIn("S75", CAPPED)
        text = IMPACT["S75"]
        self.assertTrue(text.endswith("."))
        self.assertLessEqual(len(text), 220)
        self.assertNotIn("\n", text)
        # IMPACT must stay true for every branch (unknown, pending, unassessed values): it names the
        # settings and the limits, never an observed effect of the undocumented option.
        for phrase in ("merit owner review", "may be pending", "enclave startup is not verified",
                       "exact scope is undocumented"):
            self.assertIn(phrase, text)
        for bad in ("sets whether", "gets automatic statistics", "is on", "is off"):
            self.assertNotIn(bad, text)

    def test_compare_pending_transition_is_changed(self):
        def result(rows):
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-07 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [], "full_query_text": False,
                    "results": {"server": {c["id"]: {"rows": rows if c["id"] == "S75" else []}
                                           for c in SERVER_CHECKS}, "db": {}}}
        items = [x for x in compare(result(run(ors=(1, 0))), result(run(ors=(0, 0))))["items"]
                 if x["check"] == "S75"]
        self.assertEqual([x["status"] for x in items], ["changed"])

    def test_fix_is_conditional_and_non_destructive(self):
        fix = re.sub(r"\s+", " ", S75["fix"])
        for phrase in ("may be deliberate", "ask the server owner", "do not change one only because it is listed",
                       "informational", "SQL Server does not support Intel SGX enclaves",
                       "sys.dm_column_encryption_enclave", "Do not set it to 0 while any application relies "
                       "on enclave computations", "Microsoft Learn has no page for this option",
                       "record the current value", "one option at a time", "restart",
                       "test any change outside production first"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner"), fix.index("sp_configure"))
        for bad in ("WITH OVERRIDE", "SHUTDOWN", "DROP ", "ALTER COLUMN ENCRYPTION KEY"):
            self.assertNotIn(bad, fix)

    def test_notes_avoid_overclaims(self):
        sql = S75["sql"]
        self.assertIn("this does not prove the enclave started", sql)
        self.assertIn("its exact scope is not documented", sql)
        self.assertNotIn("SGX", re.sub(r"--.*", "", sql))

    def test_readme_and_sample(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S75 | `column encryption enclave type` not 0", readme)
        for phrase in ("S75 (low) reads the server options", f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks",
                       "stored as a check error (not judged)", "has no Microsoft Learn page",
                       "S75 is proven offline only, and it has no lab proof", "(Msg 15392)"):
            self.assertIn(phrase, readme, phrase)
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            sample = json.load(f)
        self.assertEqual(sample["results"]["server"]["S75"],
                         {"error": "not run: check added after this sample was generated"})

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("enclave", text.lower())
        self.assertNotIn("openrowset", text.lower())


if __name__ == "__main__":
    unittest.main()
