"""S67: user options not 0 (default SET options changed), or remote query timeout 0 (no time-out),
or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake
sys.configurations table (attached as schema "sys"). This proves the row filter, the concern,
pending, decoded option and note columns and the fail-closed unknown row, not SQL Server
execution. Lab proof 41 checks the reader's rows against sa's own read on a real container.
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
from sqlhc.runner import SEP, guard, rows_of, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S67 = next(c for c in SERVER_CHECKS if c["id"] == "S67")
UO, RQT = "user options", "remote query timeout (s)"
BIG = 2147483647
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
# Microsoft Learn, 'Server configuration: user options' bit table.
BITS = [(1, "DISABLE_DEF_CNST_CHK"), (2, "IMPLICIT_TRANSACTIONS"), (4, "CURSOR_CLOSE_ON_COMMIT"),
        (8, "ANSI_WARNINGS"), (16, "ANSI_PADDING"), (32, "ANSI_NULLS"), (64, "ARITHABORT"),
        (128, "ARITHIGNORE"), (256, "QUOTED_IDENTIFIER"), (512, "NOCOUNT"), (1024, "ANSI_NULL_DFLT_ON"),
        (2048, "ANSI_NULL_DFLT_OFF"), (4096, "CONCAT_NULL_YIELDS_NULL"), (8192, "NUMERIC_ROUNDABORT"),
        (16384, "XACT_ABORT")]
NOTE_UO_SET = ("default SET options changed for new connections; a client driver or a SET statement can "
               "override them, so query results, plan reuse and use of indexed views or filtered indexes can "
               "differ from what applications expect; may be deliberate")
NOTE_UO_PENDING = "0 in use; the configured value is not in use yet"
NOTE_RQT_ZERO = ("remote query timeout 0: remote queries and remote procedure calls this server sends never time "
                 "out, unless a linked server sets its own query timeout; the default is 600 seconds; may be "
                 "deliberate for long remote work")
NOTE_RQT_PENDING = "time-out in use; the configured 0 (no time-out) is not in use yet"
NOTE_UNK = ("unknown: user options or remote query timeout (s) has no sys.configurations row, more than one "
            "row, or a value outside its documented range")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown",
           NOTE_UNK]


def run(uo=(0, 0), rqt=(600, 600), dyn=1, skip=(), names=None, extra=()):
    """uo/rqt are (value_in_use, value). skip leaves an option out; names renames options."""
    names = names or {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        # Neighbouring options that S67 must never read.
        con.execute("INSERT INTO sys.configurations VALUES ('remote access', 1, 1, 0)")
        con.execute("INSERT INTO sys.configurations VALUES ('remote login timeout (s)', 0, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('cursor threshold', 1000, 1000, 1)")
        for name, (iu, cfg) in ((UO, uo), (RQT, rqt)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (names.get(name, name), cfg, iu, dyn))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S67["sql"]).fetchall()]


def names_of(v):
    return "none" if v == 0 else "; ".join(n for b, n in BITS if v & b)


def uorow(iu, cfg, pending, note):
    return [UO, str(iu), str(cfg), "0", "medium", pending, names_of(iu), names_of(cfg), note]


def rqtrow(iu, cfg, pending, note):
    return [RQT, str(iu), str(cfg), "600", "low", pending, "n/a", "n/a", note]


class Conn:
    def __init__(self, rows, rowcount=True):
        self.out = "\n".join(SEP.join(r) for r in rows) + (f"\n\n({len(rows)} rows affected)\n" if rowcount else "\n")

    def query(self, sql, db):
        return 0, self.out, ""


class S67CheckTests(unittest.TestCase):
    def test_shape_and_guard(self):
        guard(S67["sql"])
        self.assertEqual(S67["severity"], "medium")
        self.assertEqual(S67["area"], "Configuration")
        self.assertIn(S67["area"], AREA_RANK)
        self.assertEqual(S67["cols"], ["option", "value_in_use", "configured", "default_value", "concern",
                                       "pending", "options_in_use", "options_configured", "note"])
        self.assertEqual([c["id"] for c in SERVER_CHECKS].count("S67"), 1)
        self.assertNotIn("S67", [c["id"] for c in DB_CHECKS])
        self.assertEqual(KEY_COLS["S67"], ["option"])
        self.assertNotIn("S67", CAPPED)
        self.assertEqual(S67["unjudged"]["col"], "value_in_use")
        self.assertEqual(S67["unjudged"]["value"], "unknown")
        self.assertTrue(S67["unjudged"]["error"].startswith("not judged:"))

    def test_reads_sys_configurations_only(self):
        self.assertEqual(set(re.findall(r"\bsys\.(\w+)", S67["sql"])), {"configurations"})
        self.assertNotRegex(S67["sql"], r"SELECT\s+\*")
        self.assertNotIn("@@OPTIONS", S67["sql"])

    def test_not_a_duplicate_of_other_option_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S67":
                self.assertNotIn("'user options'", c["sql"], c["id"])
                self.assertNotIn("remote query timeout", c["sql"], c["id"])
        # S67 does not read options other checks own (S57 remote access, S66 cursor threshold).
        for other in ("remote access", "cursor threshold", "remote login timeout", "remote proc trans"):
            self.assertNotIn(other, S67["sql"], other)

    def test_every_documented_bit_decoded_in_both_columns(self):
        for bit, name in BITS:
            for col in ("u.iu", "u.cfg"):
                self.assertIn(f"CASE WHEN ({col} & {bit}) <> 0 THEN '; {name}' ELSE '' END", S67["sql"])
        mask = 0
        for bit, _ in BITS:
            mask |= bit
        # The documented range 0-32,767 holds only documented bits, so no unknown-bit branch is needed.
        self.assertEqual(mask, 32767)
        self.assertIn("u.iu BETWEEN 0 AND 32767 AND u.cfg BETWEEN 0 AND 32767", S67["sql"])

    def test_defaults_are_clean(self):
        self.assertEqual(run(), [])
        self.assertEqual(run(rqt=(1, 1)), [])
        self.assertEqual(run(rqt=(BIG, BIG)), [])

    def test_lab_fixture(self):
        # Lab proof 41: user options 512 (NOCOUNT) and remote query timeout 0, in use and configured.
        self.assertEqual(run(uo=(512, 512), rqt=(0, 0)),
                         [rqtrow(0, 0, "none", NOTE_RQT_ZERO),
                          uorow(512, 512, "none", NOTE_UO_SET)])
        self.assertEqual(run(uo=(512, 512))[0][6], "NOCOUNT")

    def test_each_bit_alone_and_combined(self):
        for bit, name in BITS:
            self.assertEqual(run(uo=(bit, bit)), [uorow(bit, bit, "none", NOTE_UO_SET)], name)
            self.assertEqual(run(uo=(bit, bit))[0][6], name)
        self.assertEqual(run(uo=(32767, 32767))[0][6], "; ".join(n for _, n in BITS))
        # ANSI_WARNINGS + ANSI_NULLS + ARITHABORT + QUOTED_IDENTIFIER, decoded in bit order.
        self.assertEqual(run(uo=(360, 360))[0][6], "ANSI_WARNINGS; ANSI_NULLS; ARITHABORT; QUOTED_IDENTIFIER")
        # No decoded cell ends or starts with a separator or space (sqlcmd -W trims trailing spaces).
        for v in (1, 512, 16384, 360, 32767):
            cell = run(uo=(v, v))[0][6]
            self.assertEqual(cell, cell.strip(" ;"), v)

    def test_pending_changes(self):
        self.assertEqual(run(uo=(0, 512)), [uorow(0, 512, RECONF, NOTE_UO_PENDING)])
        self.assertEqual(run(uo=(0, 512))[0][6:8], ["none", "NOCOUNT"])
        self.assertEqual(run(uo=(512, 0)), [uorow(512, 0, RECONF, NOTE_UO_SET)])
        self.assertEqual(run(uo=(512, 520)), [uorow(512, 520, RECONF, NOTE_UO_SET)])
        self.assertEqual(run(rqt=(600, 0)), [rqtrow(600, 0, RECONF, NOTE_RQT_PENDING)])
        self.assertEqual(run(rqt=(0, 600)), [rqtrow(0, 600, RECONF, NOTE_RQT_ZERO)])

    def test_pending_reads_is_dynamic(self):
        self.assertEqual(run(rqt=(600, 0), dyn=0), [rqtrow(600, 0, RESTART, NOTE_RQT_PENDING)])
        self.assertEqual(run(uo=(0, 8), dyn=0)[0][5], RESTART)

    def test_out_of_range_is_unknown(self):
        for kw in ({"uo": (-1, -1)}, {"uo": (32768, 32768)}, {"uo": (0, 32768)}, {"rqt": (-1, -1)},
                   {"rqt": (BIG + 1, 600)}):
            self.assertIn(UNKNOWN, run(**kw), kw)
        # An out-of-range user options value is never decoded as a real row.
        self.assertEqual(run(uo=(65536 + 512, 65536 + 512)), [UNKNOWN])

    def test_missing_option_is_unknown(self):
        for name in (UO, RQT):
            self.assertEqual(run(skip=(name,)), [UNKNOWN], name)
        # The other row is still listed next to the unknown row when one option is missing.
        self.assertEqual(run(rqt=(0, 0), skip=(UO,)), [UNKNOWN, rqtrow(0, 0, "none", NOTE_RQT_ZERO)])

    def test_duplicate_option_row_is_unknown(self):
        self.assertIn(UNKNOWN, run(extra=((UO, 512, 512, 1),)))
        self.assertIn(UNKNOWN, run(extra=((RQT, 0, 0, 1),)))

    def test_valid_row_plus_invalid_duplicate_is_not_judged(self):
        # Review r1: a valid default row plus an out-of-range or NULL duplicate must never pass clean.
        for extra in ((UO, 32768, 32768, 1), (UO, -1, -1, 1), (UO, None, None, 1),
                      (RQT, -1, -1, 1), (RQT, BIG + 1, BIG + 1, 1), (RQT, None, None, 1)):
            rows = run(extra=(extra,))
            self.assertIn(UNKNOWN, rows, extra)
            self.assertEqual(run_check(Conn(rows), S67, "master"), {"error": S67["unjudged"]["error"]}, extra)
        self.assertIn("more than one row", NOTE_UNK)

    def test_near_name_never_matches(self):
        self.assertEqual(run(names={UO: "user options "}), [UNKNOWN])
        self.assertEqual(run(names={RQT: "remote query timeout"}), [UNKNOWN])

    def test_unknown_row_becomes_check_error(self):
        res = run_check(Conn(run(skip=(RQT,))), S67, "master")
        self.assertEqual(res, {"error": S67["unjudged"]["error"]})
        rows = run(uo=(512, 512), rqt=(0, 0))
        self.assertEqual(run_check(Conn(rows), S67, "master"), {"rows": rows})

    def test_rows_parse_without_rowcount_line(self):
        # A server with NOCOUNT in user options sends no "(N rows affected)" line: rows still parse.
        rows = run(uo=(512, 512), rqt=(0, 0))
        self.assertEqual(run_check(Conn(rows, rowcount=False), S67, "master"), {"rows": rows})
        d = [0]
        self.assertEqual(rows_of(Conn(rows, rowcount=False).out, len(S67["cols"]), d), rows)
        self.assertEqual(d, [0])

    def test_real_rows_never_hold_the_sentinel(self):
        for uo in ((0, 0), (512, 512), (0, 512), (512, 0), (32767, 32767), (1, 16384)):
            for rqt in ((600, 600), (0, 0), (0, 600), (600, 0)):
                for r in run(uo=uo, rqt=rqt):
                    self.assertNotEqual(r[1], "unknown", r)
                    self.assertRegex(r[1], r"\A[0-9]+\Z")
                    self.assertIn(r[4], ("medium", "low"))

    def test_impact_line(self):
        text = IMPACT["S67"]
        self.assertLessEqual(len(text), 220)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        # Describes the settings, not an observed state, so it stays true for every branch, including
        # pending-only and unknown rows.
        # Review r1: keep the outgoing-only scope and the per-linked-server override.
        for phrase in ("default SET options", "remote query timeout of 0", "outgoing time-out",
                       "unless a linked server sets one", "check both with the owner"):
            self.assertIn(phrase, text)
        self.assertNotIn("with no limit", text)
        for bad in ("is causing", "always", "is on", "is set", "has a change waiting", "every query"):
            self.assertNotIn(bad, text)

    def test_fix_is_conservative_and_ordered(self):
        fix = re.sub(r"\s+", " ", S67["fix"])
        order = ["ask the server owner why",
                 "User options not 0 (medium)",
                 "options_in_use column names them",
                 "can still override them",
                 "IMPLICIT_TRANSACTIONS in user options affects dblib connections only",
                 "no effect on ODBC or OLE DB connections",
                 "list the applications that connect",
                 "test each against the planned value",
                 "Remote query timeout 0 (low)",
                 "unless a linked server sets its own query timeout",
                 "the default is 600 seconds",
                 "Agree a limit with the owners",
                 "longer than the longest expected remote query",
                 "record the current value",
                 "in an agreed window",
                 "sp_configure '<option>', <value>; RECONFIGURE;",
                 "without a restart",
                 "applies only to new connections",
                 "Change one option at a time",
                 "This check reads sys.configurations only"]
        pos = [fix.find(p) for p in order]
        self.assertNotIn(-1, pos, list(zip(order, pos)))
        self.assertEqual(pos, sorted(pos))
        for bad in ("WITH OVERRIDE", "KILL", "restart the service", "DROP", "always set", "set it to 0",
                    "set it to 600"):
            self.assertNotIn(bad, fix)

    def test_notes_are_conditional(self):
        self.assertIn("can override them", NOTE_UO_SET)
        self.assertIn("can differ", NOTE_UO_SET)
        self.assertIn("may be deliberate", NOTE_UO_SET)
        self.assertIn("unless a linked server sets its own query timeout", NOTE_RQT_ZERO)
        self.assertIn("may be deliberate", NOTE_RQT_ZERO)
        for note in (NOTE_UO_SET, NOTE_UO_PENDING, NOTE_RQT_ZERO, NOTE_RQT_PENDING, NOTE_UNK):
            self.assertIn(note, S67["sql"])

    def test_cites_microsoft_learn(self):
        with open(os.path.join(ROOT, "sqlhc", "checks.py"), encoding="utf-8") as f:
            src = f.read()
        block = src[src.index('"id": "S67"') - 2200:src.index('"id": "S67"')]
        self.assertIn("configure-windows/configure-the-user-options-server-configuration-option", block)
        self.assertIn("configure-windows/configure-the-remote-query-timeout-server-configuration-option", block)
        self.assertIn("system-stored-procedures/sp-serveroption-transact-sql", block)

    def test_readme_row_and_prose(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S67 |", readme)
        self.assertIn("Lab proof 41 (`lab/seed-useropts.sql`, `lab/assert-useropts.py`)", readme)
        self.assertIn("configure-the-user-options-server-configuration-option", readme)
        self.assertIn("configure-the-remote-query-timeout-server-configuration-option", readme)
        self.assertIn("(which the reader already reads; no new grant)", readme)
        self.assertIn("the row-count cross-check described under the report-escaping safeguard is not available",
                      readme)
        self.assertIn("The sample report shows the lab result: S67 lists `remote query timeout (s)` only (user options must stay 0 while contained databases exist).", readme)
        # Review r1: the dblib-only caveat and the duplicate-row unknown case are in the README too.
        self.assertIn("`IMPLICIT_TRANSACTIONS` in `user options` affects dblib connections only and has no effect "
                      "on ODBC or OLE DB connections", readme)
        self.assertIn("no `sys.configurations` row, more than one row, or a value outside its documented range",
                      readme)
        self.assertNotIn("`SET` options for every new connection", readme)
        # Lab Msg 12830: user options must be 0 while contained databases exist, so the lab proves
        # only the remote query timeout row; README and Fix both say so.
        self.assertIn("SQL Server refuses to set `user options` other than `0` while the instance has contained "
                      "databases (Msg 12830)", readme)
        self.assertIn("that S67 lists no `user options` row (the control, left at `0`)", readme)
        self.assertIn("The whole user options branch, the pending and the not-judged branches have offline tests "
                      "only.", readme)
        self.assertNotIn("sets user options to 512", readme)
        fix = re.sub(r"\s+", " ", S67["fix"])
        self.assertIn("SQL Server refuses to set user options other than 0 while the instance has contained "
                      "databases (Msg 12830), so this row is not expected on such a server.", fix)
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertIn(f"| Checks | {n} single `SELECT` checks |", readme)

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("S67", text)
        self.assertNotIn("user options", text)

    def test_sample_has_real_s67_result(self):
        # Lab run 2026-12-06 (proof 41): remote query timeout 0, low; no user options row.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s67 = json.load(f)["results"]["server"]["S67"]
        self.assertNotIn("error", s67)
        self.assertEqual([(r[0], r[1], r[2], r[4]) for r in s67["rows"]],
                         [("remote query timeout (s)", "0", "0", "low")])

    def test_compare_keyed_on_option(self):
        def res(s67):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S67"] = s67
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(before, after)["items"] if x["check"] == "S67")
        u512 = uorow(512, 512, "none", NOTE_UO_SET)
        u520 = uorow(520, 520, "none", NOTE_UO_SET)
        r0 = rqtrow(0, 0, "none", NOTE_RQT_ZERO)
        self.assertEqual(st(res({"rows": [u512]}), res({"rows": [u520]})), ["changed"])
        self.assertEqual(st(res({"rows": [r0, u512]}), res({"rows": [u512]})), ["fixed", "unchanged"])
        self.assertEqual(st(res({"rows": []}), res({"rows": [r0]})), ["new"])
        self.assertEqual(st(res({"rows": [u512]}), res({"error": S67["unjudged"]["error"]})), ["unknown"])


if __name__ == "__main__":
    unittest.main()
