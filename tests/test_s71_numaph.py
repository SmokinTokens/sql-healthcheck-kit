"""S71: automatic soft-NUMA disabled not 0, or PH timeout not 60, or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake sys.configurations
table (attached as schema "sys"). This proves the row filter, the range read from each row's own
minimum and maximum, the pending and note columns and the fail-closed unknown row, not SQL Server
execution. Lab proof 45 checks the reader's rows against sa's own read on a real container.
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

S71 = next(c for c in SERVER_CHECKS if c["id"] == "S71")
NUMA, PH = "automatic soft-NUMA disabled", "PH timeout (s)"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_NUMA_DEFAULT = "automatic soft-NUMA in use (0); the configured value is not in use yet"
NOTE_NUMA_OFF = ("automatic soft-NUMA is off (1 in use): if a hardware NUMA node or socket has more than eight "
                 "physical cores, SQL Server does not split it into smaller soft-NUMA nodes at startup, which can "
                 "concentrate scheduler and memory contention on that node; no effect with eight or fewer cores "
                 "per node; manual soft-NUMA (registry) needs it off; may be deliberate")
NOTE_PH_DEFAULT = "default 60 in use; the configured value is not in use yet"


def note_ph(secs):
    if secs < 60:
        return ("the full-text protocol handler waits " + str(secs) + " second(s), less than the default 60, to "
                "connect to a database before it reports a time-out for the row (the full-text gatherer retries "
                "it later), so slow connections can cause more time-outs during full-text population; only "
                "matters where full-text indexes are populated; may be deliberate")
    return ("the full-text protocol handler waits " + str(secs) + " second(s), more than the default 60, to "
            "connect to a database before it reports a time-out for the row; Microsoft suggests a higher value "
            "when connections time out because of temporary network issues; only matters where full-text "
            "indexes are populated; may be deliberate")


NOTE_UNK = ("unknown: automatic soft-NUMA disabled or PH timeout (s) has no single sys.configurations row, or a "
            "value outside the minimum and maximum on its own row, or no is_dynamic 0 or 1")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", NOTE_UNK]
# Ranges as the Learn server configuration options table gives them; the check reads them from the row.
NUMA_RANGE, PH_RANGE = (0, 1), (1, 3600)


def run(numa=(0, 0), ph=(60, 60), numa_dyn=0, ph_dyn=1, numa_range=NUMA_RANGE, ph_range=PH_RANGE, skip=(),
        extra=()):
    """Each option is (value_in_use, value). skip leaves an option out; extra adds raw rows
    (name, value, value_in_use, is_dynamic, minimum, maximum)."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)")
        # Neighbouring options other checks own; S71 must never read them.
        con.execute("INSERT INTO sys.configurations VALUES ('max degree of parallelism', 0, 0, 1, 0, 32767)")
        con.execute("INSERT INTO sys.configurations VALUES ('affinity mask', 0, 0, 1, -2147483648, 2147483647)")
        con.execute("INSERT INTO sys.configurations VALUES ('remote login timeout (s)', 10, 10, 1, 0, 2147483647)")
        for name, (iu, cfg), dyn, (lo, hi) in ((NUMA, numa, numa_dyn, numa_range), (PH, ph, ph_dyn, ph_range)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", (name, cfg, iu, dyn, lo, hi))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)", row)
        rows = [[str(v) for v in r] for r in con.execute(S71["sql"]).fetchall()]
    # SQLite orders ORDER BY 1 by binary text ('PH' before 'automatic'); SQL Server's usual
    # case-insensitive collation does not. Order case-insensitively, as the lab assert does.
    return sorted(rows, key=lambda r: r[0].lower())


def nrow(iu, cfg, pending, note):
    return [NUMA, str(iu), str(cfg), "0", pending, note]


def prow(iu, cfg, pending, note):
    return [PH, str(iu), str(cfg), "60", pending, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        # A lookalike name is not the option.
        self.assertEqual(run(extra=[("PH timeout", 120, 120, 1, 1, 3600)]), [])
        self.assertEqual(run(extra=[("automatic soft-NUMA disabled ", 1, 1, 0, 0, 1)]), [])

    def test_lab_fixture(self):
        # Lab proof 45: automatic soft-NUMA disabled 1 configured (static, 0 in use), PH timeout 120.
        self.assertEqual(run(numa=(0, 1), ph=(120, 120)), [
            nrow(0, 1, RESTART, NOTE_NUMA_DEFAULT),
            prow(120, 120, "none", note_ph(120)),
        ])

    def test_soft_numa_off_in_use(self):
        self.assertEqual(run(numa=(1, 1)), [nrow(1, 1, "none", NOTE_NUMA_OFF)])
        # Off in use, configured back to 0: still listed, pending the restart.
        self.assertEqual(run(numa=(1, 0)), [nrow(1, 0, RESTART, NOTE_NUMA_OFF)])
        # A dynamic row would say RECONFIGURE (the column follows is_dynamic, never a fixed text).
        self.assertEqual(run(numa=(0, 1), numa_dyn=1), [nrow(0, 1, RECONF, NOTE_NUMA_DEFAULT)])

    def test_ph_timeout_notes_and_boundaries(self):
        self.assertEqual(run(ph=(1, 1)), [prow(1, 1, "none", note_ph(1))])
        self.assertEqual(run(ph=(59, 59)), [prow(59, 59, "none", note_ph(59))])
        self.assertEqual(run(ph=(61, 61)), [prow(61, 61, "none", note_ph(61))])
        self.assertEqual(run(ph=(3600, 3600)), [prow(3600, 3600, "none", note_ph(3600))])

    def test_ph_pending_both_ways(self):
        self.assertEqual(run(ph=(60, 120)), [prow(60, 120, RECONF, NOTE_PH_DEFAULT)])
        self.assertEqual(run(ph=(120, 60)), [prow(120, 60, RECONF, note_ph(120))])
        self.assertEqual(run(ph=(60, 120), ph_dyn=0), [prow(60, 120, RESTART, NOTE_PH_DEFAULT)])

    def test_range_comes_from_the_row(self):
        # A wider maximum on the row is accepted; a value just past the row's own maximum is not judged.
        self.assertEqual(run(ph=(5000, 5000), ph_range=(1, 86400)), [prow(5000, 5000, "none", note_ph(5000))])
        self.assertEqual(run(ph=(3601, 3601)), [UNKNOWN])
        self.assertEqual(run(ph=(0, 0)), [UNKNOWN])
        self.assertEqual(run(numa=(2, 2)), [UNKNOWN])
        # NULL minimum or maximum: not judged.
        self.assertEqual(run(ph=(120, 120), ph_range=(None, 3600)), [UNKNOWN])
        self.assertEqual(run(numa=(1, 1), numa_range=(0, None)), [UNKNOWN])

    def test_unknown_when_is_dynamic_null_or_odd(self):
        # is_dynamic decides the pending column, so NULL or a value other than 0/1 is not judged, at the
        # defaults and with a change waiting, for each option.
        for dyn in (None, 2, -1):
            self.assertEqual(run(numa_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(ph_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(numa=(0, 1), numa_dyn=dyn), [UNKNOWN], dyn)
            self.assertEqual(run(ph=(60, 120), ph_dyn=dyn), [UNKNOWN], dyn)
            # The other, valid option is still listed next to the unknown row.
            self.assertEqual(run(numa=(0, 1), ph=(120, 120), ph_dyn=dyn),
                             [UNKNOWN, nrow(0, 1, RESTART, NOTE_NUMA_DEFAULT)], dyn)
        for kw in ({"numa_dyn": None}, {"ph_dyn": None}):
            res = run_check(Conn(run(**kw)), S71, "master")
            self.assertEqual(res, {"error": S71["unjudged"]["error"]}, kw)

    def test_unknown_when_missing(self):
        for name in (NUMA, PH):
            self.assertEqual(run(skip=(name,)), [UNKNOWN], name)
        self.assertEqual(run(skip=(NUMA, PH)), [UNKNOWN])
        # A valid row of the other option is still listed next to the unknown row.
        self.assertEqual(run(skip=(NUMA,), ph=(120, 120)), [UNKNOWN, prow(120, 120, "none", note_ph(120))])

    def test_unknown_when_out_of_range(self):
        for kw in ({"numa": (-1, 0)}, {"numa": (0, 2)}, {"ph": (0, 60)}, {"ph": (60, 3601)}):
            rows = run(**kw)
            self.assertIn(UNKNOWN, rows, kw)
            # The out-of-range option itself is never listed as a judged row.
            self.assertEqual([r for r in rows if r != UNKNOWN], [], kw)

    def test_unknown_when_duplicate_or_null(self):
        # A valid row plus an out-of-range, NULL or second valid duplicate must not pass clean.
        for extra in ([(NUMA, 5, 5, 0, 0, 1)], [(NUMA, None, None, 0, 0, 1)], [(NUMA, 0, 0, 0, 0, 1)],
                      [(PH, 9999, 9999, 1, 1, 3600)], [(PH, None, None, 1, 1, 3600)], [(PH, 60, 60, 1, 1, 3600)]):
            self.assertIn(UNKNOWN, run(extra=extra), extra)
        self.assertEqual(run(skip=(PH,), extra=[(PH, None, None, 1, 1, 3600)]), [UNKNOWN])

    def test_ordered_by_option(self):
        rows = run(numa=(1, 1), ph=(120, 120))
        self.assertEqual([r[0] for r in rows], [NUMA, PH])

    def test_run_check_turns_unknown_into_not_judged(self):
        res = run_check(Conn(run(skip=(PH,))), S71, "master")
        self.assertEqual(res, {"error": S71["unjudged"]["error"]})
        res = run_check(Conn(run(ph=(120, 120))), S71, "master")
        self.assertNotIn("error", res)
        self.assertEqual(len(res["rows"]), 1)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(S71["cols"], ["option", "value_in_use", "configured", "default_value", "pending", "note"])
        self.assertEqual(S71["severity"], "low")
        self.assertEqual(S71["area"], "Configuration")
        self.assertIn(S71["area"], AREA_RANK)
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S71") + 1], "S72")
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        guard(S71["sql"])

    def test_reads_only_configurations(self):
        sources = set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S71["sql"]))
        self.assertEqual(sources, {"sys.configurations"})
        for word in ("sp_configure", "RECONFIGURE ", "EXEC", "INSERT INTO", "ALTER ", "dm_os_"):
            self.assertNotIn(word, S71["sql"].replace("RECONFIGURE'", ""))
        # No hard-coded range: the BETWEEN bounds are the row's own minimum and maximum.
        for bound in re.findall(r"BETWEEN (\S+) AND (\S+)", S71["sql"]):
            self.assertTrue(all("lo" in b or "hi" in b or "minimum" in b or "maximum" in b for b in bound), bound)

    def test_options_not_repeated_from_other_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S71":
                for name in ("soft-NUMA disabled", "PH timeout"):
                    self.assertNotIn(name, c["sql"], c["id"])
        for other in ("max degree of parallelism", "affinity mask", "remote login timeout"):
            self.assertNotIn(other, S71["sql"], other)

    def test_compare_key_and_impact(self):
        self.assertEqual(KEY_COLS["S71"], ["option"])
        self.assertNotIn("S71", CAPPED)
        text = IMPACT["S71"]
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 220)
        self.assertIn("check each with its owner", text)
        # IMPACT describes the settings, so it stays true for pending, in-use and unknown rows: no claim that
        # soft-NUMA is off or that full-text connections fail.
        for word in ("fail", "is off", "contention", "slow"):
            self.assertNotIn(word, text, word)
        for phrase in ("Automatic soft-NUMA disabled sets whether SQL Server splits large NUMA nodes at startup",
                       "PH timeout sets how long full-text indexing waits to connect", "may still be pending"):
            self.assertIn(phrase, text, phrase)

    def test_compare_pending_change_is_changed(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S71"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-07 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(res(before), res(after))["items"] if x["check"] == "S71")
        pend = nrow(0, 1, RESTART, NOTE_NUMA_DEFAULT)
        done = nrow(1, 1, "none", NOTE_NUMA_OFF)
        p = prow(120, 120, "none", note_ph(120))
        self.assertEqual(st([pend], [done]), ["changed"])
        self.assertEqual(st([pend, p], [done]), ["changed", "fixed"])
        self.assertEqual(st([], [p]), ["new"])

    def test_fix_is_conservative(self):
        fix = re.sub(r"\s+", " ", S71["fix"])
        for phrase in ("ask the server owner why", "record the current value and value in use first",
                       "agreed window", "Do not change it only because it is listed",
                       "manual soft-NUMA set in the registry needs automatic soft-NUMA off",
                       "applied at the next service start, including an unplanned restart",
                       "stop SQL Server Agent, run ALTER SERVER CONFIGURATION SET SOFTNUMA ON",
                       "restart the SQL Server service, then start SQL Server Agent",
                       "matters only when a hardware NUMA node or socket has more than eight physical cores",
                       "only where full-text indexes are populated", "Check the full-text crawl logs",
                       "advanced option", "Change one option at a time"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner why"), fix.index("ALTER SERVER CONFIGURATION"))
        self.assertLess(fix.index("record the current value and value in use first"),
                        fix.index("ALTER SERVER CONFIGURATION"))
        self.assertLess(fix.index("Check the full-text crawl logs"), fix.index("sp_configure 'PH timeout (s)'"))
        # Never advise forcing an immediate restart or removing anything, and never sp_configure for soft-NUMA
        # (Learn: change it with ALTER SERVER CONFIGURATION).
        for bad in ("WITH OVERRIDE", "SHUTDOWN", "restart now", "immediately", "DROP ", "Remove ",
                    "sp_configure 'automatic soft-NUMA"):
            self.assertNotIn(bad, fix, bad)

    def test_readme(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S71 | `automatic soft-NUMA disabled` not 0", readme)
        for phrase in ("S71 (low) reads the server options", "Lab proof 45", "lab/seed-numaph.sql",
                       "lab/assert-numaph.py", "The sample report shows the lab result: S71 lists",
                       f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", "stored as a check error (not judged)"):
            self.assertIn(phrase, readme, phrase)

    def test_sample_has_real_s71_result(self):
        # Lab run 2026-12-07 (proof 45): soft-NUMA disabled pending restart, PH timeout 120.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s71 = json.load(f)["results"]["server"]["S71"]
        self.assertNotIn("error", s71)
        self.assertEqual([(r[0], r[1], r[2]) for r in s71["rows"]], [('automatic soft-NUMA disabled', '0', '1'), ('PH timeout (s)', '120', '120')])

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("S71", text)
        self.assertNotIn("soft-NUMA", text)
        self.assertNotIn("PH timeout", text)


if __name__ == "__main__":
    unittest.main()
