"""S68: default language away from 0 (us_english) or two digit year cutoff away from 2049, or a change
waiting.

Offline proof only. The shipped SQL text is run unchanged on SQLite against fake sys.configurations
and sys.syslanguages tables (attached as schema "sys"). This proves the row filter, the language
labels, the pending and note columns and the fail-closed unknown row, not SQL Server execution.
Lab proof 42 checks the reader's rows against sa's own read on a real container.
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
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CAPPED, KEY_COLS, compare  # noqa: E402
from sqlhc.runner import SEP, guard, run_check  # noqa: E402
from sqlhc.summary import AREA_RANK, IMPACT  # noqa: E402

S68 = next(c for c in SERVER_CHECKS if c["id"] == "S68")
LANG, YEAR = "default language", "two digit year cutoff"
RECONF = "configured value waits for RECONFIGURE"
RESTART = "configured value waits for a service restart (static option)"
NOTE_LANG_DEFAULT = ("us_english (0) in use; the configured language is not in use yet; once applied, logins "
                     "created afterwards without DEFAULT_LANGUAGE get it")
NOTE_LANG_SET = ("logins created without DEFAULT_LANGUAGE get this language; it sets their date format and first "
                 "day of the week and the language of server messages, so a date string such as 01/02/2026 can "
                 "convert to another date than on a us_english server; existing logins keep their own language "
                 "and a client can set another per session; may be deliberate")
NOTE_YEAR_DEFAULT = "default 2049 in use; the configured value is not in use yet"


def note_year(iu):
    return (f"two-digit years in date strings convert to years {iu - 99} to {iu} (default 2049: 1950 to 2049), so "
            "the same string can give another century than on a default server; Microsoft recommends four-digit "
            "years; may be deliberate, for example to match OLE Automation clients, which use 2030")


NOTE_UNK = ("unknown: default language or two digit year cutoff has no single sys.configurations row, or a "
            "value outside its documented range")
UNKNOWN = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown", NOTE_UNK]
LANGS = [(0, "English", "mdy", 7), (1, "German", "dmy", 1), (2, "French", "dmy", 1),
         (23, "British English", "dmy", 1)]
BRIT = "British English (langid 23, dateformat dmy, datefirst 1)"
ENG = "English (langid 0, dateformat mdy, datefirst 7)"


def run(lang=(0, 0), year=(2049, 2049), dyn=1, skip=(), extra=(), langs=LANGS):
    """lang/year are (value_in_use, value). skip leaves an option out; extra adds raw rows."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                    "is_dynamic INTEGER)")
        con.execute("CREATE TABLE sys.syslanguages (langid INTEGER, alias TEXT, dateformat TEXT, datefirst INTEGER)")
        for row in langs:
            con.execute("INSERT INTO sys.syslanguages VALUES (?, ?, ?, ?)", row)
        con.execute("INSERT INTO sys.configurations VALUES ('user options', 512, 512, 1)")
        con.execute("INSERT INTO sys.configurations VALUES ('cursor threshold', 1000, 1000, 1)")
        for name, (iu, cfg) in ((LANG, lang), (YEAR, year)):
            if name not in skip:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", (name, cfg, iu, dyn))
        for row in extra:
            con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", row)
        return [[str(v) for v in r] for r in con.execute(S68["sql"]).fetchall()]


def langrow(iu, cfg, lab_iu, lab_cfg, pending, note):
    return [LANG, str(iu), str(cfg), "0", lab_iu, lab_cfg, pending, note]


def yearrow(iu, cfg, pending, note):
    return [YEAR, str(iu), str(cfg), "2049", "n/a", "n/a", pending, note]


class Conn:
    def __init__(self, rows):
        self.out = "\n".join(SEP.join(r) for r in rows) + f"\n\n({len(rows)} rows affected)\n"

    def query(self, sql, db):
        return 0, self.out, ""


class SqlTests(unittest.TestCase):
    def test_defaults_list_nothing(self):
        self.assertEqual(run(), [])
        # The other options in the fake table (user options, cursor threshold) are never read.
        self.assertEqual(run(extra=[("default language ", 5, 5, 1)]), [])

    def test_lab_fixture(self):
        # Lab proof 42: default language 23 (British English) and two digit year cutoff 2030.
        self.assertEqual(run(lang=(23, 23), year=(2030, 2030)), [
            langrow(23, 23, BRIT, BRIT, "none", NOTE_LANG_SET),
            yearrow(2030, 2030, "none", note_year(2030)),
        ])

    def test_language_only(self):
        self.assertEqual(run(lang=(2, 2)), [
            langrow(2, 2, "French (langid 2, dateformat dmy, datefirst 1)",
                    "French (langid 2, dateformat dmy, datefirst 1)", "none", NOTE_LANG_SET)])

    def test_language_pending_both_ways(self):
        self.assertEqual(run(lang=(0, 23)), [langrow(0, 23, ENG, BRIT, RECONF, NOTE_LANG_DEFAULT)])
        self.assertEqual(run(lang=(23, 0)), [langrow(23, 0, BRIT, ENG, RECONF, NOTE_LANG_SET)])
        self.assertEqual(run(lang=(0, 23), dyn=0), [langrow(0, 23, ENG, BRIT, RESTART, NOTE_LANG_DEFAULT)])

    def test_language_not_visible_shows_langid(self):
        rows = run(lang=(30, 30), langs=[(0, "English", "mdy", 7)])
        lab = "langid 30 (no sys.syslanguages row visible)"
        self.assertEqual(rows, [langrow(30, 30, lab, lab, "none", NOTE_LANG_SET)])
        rows = run(lang=(23, 23), langs=[])
        lab = "langid 23 (no sys.syslanguages row visible)"
        self.assertEqual(rows, [langrow(23, 23, lab, lab, "none", NOTE_LANG_SET)])

    def test_year_only_and_boundaries(self):
        self.assertEqual(run(year=(2030, 2030)), [yearrow(2030, 2030, "none", note_year(2030))])
        self.assertEqual(run(year=(2050, 2050)), [yearrow(2050, 2050, "none", note_year(2050))])
        self.assertEqual(run(year=(1753, 1753)), [yearrow(1753, 1753, "none", note_year(1753))])
        self.assertEqual(run(year=(9999, 9999)), [yearrow(9999, 9999, "none", note_year(9999))])
        self.assertEqual(run(year=(2048, 2048))[0][7][:60], note_year(2048)[:60])
        self.assertIn("1949 to 2048", run(year=(2048, 2048))[0][7])

    def test_year_pending_both_ways(self):
        self.assertEqual(run(year=(2049, 2030)), [yearrow(2049, 2030, RECONF, NOTE_YEAR_DEFAULT)])
        self.assertEqual(run(year=(2030, 2049)), [yearrow(2030, 2049, RECONF, note_year(2030))])
        self.assertEqual(run(year=(2049, 2030), dyn=0), [yearrow(2049, 2030, RESTART, NOTE_YEAR_DEFAULT)])

    def test_unknown_when_missing(self):
        self.assertEqual(run(skip=(LANG,)), [UNKNOWN])
        self.assertEqual(run(skip=(YEAR,)), [UNKNOWN])
        self.assertEqual(run(skip=(LANG, YEAR)), [UNKNOWN])
        # A valid row of the other option is still listed next to the unknown row.
        self.assertEqual(run(skip=(LANG,), year=(2030, 2030)),
                         [UNKNOWN, yearrow(2030, 2030, "none", note_year(2030))])

    def test_unknown_when_out_of_range(self):
        for lang, year in (((-1, 0), (2049, 2049)), ((0, 10000), (2049, 2049)), ((0, 0), (1752, 2049)),
                           ((0, 0), (2049, 10000)), ((0, 0), (0, 0))):
            rows = run(lang=lang, year=year)
            self.assertIn(UNKNOWN, rows, (lang, year))
            # The out-of-range option itself is never listed as a judged row.
            for r in rows:
                if r[0] == LANG:
                    self.assertTrue(0 <= int(r[1]) <= 9999 and 0 <= int(r[2]) <= 9999)
                if r[0] == YEAR:
                    self.assertTrue(1753 <= int(r[1]) <= 9999 and 1753 <= int(r[2]) <= 9999)

    def test_unknown_when_duplicate_or_null(self):
        # A valid row plus an out-of-range, NULL or second valid duplicate must not pass clean.
        for extra in ([(LANG, 99999, 99999, 1)], [(LANG, None, None, 1)], [(LANG, 0, 0, 1)],
                      [(YEAR, 1, 1, 1)], [(YEAR, None, None, 1)], [(YEAR, 2049, 2049, 1)]):
            rows = run(extra=extra)
            self.assertIn(UNKNOWN, rows, extra)
        self.assertEqual(run(skip=(LANG,), extra=[(LANG, None, None, 1)]), [UNKNOWN])

    def test_ordered_by_option(self):
        rows = run(lang=(1, 1), year=(2030, 2030), skip=())
        self.assertEqual([r[0] for r in rows], [LANG, YEAR])

    def test_run_check_turns_unknown_into_not_judged(self):
        res = run_check(Conn(run(skip=(YEAR,))), S68, "master")
        self.assertEqual(res, {"error": S68["unjudged"]["error"]})
        res = run_check(Conn(run(lang=(23, 23))), S68, "master")
        self.assertNotIn("error", res)
        self.assertEqual(len(res["rows"]), 1)


class CatalogTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(S68["cols"], ["option", "value_in_use", "configured", "default_value",
                                       "language_in_use", "language_configured", "pending", "note"])
        self.assertEqual(S68["severity"], "low")
        self.assertEqual(S68["area"], "Configuration")
        self.assertIn(S68["area"], AREA_RANK)
        self.assertIn("S68", [c["id"] for c in SERVER_CHECKS])
        self.assertEqual(len({c["id"] for c in SERVER_CHECKS + DB_CHECKS}), len(SERVER_CHECKS + DB_CHECKS))
        guard(S68["sql"])

    def test_reads_only_configurations_and_syslanguages(self):
        sources = set(re.findall(r"FROM\s+(sys\.[a-z_]+)", S68["sql"]))
        self.assertEqual(sources, {"sys.configurations", "sys.syslanguages"})
        for word in ("sp_configure", "RECONFIGURE ", "EXEC", "INSERT", "UPDATE", "server_principals"):
            self.assertNotIn(word, S68["sql"].replace("RECONFIGURE'", ""))

    def test_options_not_repeated_from_other_checks(self):
        for c in SERVER_CHECKS:
            if c["id"] != "S68":
                self.assertNotIn("'default language'", c["sql"], c["id"])
                self.assertNotIn("'two digit year cutoff'", c["sql"], c["id"])

    def test_compare_key_and_impact(self):
        self.assertEqual(KEY_COLS["S68"], ["option"])
        self.assertNotIn("S68", CAPPED)
        text = IMPACT["S68"]
        self.assertTrue(text.endswith("."))
        self.assertLessEqual(len(text), 220)
        self.assertIn("may be deliberate", text)

    def test_compare_pending_change_is_changed(self):
        def res(rows):
            server = {c["id"]: {"rows": []} for c in SERVER_CHECKS}
            server["S68"] = {"rows": rows}
            return {"tool": "sqlhc", "version": "x", "server": "lab", "started": "2026-12-06 09:00:00",
                    "secs": 1, "dbs": [], "skipped_dbs": [],
                    "results": {"server": server, "db": {}}, "full_query_text": False}

        def st(before, after):
            return sorted(x["status"] for x in compare(res(before), res(after))["items"] if x["check"] == "S68")
        pend = yearrow(2049, 2030, RECONF, NOTE_YEAR_DEFAULT)
        done = yearrow(2030, 2030, "none", note_year(2030))
        lang = langrow(23, 23, BRIT, BRIT, "none", NOTE_LANG_SET)
        self.assertEqual(st([pend], [done]), ["changed"])
        self.assertEqual(st([pend, lang], [done]), ["changed", "fixed"])
        self.assertEqual(st([], [lang]), ["new"])

    def test_fix_is_conservative(self):
        fix = re.sub(r"\s+", " ", S68["fix"])
        for phrase in ("ask the server owner why", "record the current value and value in use first",
                       "agreed window", "test against the real applications first",
                       "existing logins keep their own language", "does not change existing logins",
                       "four-digit years", "yyyymmdd", "ALTER LOGIN ... WITH DEFAULT_LANGUAGE",
                       "advanced option", "without a restart"):
            self.assertIn(phrase, fix, phrase)
        self.assertLess(fix.index("ask the server owner why"), fix.index("sp_configure '<option>'"))
        self.assertNotIn("WITH OVERRIDE", fix)

    def test_readme(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("| S68 | `default language` away from the default 0 (us_english)", readme)
        for phrase in ("S68 (low) reads the server options", "Lab proof 42", "lab/seed-datelang.sql",
                       "lab/assert-datelang.py", "The sample report shows the lab result: S68 lists",
                       f"{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks", "stored as a check error (not judged)"):
            self.assertIn(phrase, readme, phrase)

    def test_sample_has_real_s68_result(self):
        # Lab run 2026-12-06 (proof 42): default language 23 (British English), year cutoff 2030.
        import json
        with open(os.path.join(ROOT, "docs", "sample-results.json"), encoding="utf-8") as f:
            s68 = json.load(f)["results"]["server"]["S68"]
        self.assertNotIn("error", s68)
        self.assertEqual([(r[0], r[1], r[2]) for r in s68["rows"]],
                         [("default language", "23", "23"), ("two digit year cutoff", "2030", "2030")])


if __name__ == "__main__":
    unittest.main()
