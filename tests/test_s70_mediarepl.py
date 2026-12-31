"""S70: max text repl size not 65536, or media retention not 0, or a change waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against a fake sys.configurations
table (attached as schema "sys"). This proves the row filter, the pending and note columns and the
fail-closed unknown row, not SQL Server execution. Lab proof 44 checks the reader's rows against sa's
own read on a real container.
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

S70 = next(c for c in SERVER_CHECKS if c["id"] == "S70")
REPL, MEDIA = "max text repl size (B)", "media retention"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_REPL_DEFAULT = "default 65536 in use; the configured value is not in use yet"
NOTE_REPL_UNLIMITED = ("no size limit (-1) other than the data type's for LOB data one INSERT, UPDATE, WRITETEXT "
                       "or UPDATETEXT adds to a replicated or captured column; applies to transactional "
                       "replication and change data capture only; may be deliberate")
NOTE_REPL_LOW = ("below the default 65536 bytes: one INSERT, UPDATE, WRITETEXT or UPDATETEXT that adds more LOB "
                 "data than this to a replicated or captured column fails (Msg 7139); applies to transactional "
                 "replication and change data capture only; may be deliberate")
NOTE_REPL_HIGH = ("above the default 65536 bytes: one INSERT, UPDATE, WRITETEXT or UPDATETEXT can add up to this "
                  "much LOB data to a replicated or captured column; applies to transactional replication and "
                  "change data capture only; may be deliberate")
NOTE_MEDIA_DEFAULT = "default 0 (no retention) in use; the configured value is not in use yet"


def note_media(days):
    return ("backup sets written without RETAINDAYS or EXPIREDATE expire " + str(days) + " day(s) after the "
            "backup; until then a BACKUP WITH INIT onto the same media stops instead of overwriting them unless "
            "it uses SKIP or FORMAT, so a scheduled job that reuses a backup file can fail; appending (NOINIT) "
            "is not stopped; may be deliberate")


NOTE_UNK = ("unknown: max text repl size (B) or media retention has no single sys.configurations row, or a value "
            "outside its documented range")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", NOTE_UNK]
MAXINT = 2147483647


def run(repl=(65536, 65536), media=(0, 0), dyn=1, skip=(), extra=()):
    """Each option is (value_in_use, value). skip leaves an option out; extra adds raw rows."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        # Neighbouring options other checks own; S70 must never read them.
        con.execute("INSERT INTO sys.configurations VALUES ('backup compression default', 0, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('backup checksum default', 0, 0, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('max server memory (MB)', 4096, 4096, 1)")
        for name, (iu, cfg) in ((REPL, repl), (MEDIA, media)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (name, cfg, iu, dyn))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S70["sql"]).fetchall()]


def rrow(iu, cfg, pending, note):
    return [REPL, str(iu), str(cfg), "65536", pending, note]


def mrow(iu, cfg, pending, note):
    return [MEDIA, str(iu), str(cfg), "0", pending, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        # A lookalike name is not the option.
        self.assertEqual(run(extra=[("media retention ", 7, 7, 1)]), [])

    def test_lab_fixture(self):
        # Lab proof 44: max text repl size -1, media retention 7.
        self.assertEqual(run(repl=(-1, -1), media=(7, 7)), [
            rrow(-1, -1, "none", NOTE_REPL_UNLIMITED),
            mrow(7, 7, "none", note_media(7)),
        ])

    def test_repl_size_notes_and_boundaries(self):
        self.assertEqual(run(repl=(0, 0)), [rrow(0, 0, "none", NOTE_REPL_LOW)])
        self.assertEqual(run(repl=(65535, 65535)), [rrow(65535, 65535, "none", NOTE_REPL_LOW)])
        self.assertEqual(run(repl=(65537, 65537)), [rrow(65537, 65537, "none", NOTE_REPL_HIGH)])
        self.assertEqual(run(repl=(MAXINT, MAXINT)), [rrow(MAXINT, MAXINT, "none", NOTE_REPL_HIGH)])

    def test_media_boundaries(self):
        self.assertEqual(run(media=(1, 1)), [mrow(1, 1, "none", note_media(1))])
        self.assertEqual(run(media=(365, 365)), [mrow(365, 365, "none", note_media(365))])

    def test_pending_both_ways(self):
        self.assertEqual(run(repl=(65536, -1)), [rrow(65536, -1, RECONF, NOTE_REPL_DEFAULT)])
        self.assertEqual(run(repl=(-1, 65536)), [rrow(-1, 65536, RECONF, NOTE_REPL_UNLIMITED)])
        self.assertEqual(run(media=(0, 7)), [mrow(0, 7, RECONF, NOTE_MEDIA_DEFAULT)])
        self.assertEqual(run(media=(7, 0)), [mrow(7, 0, RECONF, note_media(7))])
        self.assertEqual(run(media=(0, 7), dyn=0), [mrow(0, 7, RESTART, NOTE_MEDIA_DEFAULT)])

    def test_unknown_when_missing(self):
        for name in (REPL, MEDIA):
            self.assertEqual(run(skip=(name,)), [UNKNOWN], name)
        self.assertEqual(run(skip=(REPL, MEDIA)), [UNKNOWN])
        # A valid row of the other option is still listed next to the unknown row.
        self.assertEqual(run(skip=(REPL,), media=(7, 7)), [UNKNOWN, mrow(7, 7, "none", note_media(7))])

    def test_unknown_when_out_of_range(self):
        for kw in ({"repl": (-2, 65536)}, {"repl": (65536, MAXINT + 1)}, {"media": (366, 0)},
                   {"media": (0, -1)}):
            rows = run(**kw)
            self.assertIn(UNKNOWN, rows, kw)
            # The out-of-range option itself is never listed as a judged row.
            self.assertEqual([r for r in rows if r != UNKNOWN], [], kw)

    def test_unknown_when_duplicate_or_null(self):
        # A valid row plus an out-of-range, NULL or second valid duplicate must not pass clean.
        for extra in ([(REPL, -5, -5, 1)], [(REPL, None, None, 1)], [(REPL, 65536, 65536, 1)],
                      [(MEDIA, 999, 999, 1)], [(MEDIA, None, None, 1)], [(MEDIA, 0, 0, 1)]):
            self.assertIn(UNKNOWN, run(extra=extra), extra)
        self.assertEqual(run(skip=(MEDIA,), extra=[(MEDIA, None, None, 1)]), [UNKNOWN])

    def test_ordered_by_option(self):
        rows = run(repl=(-1, -1), media=(7, 7))
        self.assertEqual([r[0] for r in rows], [REPL, MEDIA])

    def test_run_check_turns_unknown_into_not_judged(self):
        res = run_check(Conn(run(skip=(MEDIA,))), S70, "master")
        self.assertEqual(res, {"error": S70["unjudged"]["error"]})
        res = run_check(Conn(run(media=(7, 7))), S70, "master")
        self.assertNotIn("error", res)
        self.assertEqual(len(res["rows"]), 1)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(S70["cols"], ["option", "value_in_use", "configured", "default_value", "pending", "note"])
        self.assertEqual(S70["severity"], "low")
        self.assertEqual(S70["area"], "Configuration")
        self.assertIn(S70["area"], AREA_RANK)
        ids = [c["id"] for c in SERVER_CHECKS]
        self.assertEqual(ids[ids.index("S70") + 1], "S71")
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        guard(S70["sql"])

    def test_reads_only_configurations(self):
        sources = set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S70["sql"]))
        self.assertEqual(sources, {"sys.configurations"})
        for word in ("sp_configure", "RECONFIGURE ", "EXEC", "INSERT INTO", "msdb", "backupset"):
            self.assertNotIn(word, S70["sql"].replace("RECONFIGURE'", ""))

    def test_options_not_repeated_from_other_checks(self):
        for c in SERVER_CHECKS + DB_CHECKS:
            if c["id"] != "S70":
                for name in ("max text repl size", "media retention"):
                    self.assertNotIn(name, c["sql"], c["id"])
        for other in ("backup compression default", "backup checksum default", "max server memory"):
            self.assertNotIn(other, S70["sql"], other)

    def test_compare_key_and_impact(self):
        self.assertEqual(KEY_COLS["S70"], ["option"])
        self.assertNotIn("S70", CAPPED)
        text = IMPACT["S70"]
        self.assertTrue(text.endswith("."))
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 220)
        self.assertIn("check each with its owner", text)
        # IMPACT describes the settings, so it stays true for pending, -1, below- and above-default rows:
        # no outcome claim such as "fail" (false for -1 and for a pending row).
        for word in ("fail", "stop", "can make"):
            self.assertNotIn(word, text, word)
        for phrase in ("Media retention sets the default expiry of new backup sets",
                       "LOB size limit for transactional replication and CDC", "may still be pending"):
            self.assertIn(phrase, text, phrase)

    def test_compare_pending_change_is_changed(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S70"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-07 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(res(before), res(after))["items"] if x["check"] == "S70")
        pend = mrow(0, 7, RECONF, NOTE_MEDIA_DEFAULT)
        done = mrow(7, 7, "none", note_media(7))
        r = rrow(-1, -1, "none", NOTE_REPL_UNLIMITED)
        self.assertEqual(st([pend], [done]), ["changed"])
        self.assertEqual(st([pend, r], [done]), ["changed", "fixed"])
        self.assertEqual(st([], [r]), ["new"])

    def test_fix_is_conservative(self):
        fix = re.sub(r"\s+", " ", S70["fix"])
        for phrase in ("ask the server owner why", "record the current value and value in use first",
                       "agreed window", "Do not add SKIP or FORMAT to a job just to get past the stop",
                       "confirm that copies exist elsewhere", "RETAINDAYS or EXPIREDATE overrides it",
                       "transactional replication and change data capture", "Msg 7139",
                       "advanced option", "without a restart", "Change one option at a time"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner why"), fix.index("sp_configure '<option>'"))
        self.assertLess(fix.index("Do not add SKIP or FORMAT"), fix.index("sp_configure '<option>'"))
        # Never advise removing backups or objects ("deleted" appears only as a stated limit of the setting).
        for bad in ("WITH OVERRIDE", "delete the", "Delete ", "remove ", "Remove ", "DROP "):
            self.assertNotIn(bad, fix, bad)
        self.assertIn("it does not stop files being deleted or replaced outside SQL Server", fix)

    def test_readme(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S70 | `media retention` not 0", readme)
        for phrase in ("S70 (low) reads the server options", "Lab proof 44", "lab/seed-mediarepl.sql",
                       "lab/assert-mediarepl.py", "The sample report shows the lab result: S70 lists",
                       f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", "stored as a check error (not judged)"):
            self.assertIn(phrase, readme, phrase)

    def test_sample_has_real_s70_result(self):
        # Lab run 2026-12-07 (proof 44): max text repl size -1, media retention 7.
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s70 = json.load(f)["results"]["server"]["S70"]
        self.assertNotIn("error", s70)
        self.assertEqual([(r[0], r[1], r[2]) for r in s70["rows"]], [('max text repl size (B)', '-1', '-1'), ('media retention', '7', '7')])

    def test_grant_reader_untouched(self):
        with open(os.path.join(ROOT, "sql", "grant-reader.sql"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("S70", text)
        self.assertNotIn("media retention", text)
        self.assertNotIn("max text repl", text)


if __name__ == "__main__":
    unittest.main()
