"""Offline tests: compare says 'fixed' or 'new' only when the two files can show it.

Covers a dropped or renamed database in S50 and S52, checks this tool does not know,
a server restart between the runs and a cleaned msdb suspect_pages list. Synthetic results only: no SQL Server ran here.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from sqlhc import compare as cmp  # noqa: E402
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import compare, render_markdown  # noqa: E402

KIT = {"version": "0.1.0", "checks_sha256": "a" * 64}


def result(dbs=("Shop",), started="2026-12-01T09:00:00", uptime="5000", kit=KIT, server=None, db=None):
    """One complete, empty run; 'server' and 'db' (for every database) set rows per check."""
    res = {"server": {c["id"]: {"rows": []} for c in SERVER_CHECKS},
           "db": {d: {c["id"]: {"rows": []} for c in DB_CHECKS} for d in dbs}}
    res["server"]["S01"] = {"rows": [["16.0.1", "RTM", "Developer", "4", "16384", uptime]]}
    for cid, rows in (server or {}).items():
        res["server"][cid] = {"rows": rows}
    for cid, rows in (db or {}).items():
        for d in dbs:
            res["db"][d][cid] = {"rows": rows}
    out = {"started": started, "started_utc": f"{started}+00:00", "dbs": list(dbs), "skipped_dbs": [],
           "results": res}
    if kit is not None:
        out["kit"] = dict(kit)
    return out


def items(diff, cid):
    return [x for x in diff["items"] if x["check"] == cid]


def statuses(diff, cid):
    return {(x["before"] or x["after"])[0]: x["status"] for x in items(diff, cid)}


def s50(name):
    return [name, "PARTIAL", "1", "1", "note"]


def s52(name):
    return [name, "database", "1", "1", "note"]


S50_OPTION = ["(server option)", "(instance)", "1", "1", "note"]
S52_OPTION = ["(server option)", "(instance)", "1", "1", "note"]
AFTER = "2026-12-21T09:00:00"  # 480 h after the default first run


class DatabaseRowTests(unittest.TestCase):
    """S50 and S52 name the database in the column 'name', not 'database'."""

    CASES = (("S50", s50, S50_OPTION), ("S52", s52, S52_OPTION))

    def test_dropped_database_is_unknown_not_fixed(self):
        for cid, row, _ in self.CASES:
            with self.subTest(cid=cid):
                diff = compare(result(dbs=("Shop", "Ledger"), server={cid: [row("Ledger")]}),
                               result(started=AFTER))
                self.assertEqual(statuses(diff, cid), {"Ledger": "unknown"})
                self.assertIn("after: database Ledger not checked in this run", items(diff, cid)[0]["reason"])

    def test_renamed_database_is_unknown_on_both_names(self):
        for cid, row, _ in self.CASES:
            with self.subTest(cid=cid):
                diff = compare(result(dbs=("Shop", "Intranet"), server={cid: [row("Intranet")]}),
                               result(dbs=("Shop", "Portal"), started=AFTER, server={cid: [row("Portal")]}))
                self.assertEqual(statuses(diff, cid), {"Intranet": "unknown", "Portal": "unknown"})
                self.assertEqual((diff["counts"]["fixed"], diff["counts"]["new"]), (0, 0))

    def test_unreadable_database_list_is_unknown(self):
        for cid, row, _ in self.CASES:
            with self.subTest(cid=cid):
                after = result(dbs=(), started=AFTER)
                after["results"]["server"]["DBLIST"] = {"error": "denied"}
                diff = compare(result(server={cid: [row("Shop")]}), after)
                self.assertEqual(statuses(diff, cid), {"Shop": "unknown"})

    def test_database_checked_in_both_runs_can_still_be_fixed_or_new(self):
        for cid, row, _ in self.CASES:
            with self.subTest(cid=cid):
                on, off = result(server={cid: [row("Shop")]}), result(started=AFTER)
                self.assertEqual(statuses(compare(on, off), cid), {"Shop": "fixed"})
                on["started"], off["started"] = off["started"], on["started"]
                self.assertEqual(statuses(compare(off, on), cid), {"Shop": "new"})

    def test_server_option_row_is_not_a_database(self):
        for cid, _, option in self.CASES:
            with self.subTest(cid=cid):
                diff = compare(result(server={cid: [option]}), result(started=AFTER))
                self.assertEqual(statuses(diff, cid), {"(server option)": "fixed"})


class UnknownCheckTests(unittest.TestCase):
    def test_check_not_in_this_tool_is_listed_as_unknown(self):
        for side in ("before", "after", "both"):
            with self.subTest(side=side):
                before, after = result(), result(started=AFTER)
                for name, data in (("before", before), ("after", after)):
                    if side in (name, "both"):
                        data["results"]["server"]["S999"] = {"rows": [["a"], ["b"]]}
                        data["results"]["db"]["Shop"]["D999"] = {"error": "denied"}
                diff = compare(before, after)
                got = items(diff, "S999") + items(diff, "D999")
                self.assertEqual([(x["status"], x["scope"]) for x in got],
                                 [("unknown", "(instance)"), ("unknown", "Shop")])
                self.assertEqual(diff["counts"]["unknown"], 2)
                for name in ("before", "after"):
                    (self.assertIn if side in (name, "both") else self.assertNotIn)(name + ": ", got[0]["reason"])
                self.assertIn("2 row(s)", got[0]["reason"])
                self.assertIn("S999", render_markdown(diff))

    def test_known_checks_add_no_item(self):
        self.assertEqual(compare(result(), result(started=AFTER))["items"], [])

    def test_check_in_the_wrong_scope_is_listed(self):
        after = result(started=AFTER)
        after["results"]["db"]["Shop"]["S08"] = {"rows": []}
        after["results"]["server"]["D01"] = {"rows": []}
        diff = compare(result(), after)
        self.assertEqual({(x["check"], x["scope"]) for x in diff["items"]}, {("S08", "Shop"), ("D01", "(instance)")})

    def test_results_of_a_database_that_the_file_does_not_list_are_shown(self):
        # Edited by hand: the results are there, but 'dbs' does not name the database.
        for odd in ({"D999": {"rows": [["x"]]}, "D01": {"rows": [["dbo.T", "5"]]}}, {}, None):
            with self.subTest(odd=odd):
                after = result(started=AFTER)
                after["results"]["db"]["Archived"] = odd
                diff = compare(result(), after)
                got = {(x["check"], x["scope"], x["status"]) for x in diff["items"]}
                want = {("DBLIST", "Archived", "unknown")} | ({("D999", "Archived", "unknown")} if odd else set())
                self.assertEqual(got, want)
                self.assertIn("after: the file holds results for this database but does not list it",
                              items(diff, "DBLIST")[0]["reason"])
                self.assertIn("Archived", render_markdown(diff))

    def test_check_id_from_the_file_is_escaped_and_odd_results_do_not_crash(self):
        after = result(started=AFTER)
        for i, odd in enumerate((None, 5, [], {"rows": 3}, {"rows": []})):
            after["results"]["server"][f"<img src=x>{i}\n# head"] = odd
        diff = compare(result(), after)
        self.assertEqual(diff["counts"]["unknown"], 5)
        md = render_markdown(diff)
        self.assertNotIn("<img", md)
        self.assertNotIn("\n# head", md)


S13 = ["Shop", "[t]", "[a]", "", "", "100"]
S21 = ["Shop", "f1", "ROWS", "2000", "25", "1", "1"]
S54 = ["0", "0", "600", "700", "85", "10", "note"]
D05 = ["dbo.T", "IX_T", "50", "0"]
COUNTERS = (("S13", "server", S13), ("S21", "server", S21), ("S54", "server", S54), ("D05", "db", D05))


class RestartTests(unittest.TestCase):
    @staticmethod
    def _state(b_up, a_up, before="2026-12-01T09:00:00", after=AFTER, utc=True):
        runs = result(uptime=b_up, started=before), result(uptime=a_up, started=after)
        if not utc:  # files from a kit that recorded only the local time
            for r in runs:
                del r["started_utc"]
        return cmp._restarted(*runs)

    def test_restart_state(self):
        state = self._state
        self.assertIs(state("5000", "5480"), False)
        self.assertIs(state("29", "509"), False)      # up 29 h longer than the 480 h between the runs
        self.assertIs(state("5000", "40"), True)
        self.assertIs(state("?", "40"), True)         # the after run alone shows it
        self.assertIs(state("0", "451"), True)
        for b_up, a_up in (("0", "452"), ("0", "480"), ("28", "508")):  # inside the margin: too close to call
            self.assertIsNone(state(b_up, a_up), a_up)
        # The two uptimes do not point to one startup time (a clock is wrong, another server).
        self.assertIsNone(state("0", "600"))
        self.assertIsNone(state("5000", "9000"))
        self.assertIsNone(state("?", "5480"))
        # A second run in the same hour: only the uptime itself shows the restart.
        soon = "2026-12-01T09:40:00"
        self.assertIs(state("5000", "0", after=soon), True)
        self.assertIs(state("5000", "5000", after=soon), False)
        self.assertIs(state("29", "0", after=soon), True)
        self.assertIsNone(state("28", "0", after=soon))
        # The two files given in the wrong order: the uptimes then say nothing about a restart.
        self.assertIsNone(state("5480", "5000", before=AFTER, after="2026-12-01T09:00:00"))

    def test_older_files_need_a_margin_for_the_time_zone(self):
        def state(*a, **k):
            return self._state(*a, utc=False, **k)
        self.assertIs(state("5000", "5480"), False)
        self.assertIs(state("55", "535"), False)
        self.assertIsNone(state("54", "534"))
        self.assertIs(state("0", "425"), True)
        self.assertIsNone(state("0", "426"))
        # Less than 26 h apart on two local clocks: the order of the runs is not certain.
        self.assertIsNone(state("5000", "0", after="2026-12-02T10:00:00"))
        self.assertIs(state("5000", "0", after="2026-12-02T12:00:00"), True)
        # One file from each kit: the local times of both count.
        before, after = result(uptime="29"), result(uptime="509", started=AFTER)
        self.assertIs(cmp._restarted(before, after), False)
        del before["started_utc"]
        self.assertIsNone(cmp._restarted(before, after))

    def test_time_zones_and_clock_changes_never_decide(self):
        cases = (  # local before, local after, UTC before, UTC after, uptimes
            ("restarted; New York kit, Sydney server, both clocks changed", "2026-10-03T05:01:00",
             "2026-11-01T05:00:00", "2026-10-03T09:01:00", "2026-11-01T10:00:00", "3", "698"),
            ("restarted; first kit in UTC, second in Los Angeles", "2026-12-01T09:00:00", "2026-12-02T09:00:00",
             "2026-12-01T09:00:00", "2026-12-02T17:00:00", "8", "32"),
            ("not restarted; New York kit, Sydney server, both clocks changed", "2026-03-01T04:01:00",
             "2026-05-01T05:59:00", "2026-03-01T09:01:00", "2026-05-01T09:59:00", "0", "1463"),
            # uptime_h is counted in the server's local time, and a zone can move by more than 1 h.
            ("restarted; the server's zone moved from UTC+8 to UTC+11", "2022-10-02T05:59:00", "2022-10-04T04:00:00",
             "2022-10-01T15:59:00", "2022-10-04T16:00:00", "4", "76"),
            ("not restarted; the server's zone moved from UTC+11 to UTC+8", "2023-03-08T03:00:02",
             "2023-03-10T04:59:00", "2023-03-08T15:00:02", "2023-03-09T14:59:00", "0", "20"),
            ("restarted; the server was set from UTC to UTC+4", "2026-12-01T09:59:00", "2026-12-04T10:00:00",
             "2026-12-01T09:59:00", "2026-12-04T10:00:00", "4", "77"))
        for name, b_local, a_local, b_utc, a_utc, b_up, a_up in cases:
            with self.subTest(name=name, utc=False):
                self.assertIsNone(self._state(b_up, a_up, before=b_local, after=a_local, utc=False))
            with self.subTest(name=name, utc=True):
                before, after = result(uptime=b_up, started=b_local), result(uptime=a_up, started=a_local)
                before["started_utc"], after["started_utc"] = b_utc + "+00:00", a_utc + "+00:00"
                self.assertIsNone(cmp._restarted(before, after))
                for old in (before, after):  # one file from an older kit
                    utc = old.pop("started_utc")
                    self.assertIsNone(cmp._restarted(before, after))
                    old["started_utc"] = utc

    def test_no_usable_evidence_is_never_no_restart(self):
        for up in ("", "?", "-5", "1.5", "NULL"):
            self.assertIsNone(self._state("5000", up), up)
        for key, bad in (("started_utc", None), ("started_utc", 5), ("started_utc", AFTER),
                         ("started_utc", AFTER + "+05:00"), ("started", None), ("started", 5),
                         ("started", "yesterday"), ("started", AFTER + "+00:00")):
            with self.subTest(key=key, bad=bad):
                before, after = result(), result(started=AFTER, uptime="5480")
                if key == "started":
                    del before["started_utc"]
                after[key] = bad
                self.assertIsNone(cmp._restarted(before, after))
        for bad in ({"error": "denied"}, {"rows": []}, None):
            after = result(started=AFTER)
            after["results"]["server"]["S01"] = bad
            self.assertIsNone(cmp._restarted(result(), after))

    def _pair(self, kind, cid, b_rows, a_rows, up):
        return (result(**{kind: {cid: b_rows}}), result(started=AFTER, uptime=up, **{kind: {cid: a_rows}}))

    def test_vanished_counter_row_is_fixed_only_without_a_restart(self):
        for cid, kind, row in COUNTERS:
            for up, want, text in (("5480", "fixed", None), ("40", "unknown", "the server restarted between the runs"),
                                   ("?", "unknown", "a restart between the runs cannot be ruled out")):
                with self.subTest(cid=cid, up=up):
                    diff = compare(*self._pair(kind, cid, [row], [], up))
                    self.assertEqual([x["status"] for x in items(diff, cid)], [want])
                    if text:
                        line = [ln for ln in render_markdown(diff).splitlines() if f"** {cid} " in ln]
                        self.assertEqual(len(line), 1)
                        self.assertIn(text, line[0])

    def test_restart_can_make_an_old_item_look_new(self):
        # D05 lists indexes with 0 reads, and the restart set that counter to 0. The other
        # rows need activity since the restart, so they are really there now.
        for cid, kind, row in COUNTERS:
            want = "unknown" if cid == "D05" else "new"
            for up, status in (("5480", "new"), ("40", want), ("?", want)):
                with self.subTest(cid=cid, up=up):
                    diff = compare(*self._pair(kind, cid, [], [row], up))
                    self.assertEqual([x["status"] for x in items(diff, cid)], [status])
                    if up == "40":
                        text = items(diff, cid)[0].get("note") or items(diff, cid)[0]["reason"]
                        self.assertIn("the server restarted between the runs", text)

    def test_open_counter_rows_say_that_the_values_start_at_the_restart(self):
        for cid, kind, row in COUNTERS:
            moved = [row[:-1] + ["7"], row]
            for a_row in moved:
                with self.subTest(cid=cid, a_row=a_row):
                    diff = compare(*self._pair(kind, cid, [row], [a_row], "40"))
                    line = [ln for ln in render_markdown(diff).splitlines() if f"** {cid} " in ln]
                    self.assertEqual(diff["counts"]["unknown"] + diff["counts"]["fixed"] + diff["counts"]["new"], 0)
                    self.assertEqual(len(line), 1)
                    self.assertIn("the server restarted between the runs", line[0])
                    diff = compare(*self._pair(kind, cid, [row], [a_row], "5480"))
                    self.assertNotIn("restart", items(diff, cid)[0].get("note", ""))

    def test_other_checks_are_not_touched_by_a_restart(self):
        diff = compare(result(server={"S08": [["app", "SQL_LOGIN", "enabled"]]}), result(started=AFTER, uptime="40"))
        self.assertEqual([(x["status"], x.get("note")) for x in items(diff, "S08")], [("fixed", None)])

    def test_dropped_database_reason_wins_over_the_restart(self):
        diff = compare(result(server={"S13": [S13]}), result(dbs=(), started=AFTER, uptime="40"))
        self.assertIn("database Shop not checked", items(diff, "S13")[0]["reason"])

    def test_header_names_the_restart(self):
        for up, state, text in (("40", "yes", "the server restarted between the runs (up 40 h at the after run)"),
                                ("?", "unknown", "cannot be ruled out"), ("5480", "no", None)):
            with self.subTest(up=up):
                diff = compare(result(), result(started=AFTER, uptime=up))
                self.assertEqual(diff["restart"], state)
                lines = [ln for ln in render_markdown(diff).splitlines() if ln.startswith("- Restart: ")]
                self.assertEqual(len(lines), 0 if text is None else 1)
                if text:
                    self.assertIn(text, lines[0])


class SuspectPageTests(unittest.TestCase):
    ROW = ["Shop", "1", "312", "bad checksum", "3", "2026-11-30 08:58:00"]

    def test_vanished_page_is_no_longer_listed_not_fixed(self):
        diff = compare(result(server={"S22": [self.ROW]}), result(started=AFTER))
        self.assertEqual([x["status"] for x in items(diff, "S22")], ["unknown"])
        line = [ln for ln in render_markdown(diff).splitlines() if "** S22 " in ln][0]
        self.assertIn("no longer listed", line)
        self.assertIn("DBCC CHECKDB", line)

    def test_new_page_is_new(self):
        diff = compare(result(), result(started=AFTER, server={"S22": [self.ROW]}))
        self.assertEqual([x["status"] for x in items(diff, "S22")], ["new"])


if __name__ == "__main__":
    unittest.main()
