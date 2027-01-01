"""The label tool and the error text of S59, which names each database that it could not judge.

Every error text here comes from the collector's own run_check() with invented names.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from sqlhc import label  # noqa: E402
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS  # noqa: E402
from sqlhc.runner import SEP, run_check  # noqa: E402
from test_label import LabelCase, run  # noqa: E402

S59 = next(c for c in SERVER_CHECKS if c["id"] == "S59")
START = S59["unjudged"]["error"]
CLOSED, NOT_KNOWN = re.findall(r"(?:THEN|ELSE) '((?:NULL settings|unknown:)[^']*)'", S59["sql"])
HIDDEN = "2" + re.search(r"CONCAT\(COUNT\(\*\), '([^']*)'\)", S59["sql"]).group(1)
NOBODY = "(not visible to this login)"
LEFT_OUT = "the label tool left out"


def s59(*gaps, rows=(), broken=0):
    """The S59 result that the collector stores for these (name, cause) rows."""
    lines = [SEP.join(r) for r in rows] + [SEP.join([n, "(sys.databases)", "unknown", "unknown", c]) for n, c in gaps]
    lines += ["half a line"] * broken

    class Conn:
        def query(self, sql, db):
            return 0, "\n".join(lines) + f"\n\n({len(lines)} rows affected)\n", ""
    return run_check(Conn(), S59, "master")


class S59Case(LabelCase):
    def labelled(self, result, *args, dbs=("Zebrafink",), name="run", old=None):
        """(S59 result, list, screen text, text of the three files) after the label tool."""
        data = run(list(dbs), [])
        data["results"]["server"]["S59"] = result
        new, names, out = self.made(data, *(args or ["--all-databases"]), name=name, old=old)
        text = {}
        for f in ("results.json", "report.md", "report.html"):
            with open(self.path(name + "-new", f), encoding="utf-8") as fh:
                text[f] = fh.read()
        return new["results"]["server"]["S59"], names, out, text

    def gone(self, text, *words):
        for f, body in text.items():
            for w in words:
                self.assertNotIn(w, body, f)


class NamesInTheErrorTests(S59Case):
    def test_a_closed_database_gets_its_label_in_all_three_files(self):
        got, names, out, text = self.labelled(s59(("Zebrafink", CLOSED)))
        self.assertEqual(got, {"rows": [], "error": f"{START}; DB1: {CLOSED}"})
        self.assertEqual(names["databases"], {"Zebrafink": "DB1"})
        self.gone(text, "Zebrafink")
        for f in text:
            self.assertRegex(text[f], "DB1: NULL settings with AUTO", f)
        self.assertNotIn("S59 error", out)

    def test_two_databases_and_a_measured_row(self):
        row = ["Quoll", "delayed durability", "ALLOWED", "low", "note"]
        got, names, _, text = self.labelled(s59(("Numbat", CLOSED), ("Zebrafink", CLOSED), rows=[row]),
                                            dbs=["Zebrafink", "Quoll", "Numbat"])
        self.assertEqual(got["error"], f"{START}; DB3: {CLOSED}; DB1: {CLOSED}")
        self.assertEqual(got["rows"], [["DB2"] + row[1:]])
        self.gone(text, "Zebrafink", "Numbat", "Quoll")

    def test_a_database_that_is_only_in_the_error(self):
        got, names, _, text = self.labelled(s59(("Wombat", CLOSED)))
        self.assertEqual(names["databases"], {"Zebrafink": "DB1", "Wombat": "DB2"})
        self.assertEqual(got["error"], f"{START}; DB2: {CLOSED}")
        self.gone(text, "Wombat")

    def test_names_with_the_signs_of_the_text(self):
        odd = ["Tapir; Okapi", "Ibis: Kiwi", "; ", ": ", "Civet;", ":", "NULL", "unknown", "AUTO_CLOSE", " Heron ",
               NOBODY, "not judged", "unknown: delayed durability", "Gr\u00f6\u00dfe\u2028x", "x" * 128,
               "Okapi; 3 output line(s) could not be parsed (odd characters in a name?)"]
        for i, name in enumerate(odd):
            with self.subTest(name=name):
                got, names, _, text = self.labelled(s59((name, CLOSED), ("Zebrafink", CLOSED)), name=f"run{i}")
                self.assertEqual(got["error"], f"{START}; DB2: {CLOSED}; DB1: {CLOSED}")
                self.assertEqual(names["databases"], {"Zebrafink": "DB1", name: "DB2"})
                self.gone(text, "Tapir", "Okapi", "Ibis", "Kiwi", "Civet", "Heron", "Gr\u00f6", "xxxx")

    def test_sql_server_counts_a_sign_outside_the_first_65536_as_two(self):
        # Read as one name, this is 128 signs or less for Python, but more than 128 for SQL Server.
        first = "\U0001f99c" * 12
        self.assertLessEqual(len(f"{first}: {NOT_KNOWN}; Kiwi"), 128)
        got, names, _, text = self.labelled(s59((first, NOT_KNOWN), ("Kiwi", CLOSED)))
        self.assertEqual(got["error"], f"{START}; DB2: {NOT_KNOWN}; DB3: {CLOSED}")
        self.gone(text, "Kiwi", "\U0001f99c", "\\ud83e")
        for i, longest in enumerate(["\U0001f99c" * 64, "\u6f22" * 128, "\uffee" * 128]):
            got, names, _, _ = self.labelled(s59((longest, CLOSED)), name=f"longest{i}")
            self.assertEqual(names["databases"][longest], "DB2")
            self.assertEqual(got["error"], f"{START}; DB2: {CLOSED}")

    def test_the_other_cause_and_the_row_for_hidden_databases(self):
        got, names, _, _ = self.labelled(s59((NOBODY, HIDDEN), ("Zebrafink", NOT_KNOWN)))
        self.assertEqual(got["error"], f"{START}; {NOBODY}: {HIDDEN}; DB1: {NOT_KNOWN}")
        self.assertEqual(names["databases"], {"Zebrafink": "DB1"})

    def test_a_real_database_called_like_the_row_for_hidden_databases(self):
        got, names, _, _ = self.labelled(s59((NOBODY, CLOSED), (NOBODY, HIDDEN)))
        self.assertEqual(got["error"], f"{START}; DB2: {CLOSED}; {NOBODY}: {HIDDEN}")
        self.assertEqual(names["databases"][NOBODY], "DB2")

    def test_the_count_of_broken_lines_stays(self):
        tail = s59(broken=1)["error"]
        self.assertRegex(tail, r"\A1 output line")
        got, _, _, text = self.labelled(s59(("Wombat", CLOSED), broken=1))
        self.assertEqual(got["error"], f"{START}; DB2: {CLOSED}; {tail}")
        self.gone(text, "Wombat")
        got = self.labelled(s59(broken=1), name="only")[0]
        self.assertEqual(got["error"], tail)


class NotSafeTests(S59Case):
    def hidden(self, *gaps, args=(), name="run", **more):
        got, names, out, text = self.labelled(s59(*gaps), *args, name=name, **more)
        self.assertTrue(got["error"].startswith(f"{START}; {LEFT_OUT}"), got["error"])
        for cause in (CLOSED, NOT_KNOWN, HIDDEN):
            self.assertNotIn(cause, got["error"])
        self.assertIn("S59 error: the tool left out", out)
        return names, text

    def test_a_name_that_looks_like_a_cause(self):
        for i, name in enumerate([f"Tapir: {NOT_KNOWN}; Okapi", f"; : {NOT_KNOWN}; Okapi"]):
            for j, cause in enumerate((CLOSED, NOT_KNOWN)):
                with self.subTest(name=name, cause=cause):
                    self.assertLessEqual(len(name), 128)
                    names, text = self.hidden((name, cause), ("Zebrafink", CLOSED), name=f"run{i}{j}")
                    self.gone(text, "Tapir", "Okapi")
                    self.assertEqual(names["databases"], {"Zebrafink": "DB1"})

    def test_a_cause_at_the_end_of_a_name_is_still_one_name(self):
        for i, name in enumerate([f"Tapir: {NOT_KNOWN}", f"Tapir: {NOT_KNOWN}; "]):
            got, _, _, text = self.labelled(s59((name, CLOSED)), name=f"run{i}")
            self.assertEqual(got["error"], f"{START}; DB2: {CLOSED}")
            self.gone(text, "Tapir")

    def test_two_short_names_that_could_be_one_long_name(self):
        _, text = self.hidden(("Tapir", NOT_KNOWN), ("Zebrafink", NOT_KNOWN))
        self.gone(text, "Tapir", "Zebrafink")

    def test_also_when_only_one_database_is_chosen_or_no_name_gets_a_label(self):
        name = f"Tapir: {NOT_KNOWN}; Okapi"
        _, text = self.hidden((name, CLOSED), args=["--database", "Zebrafink"])
        self.gone(text, "Tapir", "Okapi", "Zebrafink")
        names, text = self.hidden((name, CLOSED), args=["--all-databases"], name="none", dbs=())
        self.assertEqual(names["databases"], {})
        self.gone(text, "Tapir", "Okapi")

    def test_a_text_that_does_not_fit_and_the_broken_lines(self):
        result = s59(("Wombat", CLOSED))
        result["error"] += " by hand; 4 output line(s) could not be parsed (odd characters in a name?)"
        got, _, _, text = self.labelled(result)
        self.assertTrue(got["error"].startswith(f"{START}; {LEFT_OUT}"))
        self.assertTrue(got["error"].endswith("; 4 output line(s) could not be parsed (odd characters in a name?)"))
        self.gone(text, "Wombat", "by hand")


class WhatIsAskedTests(S59Case):
    def test_without_a_choice_the_text_stays(self):
        for i, gaps in enumerate([[("Wombat", CLOSED)], [("Tapir", NOT_KNOWN), ("Okapi", NOT_KNOWN)]]):
            result = s59(*gaps)
            data = run(["Zebrafink"], [])
            data["results"]["server"]["S59"] = result
            new, _, out = self.made(data, name=f"run{i}")
            self.assertEqual(new["results"]["server"]["S59"], result)
            self.assertNotIn("left out", out)

    def test_only_the_chosen_database(self):
        got, names, out, _ = self.labelled(s59(("Wombat", CLOSED), ("Zebrafink", CLOSED)), "--database", "Wombat")
        self.assertEqual(got["error"], f"{START}; DB1: {CLOSED}; Zebrafink: {CLOSED}")
        self.assertEqual(names["databases"], {"Wombat": "DB1"})
        self.assertIn("Databases without a label: Zebrafink\n", out)

    def test_says_which_name_in_the_error_has_no_label(self):
        # The label is shorter than the name, so the new text could be read in two ways. The answer must not change.
        long = "Wombat" * 10
        got, _, out, _ = self.labelled(s59((long, NOT_KNOWN), ("Kiwi", NOT_KNOWN)), "--database", long)
        self.assertEqual(got["error"], f"{START}; DB1: {NOT_KNOWN}; Kiwi: {NOT_KNOWN}")
        self.assertIn("Databases without a label: Zebrafink, Kiwi\n", out)

    def test_a_database_called_like_the_note_of_the_tool(self):
        got, _, out, _ = self.labelled(s59((label.S59_LEFT_OUT, CLOSED), ("Wombat", CLOSED)), "--database", "Wombat")
        self.assertEqual(got["error"], f"{START}; {label.S59_LEFT_OUT}: {CLOSED}; DB1: {CLOSED}")
        self.assertNotIn("S59 error: the tool left out", out)

    def test_second_run_gives_the_same_label(self):
        self.labelled(s59(("Wombat", CLOSED)), name="first")
        got, names, _, text = self.labelled(s59(("Kiwi", CLOSED), ("Wombat", CLOSED)), name="second",
                                            old=self.path("first-list.json"))
        self.assertEqual(got["error"], f"{START}; DB3: {CLOSED}; DB2: {CLOSED}")
        self.gone(text, "Wombat", "Kiwi")

    def test_an_error_of_the_server_stays_and_is_told(self):
        result = {"error": "Msg 916, cannot open Zebrafink: " + CLOSED}
        got, _, out, _ = self.labelled(result)
        self.assertEqual(got, result)
        self.assertIn("S59 error (1x)", out)


class SourceTests(unittest.TestCase):
    def test_the_tool_knows_each_cause_of_the_check(self):
        self.assertEqual(set(label.S59_CAUSES), {CLOSED, NOT_KNOWN})
        self.assertTrue(label.S59_HIDDEN.fullmatch(f"{NOBODY}: {HIDDEN}"))
        # Two branches give the rows that are not judged. A third one needs a decision here.
        self.assertEqual(S59["sql"].count("'(sys.databases)', 'unknown', 'unknown',"), 2)
        # Longer than a name can be, so a list of closed databases has one reading only.
        self.assertGreater(len(CLOSED), 128)

    def test_no_other_check_writes_database_names_into_its_error(self):
        found = [c["id"] for c in SERVER_CHECKS + DB_CHECKS
                 if c.get("unjudged", {}).get("details") and {"database", "name"} & set(c["cols"])]
        self.assertEqual(found, ["S59"])


if __name__ == "__main__":
    unittest.main()
