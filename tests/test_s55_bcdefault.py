"""S55: backup checksum default off, or configured differently and waiting for RECONFIGURE.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the notes
(off, pending RECONFIGURE both ways) and the fail-closed unknown row, not SQL Server
execution. Lab proof 29 checks the reader's row against sa's own read on a real container.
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

S55 = next(c for c in SERVER_CHECKS if c["id"] == "S55")
OPT = "backup checksum default"
NOTE_OFF = ("off: a backup that does not say WITH CHECKSUM may skip page-checksum verification "
            "(compressed backups use CHECKSUM by default; trace flag 3023 is not checked)")
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_ON_PENDING_OFF = "on now; configured off, the default turns off at the next RECONFIGURE"
NOTE_NO_OPT = "unknown: no backup checksum default value in sys.configurations"


def run(in_use=0, cfg=None, option=True, name=OPT):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
        con.execute("INSERT INTO sys.configurations VALUES ('backup compression default', 0, 0)")
        con.execute("INSERT INTO sys.configurations VALUES ('default trace enabled', 0, 0)")
        if option:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?)",
                        (name, in_use if cfg is None else cfg, in_use))
        return [[str(v) for v in r] for r in con.execute(S55["sql"]).fetchall()]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class S55CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S55["sql"])
        self.assertEqual(S55["severity"], "low")
        self.assertEqual(S55["area"], "Recoverability")
        self.assertIn(S55["area"], AREA_RANK)
        self.assertEqual(S55["cols"], ["bc_in_use", "bc_configured", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S55"), 1)
        self.assertNotIn("S55", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S55"], [])
        self.assertNotIn("S55", CAPPED)
        self.assertEqual(S55["unjudged"]["col"], "bc_in_use")
        self.assertEqual(S55["unjudged"]["value"], "unknown")
        self.assertTrue(S55["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S55["sql"])), {"configurations"})
        self.assertNotRegex(S55["sql"], r"SELECT\s+\*")
        self.assertNotIn("backupset", S55["sql"])

    def test_on_is_clean(self):
        self.assertEqual(run(1), [])

    def test_off_is_one_row(self):
        self.assertEqual(run(0), [["0", "0", NOTE_OFF]])

    def test_pending_reconfigure_both_ways(self):
        self.assertEqual(run(0, cfg=1), [["0", "1", NOTE_OFF_PENDING_ON]])
        self.assertEqual(run(1, cfg=0), [["1", "0", NOTE_ON_PENDING_OFF]])

    def test_other_options_never_listed(self):
        # backup compression default at 0 is another option; a near-name must not match.
        self.assertEqual(run(0, name="backup checksum defaultx"), [["unknown", "unknown", NOTE_NO_OPT]])

    def test_missing_option_is_unknown(self):
        self.assertEqual(run(option=False), [["unknown", "unknown", NOTE_NO_OPT]])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(option=False)), S55, "master")
        self.assertEqual(res, {"error": S55["unjudged"]["error"]})
        rows = run(0)
        self.assertEqual(run_check(Conn(rows), S55, "master"), {"rows": rows})

    def test_real_rows_never_hold_the_sentinel(self):
        for in_use, cfg in ((1, 1), (1, 0), (0, 1), (0, 0)):
            for r in run(in_use, cfg):
                self.assertIn(r[0], ("0", "1"))
                self.assertIn(r[1], ("0", "1"))

    def test_impact_line(self):
        text = IMPACT["S55"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        for phrase in ("off or has a change waiting for RECONFIGURE", "may skip page verification"):
            self.assertIn(phrase, text)
        for bad in ("is missing", "is corrupt", "will carry"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S55["fix"])
        order = ["Ask the backup owner first",
                 "a job that explicitly says WITH CHECKSUM already uses checksums",
                 "affects only backups that say neither CHECKSUM nor NO_CHECKSUM",
                 "log shipping or maintenance plans",
                 "can affect workload and backup throughput",
                 "error 3043", "STOP_ON_ERROR",
                 "record the current value",
                 "in an agreed window",
                 "sp_configure 'backup checksum default', 1; RECONFIGURE;",
                 "takes effect immediately",
                 "NO_CHECKSUM still overrides it",
                 "has_backup_checksums in msdb.dbo.backupset",
                 "does not replace a restore test or DBCC CHECKDB",
                 "waits for RECONFIGURE",
                 "it does not read how backups are taken"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("CONTINUE_AFTER_ERROR", "WITH OVERRIDE", "restart the service", "only lever",
                    "only matters for tools"):
            self.assertNotIn(bad, fix)

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S55"') - 1500:src.index('"id": "S55"')]
        self.assertIn("learn.microsoft.com/sql/database-engine/configure-windows/backup-checksum-default", block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S55 |", readme)
        self.assertIn("Lab proof 29 (`lab/assert-bcdefault.py`)", readme)
        self.assertIn("configure-windows/backup-checksum-default", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("may skip page-checksum verification: compressed backups use `CHECKSUM` by default, "
                      "and trace flag 3023, which S55 does not read, also turns backup checksums on", readme)
        self.assertNotIn("does not verify page checksums", readme)
        self.assertNotIn("the only lever", readme)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertGreaterEqual(n, 59)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        # Owner gate: S55 uses only sys.configurations, which the reader already reads.
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            self.assertNotIn("S55", f.read())

    def test_sample_marks_s55(self):
        # Lab run 2026-12-06: the container default is 0, so S55 lists one row (0 in use, 0 configured).
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s55 = json.load(f)["results"]["server"]["S55"]
        self.assertNotIn("error", s55)
        self.assertEqual([r[:2] for r in s55["rows"]], [["0", "0"]])

    def test_compare_singleton(self):
        def res(s55):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S55"] = s55
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-05 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return [x["status"] for x in compare(before, after)["items"] if x["check"] == "S55"]
        off = ["0", "0", NOTE_OFF]
        pending = ["0", "1", NOTE_OFF_PENDING_ON]
        self.assertEqual(st(res({"rows": [off]}), res({"rows": [pending]})), ["changed"])
        self.assertEqual(st(res({"rows": [off]}), res({"rows": []})), ["fixed"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [off]})), ["new"])
        self.assertEqual(st(res({"rows": [off]}), res({"error": S55["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
