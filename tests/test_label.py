"""Offline tests: sqlhc.label puts labels on names. All names here are invented."""
import contextlib
import copy
import io
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from sqlhc import label  # noqa: E402
from sqlhc.checks import PRIV_PROBE, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import compare, load  # noqa: E402
from sqlhc.html_report import render_html  # noqa: E402
from sqlhc.runner import kit_stamp, render_markdown  # noqa: E402
from test_compare_evidence import AFTER, result  # noqa: E402

SID_A, SID_B = "0x" + "A1" * 16, "0x" + "0105" * 14
# The collector opens only the first kind; the others are in skipped_dbs and in the instance checks.
PLAIN = ["Zebrafink", "Zebrafink_Old", "Quoll.Archive", "DB1", "Numbat Sales"]
ODD = ["Ibis|Pipe", "Kiwi~Tilde", "Tapir/Slash", "Größe_Übung", "Okapi]Bracket", "*Civet*_x_"]
PRIVATE = [n for n in PLAIN + ODD if n != "DB1"]
HIDDEN = ["(not visible to this login)", "unknown", "unknown",
          "2 database(s) have files in sys.master_files but no sys.databases row this login can see; state unknown"]
OPTION = ["(server option)", "(instance)", "1", "1", "note"]


def quoted(name):
    return "[" + name.replace("]", "]]") + "]"


def s49(sid, grantee="CORP\\numbat"):
    return ["proxy", "1", "CmdExec", grantee, "login", sid, "cred", "CORP\\svc", "note"]


def run(dbs=PLAIN, skipped=ODD, started="2026-12-01T09:00:00", **server):
    """One valid results.json of this kit in which every name is in every kind of cell."""
    names = list(dbs) + list(skipped)
    rows = {"S02": [[n, "FULL", "NEVER"] for n in names + ["master"]],
            "S06": [[n, n + "_log", "LOG", "10%", "8"] for n in names] + [["msdb", "MSDBLog", "LOG", "10%", "8"]],
            "S13": [[n, quoted(n) + ".[dbo].[Orders]", "[Id]", "", "", "9.0"] for n in names][:10],
            "S14": [["?", "1", "2", "3", "SELECT ? FROM Orders"]],
            "S41": [HIDDEN[:]],
            "S48": [[n, n, "ROWS", "1024", "2000"] for n in names],
            "S49": [s49(SID_A), s49(SID_B, "role"), s49("(no sid)", "nobody")],
            "S50": [OPTION] + [[n, "PARTIAL", "1", "1", "note"] for n in names],
            "S52": [OPTION] + [[n, "database", "1", "1", "note"] for n in names]}
    rows.update(server)
    d = result(dbs, started=started, kit=kit_stamp(), server=rows)
    d.update(secs=1.5, probe={c: "0" for c in PRIV_PROBE["cols"]}, powerful=[], restricted_dbs=[],
             skipped_dbs=list(skipped), full_query_text=False)
    for n in dbs:
        d["results"]["db"][n]["D06"] = {"rows": [[n, "ROWS", "8", "unlimited"], [n + "_log", "LOG", "8", "unlimited"]]}
        d["results"]["db"][n]["D01"] = {"rows": [["dbo.Orders", "5000"]]}
    return d


class LabelCase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def save(self, name, data):
        os.mkdir(self.path(name))
        with open(self.path(name, "results.json"), "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        return self.path(name)

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = label.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def made(self, data, *args, name="run", old=None):
        """(new results, list, screen text) of a run that must work."""
        first, new, names = self.save(name, data), self.path(name + "-new"), self.path(name + "-list.json")
        more = ["--old-list", old] if old else []
        code, out, err = self.call(first, "--out", new, "--list", names, *more, *args)
        self.assertEqual((code, err), (0, ""))
        with open(names, encoding="utf-8") as f:
            return load(os.path.join(new, "results.json"), "new"), json.load(f), out

    def refused(self, says, *args):
        """One clear line, exit code 2, and nothing new or changed on the disk."""
        before = self.tree()
        code, out, err = self.call(*args)
        self.assertEqual((code, out, err.count("\n")), (2, "", 1), err)
        self.assertIn(says, err)
        self.assertEqual(self.tree(), before)
        return err

    def tree(self):
        out = {}
        for top, folders, files in os.walk(self.dir):
            for n in folders + files:
                p = os.path.join(top, n)
                st, body = os.lstat(p), None
                if n in files and not os.path.islink(p):
                    with open(p, "rb") as f:
                        body = f.read()
                out[p] = (st.st_mode, st.st_mtime_ns, body)
        return out


class HardNamesTests(LabelCase):
    def test_no_name_is_left_in_any_file(self):
        data, names, _ = self.made(run(), "--all-databases")
        for f in ("results.json", "report.md", "report.html"):
            with open(self.path("run-new", f), encoding="utf-8") as fh:
                text = fh.read()
            for part in ("Zebrafink", "Quoll", "Numbat Sales", "Ibis", "Kiwi", "Tapir", "Gr\u00f6", "Gr\\u00f6",
                         "Okapi", "Civet", SID_A, SID_B):
                self.assertNotIn(part, text, f)
        self.assertEqual(set(names["databases"]), set(PLAIN + ODD))
        self.assertEqual(names["sids"], {SID_A: "SID1", SID_B: "SID2"})
        self.assertEqual(len(set(names["databases"].values())), len(PLAIN + ODD))

    def test_a_name_inside_another_name_keeps_its_own_label(self):
        data, names, _ = self.made(run(), "--all-databases")
        a, b = names["databases"]["Zebrafink"], names["databases"]["Zebrafink_Old"]
        s = data["results"]["server"]
        self.assertEqual([r[0] for r in s["S02"]["rows"]][:2], [a, b])
        self.assertEqual([r[1] for r in s["S13"]["rows"]][:2], [f"[{a}].[dbo].[Orders]", f"[{b}].[dbo].[Orders]"])

    def test_bracket_in_a_name_is_read_as_sql_server_writes_it(self):
        data, names, _ = self.made(run(["A"], ["Okapi]Bracket"]), "--all-databases")
        self.assertEqual(data["results"]["server"]["S13"]["rows"][1][1],
                         f"[{names['databases']['Okapi]Bracket']}].[dbo].[Orders]")

    def test_a_label_is_never_a_name_that_is_already_there(self):
        for real in ("DB1", "db1"):
            with self.subTest(real):
                _, names, _ = self.made(run([real, "Zebrafink"], []), "--all-databases", name="run-" + real)
                self.assertEqual(names["databases"], {real: "DB2", "Zebrafink": "DB3"})

    def test_every_place_of_a_database_name_gets_the_label(self):
        d = run(["Zebrafink"], ["Kiwi~Tilde"])
        d["restricted_dbs"] = ["Shut"]
        d["results"]["server"]["S41"]["rows"].append(["Shut", "ONLINE", "RESTRICTED_USER", "note"])
        d["results"]["server"]["S22"]["rows"] = [["7", "1", "2", "bad checksum", "1", "2026-11-01 10:00:00"]]
        data, names, _ = self.made(d, "--all-databases")
        self.assertEqual((data["dbs"], data["restricted_dbs"], data["skipped_dbs"]), (["DB1"], ["DB2"], ["DB3"]))
        s = data["results"]["server"]
        self.assertEqual(list(data["results"]["db"]), ["DB1"])
        self.assertEqual([r[0] for r in s["S50"]["rows"]], ["(server option)", "DB1", "DB3"])
        self.assertEqual([r[0] for r in s["S52"]["rows"]], ["(server option)", "DB1", "DB3"])
        self.assertEqual([r[0] for r in s["S41"]["rows"]], ["(not visible to this login)", "DB2"])
        self.assertEqual(s["S14"]["rows"][0][0], "?")
        self.assertEqual(s["S02"]["rows"][-1][0], "master")
        self.assertEqual(s["S22"]["rows"][0][0], names["databases"]["7"])  # can be a name, so it gets a label

    def test_a_database_named_like_a_word_of_the_kit(self):
        d = run(["NULL"], ["(server option)"])
        data, names, _ = self.made(d, "--all-databases")
        self.assertEqual(names["databases"], {"NULL": "DB1", "(server option)": "DB2"})
        self.assertEqual([r[0] for r in data["results"]["server"]["S52"]["rows"]], ["(server option)", "DB1", "DB2"])
        self.assertEqual([r[0] for r in data["results"]["server"]["S02"]["rows"]], ["DB1", "DB2", "master"])

    def test_a_database_named_like_the_row_for_hidden_databases(self):
        name = HIDDEN[0]
        self.assertIn(HIDDEN[3][1:], next(c["sql"] for c in SERVER_CHECKS if c["id"] == "S41"))
        for listed, state in ((True, "OFFLINE"), (False, "OFFLINE"), (True, "unknown"), (False, "unknown")):
            with self.subTest((listed, state)):  # not listed: the collector could not open it, so only S41 names it
                self.setUp()
                rows = [[name, state, state, "not ONLINE: state not described here; see the state column"], HIDDEN[:]]
                data, names, _ = self.made(run(["A"], [name] if listed else [], S41=rows), "--all-databases")
                self.assertEqual([r[0] for r in data["results"]["server"]["S41"]["rows"]], ["DB2", name])
                self.assertEqual(names["databases"][name], "DB2")

    def test_a_closed_database_named_like_a_missing_name(self):
        # The collector lists only databases that it could open, so S41 alone shows that this name is real.
        for name in ("NULL", "?"):
            with self.subTest(name):
                self.setUp()
                d = run(["A"], [], S41=[[name, "OFFLINE", "MULTI_USER", "OFFLINE: taken offline"], HIDDEN[:]],
                        S06=[[name, "Wombat_Data", "ROWS", "10%", "8"]], S48=[[name, "Wombat_Log", "LOG", "1024", "2000"]],
                        S13=[[name, quoted(name) + ".[dbo].[Orders]", "[Id]", "", "", "9.0"]])
                data, names, out = self.made(d, "--all-databases")
                s = data["results"]["server"]
                self.assertEqual(names["databases"], {"A": "DB1", name: "DB2"})
                self.assertEqual([r[0] for r in s["S41"]["rows"]], ["DB2", HIDDEN[0]])
                self.assertEqual([s[c]["rows"][0][:2] for c in ("S06", "S48", "S13")],
                                 [["DB2", "DB2_FILE1"], ["DB2", "DB2_FILE2"], ["DB2", "[DB2].[dbo].[Orders]"]])
                self.assertIn("Databases without a label: none", out)
                for f in ("results.json", "report.md", "report.html"):
                    with open(self.path("run-new", f), encoding="utf-8") as fh:
                        self.assertNotIn("Wombat", fh.read(), f)

    def test_a_database_named_like_the_word_for_an_unreadable_name(self):
        # In dbs and restricted_dbs this is always a real name, also when no server check gave a row that shows it.
        name = label.UNPARSABLE
        for where in ("dbs", "restricted_dbs"):
            with self.subTest(where):
                self.setUp()
                d = run([name] if where == "dbs" else ["A"], [])
                if where == "restricted_dbs":
                    d["restricted_dbs"] = [name]
                for r in d["results"]["server"].values():
                    r.clear()
                    r["error"] = "permission denied"
                data, names, out = self.made(d, "--all-databases")
                self.assertIn(name, names["databases"])
                self.assertEqual(data[where], [names["databases"][name]])
                self.assertIn("Databases without a label: none", out)
                for f in ("results.json", "report.md", "report.html"):
                    with open(self.path("run-new", f), encoding="utf-8") as fh:
                        self.assertNotIn("unparsable", fh.read(), f)

    def test_the_word_for_an_unreadable_name_gets_no_label(self):
        d = run(["A"], [label.UNPARSABLE, label.UNPARSABLE])
        for r in d["results"]["server"].values():
            r.clear()
            r["error"] = "permission denied"
        data, names, _ = self.made(d, "--all-databases")
        self.assertEqual(names["databases"], {"A": "DB1"})
        self.assertEqual(data["skipped_dbs"], [label.UNPARSABLE] * 2)

    def test_the_word_stays_in_skipped_dbs_when_a_real_database_has_that_name(self):
        word = label.UNPARSABLE
        d = run(["A"], [], S41=[[word, "OFFLINE", "MULTI_USER", "OFFLINE: taken offline"], HIDDEN[:]])
        d["skipped_dbs"] = [word, word]
        data, names, _ = self.made(d, "--all-databases")
        self.assertEqual(names["databases"], {"A": "DB1", word: "DB2"})
        self.assertEqual(data["results"]["server"]["S41"]["rows"][0][0], "DB2")
        self.assertEqual(data["skipped_dbs"], [word, word])

    def test_says_when_rows_can_be_of_a_hidden_database(self):
        # One database is really called NULL, and S06 also shows NULL for a database that the login cannot see.
        closed = [["NULL", "OFFLINE", "MULTI_USER", "OFFLINE: taken offline"], HIDDEN[:]]
        files = [["NULL", "Wombat_Data", "ROWS", "10%", "8"], ["NULL", "Quokka_Data", "ROWS", "10%", "8"]]
        data, _, out = self.made(run(["A"], [], S41=closed, S06=files), "--all-databases")
        self.assertEqual([r[:2] for r in data["results"]["server"]["S06"]["rows"]],
                         [["DB2", "DB2_FILE1"], ["DB2", "DB2_FILE2"]])
        self.assertIn("a database that this login cannot see: S06 (2x)", out)
        for f in ("results.json", "report.md", "report.html"):
            with open(self.path("run-new", f), encoding="utf-8") as fh:
                self.assertNotRegex(fh.read(), "Wombat|Quokka", f)
        _, _, out = self.made(run(["A"], []), "--all-databases", name="more")
        self.assertNotIn("cannot see:", out)

    def test_a_real_name_twice_is_refused(self):
        d = run([label.UNPARSABLE], [])
        d["restricted_dbs"] = [label.UNPARSABLE]
        self.refused("database lists", self.save("run", d), "--out", self.path("new"))

    def test_each_check_that_always_has_a_name_shows_a_real_database(self):
        tried = set()
        for chk in SERVER_CHECKS:
            col = "database" if "database" in chk["cols"] else "name" if chk["id"] in ("S50", "S52") else None
            for name in ("NULL", "?"):
                if col is None or label.MISSING.get(chk["id"]) == name:
                    continue
                row = [name if c == col else f"[{name}].[dbo].[T]" if c == "table" else "x" for c in chk["cols"]]
                d = run(["A"], [], S06=[], S13=[], S14=[], S48=[], S41=[])
                d["results"]["server"][chk["id"]] = {"rows": [row]}
                with self.subTest((chk["id"], name)):
                    self.assertEqual(label.names_in(d), ["A", name])
                    tried.add(chk["id"])
        self.assertGreater(len(tried), 20)

    def test_which_checks_can_have_a_missing_name(self):
        # Read from the SQL: DB_NAME() gives NULL for a database that the login cannot see; sys.databases.name never does.
        found = {}
        for chk in SERVER_CHECKS:
            if "database" not in chk["cols"] and chk["id"] not in ("S50", "S52"):
                continue
            for first in re.findall(r"(?:^|UNION ALL\s+)SELECT (?:TOP \(\d+\) )?(.{60})", chk["sql"], re.S):
                if re.match(r"DB_NAME\(", first):
                    found[chk["id"]] = "NULL"
                elif re.match(r"ISNULL\(DB_NAME\(.*?, '\?'\)", first):
                    found[chk["id"]] = "?"
                else:  # the name itself, a word of the kit in brackets, or the number in place of a missing name
                    self.assertRegex(first, r"(?s)\A(?:(?:d\.)?name,|'\([a-z ]+\)',|ISNULL\(DB_NAME\((\w+\.database_id)\), CAST\(\1 AS)")
        self.assertEqual(label.MISSING, found)

    def test_file_names_get_a_label_of_their_database(self):
        data, names, _ = self.made(run(["Zebrafink"], []), "--all-databases")
        files = names["files"]["DB1"]
        self.assertEqual(set(files), {"Zebrafink", "Zebrafink_log"})
        self.assertEqual({r[0] for r in data["results"]["db"]["DB1"]["D06"]["rows"]}, set(files.values()))
        self.assertEqual(data["results"]["server"]["S06"]["rows"][0][1], files["Zebrafink_log"])
        self.assertEqual(data["results"]["server"]["S06"]["rows"][1][1], "MSDBLog")
        self.assertEqual(sorted(files.values()), ["DB1_FILE1", "DB1_FILE2"])


class ListFromV030Tests(LabelCase):
    """v0.3.0 cut the spaces at both ends of every value, so its label list holds the shorter name."""

    def list_of_v030(self, *args):
        self.made(run(["Zebrafink", "Numbat"], []), *args, name="v030")
        return self.path("v030-list.json")

    def no_name_left(self, folder):
        for f in ("results.json", "report.md", "report.html"):
            with open(self.path(folder, f), encoding="utf-8") as fh:
                self.assertNotIn("Numbat", fh.read(), f)

    def test_a_name_that_differs_only_by_outer_spaces_is_refused(self):
        for full in ("Numbat ", "Numbat  ", " Numbat"):
            with self.subTest(full=full):
                self.setUp()
                old = self.list_of_v030("--database", "Numbat")
                first = self.save("run", run(["Zebrafink"], [full]))
                err = self.refused("A label never moves", first, "--out", self.path("new"), "--old-list", old)
                self.assertIn(f'"{full}"', err)

    def test_when_asked_it_gets_a_new_label_and_the_saved_one_stays(self):
        for how in ("--database", "--all-databases"):
            with self.subTest(how=how):
                self.setUp()
                old = self.list_of_v030("--database", "Numbat")
                more = [how, "Numbat "] if how == "--database" else [how]
                data, names, _ = self.made(run(["Zebrafink"], ["Numbat "]), *more, old=old)
                self.assertEqual(names["databases"]["Numbat"], "DB1")
                self.assertNotEqual(names["databases"]["Numbat "], "DB1")
                self.assertEqual(data["skipped_dbs"], [names["databases"]["Numbat "]])
                self.no_name_left("run-new")

    def test_a_list_from_all_databases_goes_on_without_a_question(self):
        old = self.list_of_v030("--all-databases")
        _, names, _ = self.made(run(["Zebrafink"], ["Numbat "]), old=old)
        self.assertEqual(len(names["databases"]), 3)
        self.no_name_left("run-new")

    def test_a_saved_label_is_still_there_when_its_database_comes_back(self):
        old = self.list_of_v030("--database", "Numbat")
        self.made(run(["Zebrafink"], [" Numbat"]), "--database", " Numbat", name="second", old=old)
        _, names, out = self.made(run(["Zebrafink", "Numbat"], []), name="third", old=self.path("second-list.json"))
        self.assertEqual(names["databases"], {"Numbat": "DB1", " Numbat": "DB2"})
        self.assertIn("Databases without a label: Zebrafink\n", out)
        self.no_name_left("third-new")

    def test_a_database_that_has_the_saved_name_keeps_the_label(self):
        old = self.list_of_v030("--database", "Numbat")
        _, names, out = self.made(run(["Zebrafink", "Numbat"], [" Numbat"]), old=old)
        self.assertEqual(names["databases"], {"Numbat": "DB1"})
        self.assertIn("Databases without a label: Zebrafink,  Numbat\n", out)

    def test_says_when_the_shorter_name_is_still_in_a_text(self):
        text = [["?", "1", "2", "3", "SELECT ? FROM Numbat.dbo.Orders"]]
        data = run(["Zebrafink"], ["Numbat "], S14=text)
        for cid in ("S06", "S48"):  # no file names: else a file called like the database finds the text
            data["results"]["server"][cid] = {"rows": []}
        _, _, out = self.made(data, "--database", "Numbat ")
        self.assertIn("S14 statement_110ch (1x)", out)


class WhatIsAskedTests(LabelCase):
    def test_sids_always_and_databases_only_when_asked(self):
        d = run()
        data, names, out = self.made(d)
        self.assertEqual([r[5] for r in data["results"]["server"]["S49"]["rows"]], ["SID1", "SID2", "(no sid)"])
        self.assertEqual((names["databases"], names["all_databases"]), ({}, False))
        want = copy.deepcopy(d)
        for row, new in zip(want["results"]["server"]["S49"]["rows"], ("SID1", "SID2")):
            row[5] = new
        self.assertEqual(data, want)
        self.assertIn("Zebrafink", out)  # the names without a label are shown to the DBA

    def test_one_sid_in_two_rows_is_one_label(self):
        d = run(S49=[s49(SID_A), s49(SID_B), s49(SID_A.lower().replace("0x", "0X"))])
        data, _, _ = self.made(d)
        self.assertEqual([r[5] for r in data["results"]["server"]["S49"]["rows"]], ["SID1", "SID2", "SID1"])

    def test_only_the_named_database(self):
        data, names, out = self.made(run(["Zebrafink", "Zebrafink_Old"], []), "--database", "Zebrafink")
        self.assertEqual(data["dbs"], ["DB1", "Zebrafink_Old"])
        self.assertEqual(names["databases"], {"Zebrafink": "DB1"})
        self.assertEqual(data["results"]["server"]["S06"]["rows"][1][1], "Zebrafink_Old_log")

    def test_a_named_database_that_is_not_there(self):
        first = self.save("run", run(["Zebrafink"], []))
        for typed in ("zebrafink", "Zebrafinc", "master"):
            self.refused("--database", first, "--out", self.path("new"), "--database", typed)

    UNKNOWN = {"S06": ["NULL", "Wombat_Data", "ROWS", "10%", "8"], "S48": ["NULL", "Wombat_Data", "ROWS", "1024", "2000"],
               "S13": ["NULL", "[Wombat].[dbo].[Orders]", "[Id]", "", "", "9.0"]}

    def test_a_name_that_is_really_missing_gets_no_label(self):
        for cid, row in self.UNKNOWN.items():
            for more in ((), ("--database", "Zebrafink")):
                with self.subTest((cid, more)):
                    self.setUp()
                    data, names, out = self.made(run(["Zebrafink"], [], **{cid: [row]}), *more)
                    self.assertEqual(data["results"]["server"][cid]["rows"], [row])
                    self.assertEqual(set(names["databases"]), set(more[1:]))
                    self.assertIn(f"have no label: {cid} (1x)", out)
        _, _, out = self.made(run(["Zebrafink"], []), "--all-databases", name="more")  # S14 has "?" and no other name
        self.assertNotIn("have no label", out)

    def test_stops_when_a_row_to_label_has_no_database_name(self):
        # It can be a hidden database, or an open one that is really called NULL: its file name must not slip through.
        for cid, row in self.UNKNOWN.items():
            with self.subTest(cid):
                self.setUp()
                first = self.save("run", run(["Zebrafink"], [], **{cid: [row]}))
                err = self.refused(cid, first, "--out", self.path("new"), "--all-databases")
                self.assertNotIn("Wombat", err)

    def test_stops_when_the_old_list_has_a_database_that_now_looks_missing(self):
        self.made(run(["Zebrafink", "NULL"], []), "--database", "NULL", name="one")
        second = self.save("two", run(["Zebrafink"], [], S06=[self.UNKNOWN["S06"]]))
        self.refused("S06", second, "--out", self.path("new"), "--old-list", self.path("one-list.json"))

    def test_reports_are_built_by_the_kit_from_the_labelled_data(self):
        data, _, _ = self.made(run(), "--all-databases")
        for name, render in (("report.md", render_markdown), ("report.html", render_html)):
            with open(self.path("run-new", name), encoding="utf-8") as f:
                self.assertEqual(f.read(), render(data)[0])
        self.assertEqual(sorted(os.listdir(self.path("run-new"))), ["report.html", "report.md", "results.json"])

    def test_first_folder_is_not_changed(self):
        first = self.save("run", run())
        before = self.tree()
        self.assertEqual(self.call(first, "--out", self.path("new"), "--all-databases")[0], 0)
        after = self.tree()
        self.assertEqual({p: after[p] for p in before}, before)

    def test_says_what_it_does_not_hide(self):
        d = run(["Zebrafink"], [], S14=[["Zebrafink", "1", "2", "3", "SELECT ? FROM ZEBRAFINK.dbo.Orders"]],
                S25=[["Nightly zebrafink job"]], S24=[["Other job", "enabled", "1", "2026-11-30 01:00:00"]])
        d["results"]["server"]["S72"] = {"error": "Msg 1, Server box, cannot open Zebrafink"}
        _, _, out = self.made(d, "--all-databases")
        for word in ("NOT anonymous", "login", "table", "job", "query text", "error", "do not send"):
            self.assertIn(word, out)
        for place in ("S14 statement_110ch", "S25 job", "S72 error"):
            self.assertIn(place, out)
        self.assertNotIn("S24 job", out)

    def test_a_terminal_that_cannot_show_a_name(self):
        first = self.save("run", run())
        screen = io.TextIOWrapper(io.BytesIO(), encoding="ascii", write_through=True)
        with contextlib.redirect_stdout(screen):
            self.assertEqual(label.main([first, "--out", self.path("new")]), 0)
        self.assertIn(b"Gr\\xf6\\xdfe_\\xdcbung", screen.buffer.getvalue())

    def test_guide_names_the_real_options(self):
        with open(os.path.join(os.path.dirname(HERE), "docs", "run-the-collector.md"), encoding="utf-8") as f:
            part = f.read().split("## Put labels on names")[1].split("\n## ")[0]
        self.assertIn("python3 -m sqlhc.label report-myserver --out ", part)
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            label.main(["--help"])
        for option in ("--out", "--all-databases", "--database", "--list", "--old-list"):
            self.assertIn(option, part)
            self.assertIn(option, out.getvalue())

    def test_guide_zips_the_new_folder_and_not_the_list(self):
        with open(os.path.join(os.path.dirname(HERE), "docs", "run-the-collector.md"), encoding="utf-8") as f:
            part = f.read().split("## Put labels on names")[1].split("\n## ")[0]
        sources = [x.split()[5:] for x in part.splitlines() if x.startswith("python3 -m zipfile -c ")]
        self.assertEqual(sources, [["report-myserver-labelled/" + n for n in ("results.json", "report.md", "report.html")]])

    def test_file_name_that_is_still_in_a_text(self):
        d = run(["Zebrafink"], [], S25=[["copy Wombat_1 to tape"], ["update database"]],
                S48=[["Zebrafink", "Wombat_1", "ROWS", "1024", "2000"], ["Zebrafink", "data", "ROWS", "1024", "2000"]])
        _, _, out = self.made(d, "--all-databases")
        self.assertIn("S25 job (1x)", out)

    def test_a_file_named_like_a_label_is_still_reported(self):
        # The file DB1 of the database with the label DB1: a job with that name is told, the new labels are not.
        d = run(["Zebrafink"], [], S25=[["DB1"]], S48=[["Zebrafink", "DB1", "ROWS", "1024", "2000"]])
        data, names, out = self.made(d, "--all-databases")
        self.assertEqual((names["databases"], names["files"]["DB1"]["DB1"][:8]), ({"Zebrafink": "DB1"}, "DB1_FILE"))
        self.assertEqual(data["results"]["server"]["S25"]["rows"], [["DB1"]])
        told = next(line for line in out.splitlines() if line.startswith("A name or SID that has a label is still"))
        self.assertTrue(told.endswith(": S25 job (1x)"), told)


class ListTests(LabelCase):
    def test_list_is_private_and_outside_the_new_folder(self):
        first = self.save("run", run())
        old = os.umask(0)
        try:
            self.assertEqual(self.call(first, "--out", self.path("new"))[0], 0)
        finally:
            os.umask(old)
        name = self.path("new-labels-DO-NOT-SEND.json")
        self.assertEqual(stat.S_IMODE(os.stat(name).st_mode), 0o600)
        with open(name, encoding="utf-8") as f:
            self.assertIn("Do not send", json.load(f)["note"])

    def test_list_must_not_be_in_a_report_folder(self):
        first = self.save("run", run())
        os.symlink(first, self.path("link"))
        for place in ("new/list.json", "run/list.json", "link/list.json"):
            with self.subTest(place):
                self.refused("--list", first, "--out", self.path("new"), "--list", self.path(place))

    def test_stops_when_the_list_cannot_be_private(self):
        # For example a Windows drive in WSL, where every file is readable for everyone.
        first = self.save("run", run())
        real = os.fstat

        def everyone(fd):
            st = list(real(fd))
            st[0] |= 0o077
            return os.stat_result(st)
        with mock.patch("sqlhc.label.os.fstat", everyone):
            self.refused("private", first, "--out", self.path("new"))

    def test_second_run_gets_the_same_labels(self):
        one, names, _ = self.made(run(), "--all-databases", name="one")
        later = run(["Aardwolf"] + PLAIN[::-1][:-1], ODD[::-1], started=AFTER,
                    S49=[s49("0x" + "0F" * 16), s49(SID_B), s49(SID_A)])
        two, more, _ = self.made(later, name="two", old=self.path("one-list.json"))
        for part in ("databases", "sids"):
            self.assertEqual({k: more[part][k] for k in names[part]}, names[part])
        self.assertEqual(more["databases"]["Aardwolf"], "DB13")  # new, and labelled because the first run did it too
        self.assertEqual([r[5] for r in two["results"]["server"]["S49"]["rows"]], ["SID3", "SID2", "SID1"])
        self.assertEqual(set(two["dbs"]) - set(one["dbs"]), {"DB13"})
        self.assertEqual(more["files"][names["databases"]["DB1"]], names["files"][names["databases"]["DB1"]])

    def test_compare_reads_two_runs_as_the_same_databases(self):
        first, second = run(), run(PLAIN[::-1], ODD[::-1], started=AFTER)
        one, _, _ = self.made(first, "--all-databases", name="one")
        two, _, _ = self.made(second, name="two", old=self.path("one-list.json"))
        plain, labelled = compare(first, second), compare(one, two)
        self.assertEqual(labelled["counts"], plain["counts"])
        self.assertEqual((labelled["counts"]["new"], labelled["counts"]["fixed"]), (0, 0))
        self.assertGreater(labelled["counts"]["unchanged"], 50)
        self.assertEqual(set(labelled["before"]["dbs"]), set(labelled["after"]["dbs"]))

    def bad_list(self, change):
        _, names, _ = self.made(run(["Zebrafink", "Aardwolf"], []), "--all-databases", name="one")
        change(names)
        with open(self.path("bad.json"), "w", encoding="utf-8") as f:
            json.dump(names, f)
        return self.path("bad.json")

    def test_refuses_a_list_with_one_label_for_two_names(self):
        def sids(n):
            n["sids"] = {SID_A: "SID1", SID_B: "SID1"}

        def files(n):
            n["files"]["DB1"]["other"] = "DB1_FILE1"
        for i, change in enumerate((lambda n: n["databases"].update(Aardwolf="DB1"), sids, files)):
            with self.subTest(i):
                self.setUp()
                bad = self.bad_list(change)
                self.refused("one label to two names", self.path("one"), "--out", self.path("new"), "--old-list", bad)

    def test_refuses_a_list_that_is_not_ours(self):
        changes = (lambda n: n.pop("sids"), lambda n: n.update(more=1), lambda n: n.update(format="x"),
                   lambda n: n["databases"].update(Zebrafink="Zebrafink"), lambda n: n["databases"].update(Zebrafink=1),
                   lambda n: n["sids"].update(Zebrafink="SID9"), lambda n: n["files"].update(DB9={}),
                   lambda n: n["files"]["DB1"].update(x="DB2_FILE9"), lambda n: n.update(files=[]),
                   lambda n: n.update(all_databases="yes"), lambda n: n["databases"].update(Zebrafink="DB1\n"))
        for i, change in enumerate(changes):
            with self.subTest(i):
                self.setUp()
                bad = self.bad_list(change)
                self.refused("list", self.path("one"), "--out", self.path("new"), "--old-list", bad)

    def test_refuses_the_same_name_twice_in_a_list(self):
        self.made(run(["Zebrafink"], []), "--all-databases", name="one")
        with open(self.path("one-list.json"), encoding="utf-8") as f:
            text = f.read()
        with open(self.path("bad.json"), "w", encoding="utf-8") as f:
            f.write(text.replace('"Zebrafink": "DB1"', '"Zebrafink": "DB1", "Zebrafink": "DB2"'))
        self.refused("duplicate", self.path("one"), "--out", self.path("new"), "--old-list", self.path("bad.json"))

    def test_refuses_an_old_label_that_is_now_the_name_of_an_unlabelled_database(self):
        self.made(run(["Zebrafink", "Aardwolf"], []), "--database", "Zebrafink", name="one")
        second = self.save("two", run(["Zebrafink", "db1"], []))
        args = [second, "--out", self.path("new"), "--old-list", self.path("one-list.json")]
        self.refused("db1", *args)
        self.assertEqual(self.call(*args, "--database", "db1")[0], 0)

    def test_old_list_is_not_changed_or_replaced(self):
        _, _, _ = self.made(run(["Zebrafink"], []), "--all-databases", name="one")
        old = self.path("one-list.json")
        self.refused("already", self.path("one"), "--out", self.path("new"), "--old-list", old, "--list", old)


class RefuseTests(LabelCase):
    def test_a_file_that_is_not_from_this_kit(self):
        def at(*path_and_value):
            *path, last, value = path_and_value

            def change(d):
                for p in path:
                    d = d[p]
                d[last] = value
            return change

        def pop(*path):
            def change(d):
                for p in path[:-1]:
                    d = d[p]
                d.pop(path[-1])
            return change
        s = ("results", "server")
        changes = {
            "no kit": pop("kit"), "other checks": at("kit", "checks_sha256", "a" * 64), "extra field": at("_note", "x"),
            "extra in kit": at("kit", "host", "box"), "missing field": pop("probe"), "probe text": at("probe", "x", "y"),
            "powerful": at("powerful", ["Zebrafink"]), "secs": at("secs", "Zebrafink"), "endless": at("secs", 1e12), "started": at("started", "Zebrafink"),
            "started_utc": at("started_utc", "Zebrafink"), "full text": at("full_query_text", "no"),
            "restricted": at("restricted_dbs", [["Zebrafink"]]), "twice": at("dbs", ["Zebrafink", "Zebrafink"]),
            "extra part": at("results", "more", {}), "unlisted database": at("dbs", []),
            "unknown check": at(*s, "S999", {"rows": []}), "missing check": pop(*s, "S49"),
            "missing database check": pop("results", "db", "Zebrafink", "D06"), "check is a list": at(*s, "S49", []),
            "extra in check": at(*s, "S49", {"rows": [], "x": "Zebrafink"}), "empty check": at(*s, "S49", {}),
            "short row": at(*s, "S49", {"rows": [["a"]]}), "number in a cell": at(*s, "S25", {"rows": [[5]]}),
            "error is a list": at(*s, "S49", {"error": ["x"]}), "already labelled": at(*s, "S49", {"rows": [s49("SID1")]}),
            "bad db list": at(*s, "DBLIST", {"rows": []})}
        for name, change in changes.items():
            with self.subTest(name):
                self.setUp()
                d = run(["Zebrafink"], [])
                change(d)
                err = self.refused("results.json", self.save("run", d), "--out", self.path("new"), "--all-databases")
                self.assertNotIn("Zebrafink", err)

    def test_a_file_that_is_no_results_file(self):
        for i, text in enumerate(("", "[]", "{}", "null", '{"a":1,"a":2}', "[" * 100000, '{"secs": NaN}', "\ufeff{}",
                                  '{"secs": ' + "9" * 5000 + "}")):
            with self.subTest(i):
                self.setUp()
                self.refused("results.json", self.save("run", text), "--out", self.path("new"))

    def test_a_folder_that_is_not_there(self):
        self.refused("results.json", self.path("nothing"), "--out", self.path("new"))

    def test_text_that_cannot_be_written(self):
        first = self.save("run", run(["Zebrafink"], [], S25=[["job \ud800"]]))
        self.refused("", first, "--out", self.path("new"))

    def test_places_for_the_new_folder(self):
        first = self.save("run", run())
        os.mkdir(self.path("there"))
        os.symlink(first, self.path("link"))
        os.symlink(self.path("nowhere"), self.path("dangling"))
        for place in ("there", "run", "run/new", "link/new", "dangling", "no/such/new"):
            with self.subTest(place):
                self.refused("--out", first, "--out", self.path(place), "--list", self.path("list.json"))

    def test_an_existing_list_file_is_kept(self):
        first = self.save("run", run())
        with open(self.path("list.json"), "w", encoding="utf-8") as f:
            f.write("mine")
        self.refused("already", first, "--out", self.path("new"), "--list", self.path("list.json"))

    def test_nothing_is_left_when_a_write_fails(self):
        first = self.save("run", run())
        full = OSError(28, "disk full")
        for name, effect in (("mkdir", full), ("fsync", full), ("fsync", [None, full]), ("fsync", [None, None, None, full])):
            with self.subTest(name), mock.patch("sqlhc.label.os." + name, side_effect=effect):
                self.refused("disk full", first, "--out", self.path("new"))

    def test_nothing_is_left_after_ctrl_c(self):
        first = self.save("run", run())
        before = self.tree()
        with mock.patch("sqlhc.label.os.fsync", side_effect=[None, None, KeyboardInterrupt]), \
                self.assertRaises(KeyboardInterrupt):
            self.call(first, "--out", self.path("new"))
        self.assertEqual(self.tree(), before)

    def after_the_checks(self, act):
        """Do something between the look at the places and the first write."""
        real = label.put_labels

        def later(*args):
            act()
            return real(*args)
        return mock.patch("sqlhc.label.put_labels", later)

    def test_a_link_that_changes_after_the_check(self):
        first = self.save("run", run())
        os.mkdir(self.path("private"))
        os.symlink(self.path("private"), self.path("link"))

        def turn():
            os.unlink(self.path("link"))
            os.symlink(first, self.path("link"))
        with self.after_the_checks(turn):
            code, _, err = self.call(first, "--out", self.path("link", "new"), "--list", self.path("link", "list.json"))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(os.listdir(first), ["results.json"])
        self.assertEqual(sorted(os.listdir(self.path("private"))), ["list.json", "new"])

    def test_a_folder_that_appears_after_the_check(self):
        first = self.save("run", run())
        with self.after_the_checks(lambda: os.mkdir(self.path("new"))):
            code, out, err = self.call(first, "--out", self.path("new"))
        self.assertEqual((code, out, err.count("\n")), (2, "", 1))
        self.assertEqual(sorted(os.listdir(self.dir)), ["new", "run"])
        self.assertEqual(os.listdir(self.path("new")), [])

    def test_does_not_remove_a_file_of_another_program(self):
        first, theirs = self.save("run", run()), self.path("new-labels-DO-NOT-SEND.json")
        real = os.mkdir

        def mkdir(path, mode=0o777):
            real(path, mode)
            os.rename(theirs, self.path("moved.json"))
            for p in (theirs, os.path.join(path, "report.md")):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("theirs")
        with mock.patch("sqlhc.label.os.mkdir", mkdir):
            self.assertEqual(self.call(first, "--out", self.path("new"))[0], 2)
        for p in (theirs, self.path("new", "report.md")):
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), "theirs")
        self.assertEqual(os.listdir(self.path("new")), ["report.md"])

    def test_does_not_remove_a_report_that_another_program_replaced(self):
        first, theirs, calls = self.save("run", run()), self.path("new", "results.json"), []

        def fsync(fd):
            calls.append(fd)
            if len(calls) == 3:  # the list and results.json are done; now report.md
                os.rename(theirs, self.path("moved.json"))
                with open(theirs, "w", encoding="utf-8") as f:
                    f.write("theirs")
                raise OSError(28, "disk full")
        with mock.patch("sqlhc.label.os.fsync", fsync):
            self.assertEqual(self.call(first, "--out", self.path("new"))[0], 2)
        with open(theirs, encoding="utf-8") as f:
            self.assertEqual(f.read(), "theirs")
        self.assertEqual(sorted(os.listdir(self.dir)), ["moved.json", "new", "run"])
        self.assertEqual(os.listdir(self.path("new")), ["results.json"])


if __name__ == "__main__":
    unittest.main()
