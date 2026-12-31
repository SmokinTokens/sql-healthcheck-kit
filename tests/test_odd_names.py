"""Offline: a name with odd characters is reported exactly or refused, never changed.

Invented sqlcmd output goes through the real Sqlcmd.query(), run_check() and collect(); only
the child process is faked. It does not prove what a real sqlcmd prints for such a name.
"""
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlhc.checks import DB_CHECKS, DB_PRIV_PROBE, PRIV_PROBE, SERVER_CHECKS  # noqa: E402
from sqlhc.html_report import render_html  # noqa: E402
from sqlhc.runner import SEP, Sqlcmd, collect, esc, render_markdown, rows_of, run_check  # noqa: E402

CHECKS = {c["id"]: c for c in SERVER_CHECKS + DB_CHECKS}
S10, S33 = CHECKS["S10"], CHECKS["S33"]
# str.splitlines() ends a line at each of these, but sqlcmd does not.
NOT_LINE_ENDS = ("\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e")
SPACES = (" ", "\t", "\xa0", "\u3000")
KEPT = [n for c in NOT_LINE_ENDS + SPACES for n in (c + "ab", "a" + c + "b", "ab" + c)]
REFUSED = [n for c in ("\n", "\r", "\r\n") for n in (c + "ab", "a" + c + "b", "ab" + c)]
REFUSED += ["ab\nWarning: cd", "ab\n\nWarning: cd", "Warning: ab\ncd"]


def printed(rows, count=True):
    """Standard output of sqlcmd -W -h -1 -s SEP on Linux for one result set."""
    text = "".join(SEP.join(r) + "\n" for r in rows) + "\n"
    return text + f"({len(rows)} rows affected)\n" if count else text


class FakeRun:
    """Stands in for subprocess.run; answer(sql) gives standard output as text or bytes."""

    def __init__(self, answer, stderr=b""):
        self.answer, self.stderr, self.cmds = answer, stderr, []

    def __call__(self, cmd, input=None, text=False, **kw):
        self.cmds.append(cmd)
        sql = input if isinstance(input, str) else input.decode("ascii")
        out = self.answer(sql[:-len("\nGO\n")])
        out, err = out if isinstance(out, bytes) else out.encode("utf-8"), self.stderr
        if text:  # what subprocess does in text mode
            out, err = (re.sub("\r\n?", "\n", b.decode("utf-8")) for b in (out, err))
        return subprocess.CompletedProcess(cmd, 0, out, err)


def fake(answer, stderr=b""):
    """(connection, context manager) with a UTF-8 locale, whatever the test host uses."""
    conn = Sqlcmd.__new__(Sqlcmd)
    conn.base, conn.timeout = ["sqlcmd"], 5
    run = FakeRun(answer, stderr)
    stack = mock.patch.multiple("sqlhc.runner", subprocess=mock.Mock(run=run),
                                locale=mock.Mock(getpreferredencoding=lambda *a: "utf-8"), create=True)
    return conn, run, stack


def check(chk, rows, count=True, **kw):
    conn, _, patched = fake(lambda sql: rows if isinstance(rows, (str, bytes)) else printed(rows, count))
    with patched:
        return run_check(conn, chk, "master", **kw)


def collected(names, count=True):
    def answer(sql):
        if sql == PRIV_PROBE["sql"]:
            return printed([["0"] * (len(PRIV_PROBE["cols"]) - 2) + ["1", "1"]], count)
        if sql == DB_PRIV_PROBE["sql"]:
            return printed([["0"] * len(DB_PRIV_PROBE["cols"])], count)
        if sql.startswith("SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 AND HAS_DBACCESS"):
            return printed([[n] for n in names], count)
        return printed([], count)
    conn, run, patched = fake(answer)
    with patched:
        return collect(conn), run.cmds


class RunCheckTests(unittest.TestCase):
    def test_exact_name_in_every_column(self):
        width = len(S33["cols"])
        for name in KEPT:
            for i in range(width):
                rows = [["x"] * width, ["x"] * i + [name] + ["x"] * (width - 1 - i), ["y"] * width]
                with self.subTest(name=ascii(name), column=i):
                    self.assertEqual(check(S33, rows), {"rows": rows})

    def test_line_break_is_refused_in_every_column(self):
        width = len(S33["cols"])
        for name in REFUSED:
            for i in range(width):
                rows = [["x"] * width, ["x"] * i + [name] + ["x"] * (width - 1 - i), ["y"] * width]
                for part in (rows, rows[:2], rows[1:]):
                    with self.subTest(name=ascii(name), column=i, rows=len(part)):
                        got = check(S33, part)
                        self.assertEqual(got["rows"], [])
                        self.assertIn("could not be parsed", got["error"])

    def test_one_column_check(self):
        for name in KEPT + ["Warning: ab", "(1 rows affected)", ""]:
            with self.subTest(name=ascii(name)):
                self.assertEqual(check(S10, [["x"], [name]]), {"rows": [["x"], [name]]})
        for name in REFUSED:
            with self.subTest(name=ascii(name)):
                self.assertIn("error", check(S10, [["x"], [name]]))

    def test_without_row_count_nothing_is_dropped_in_silence(self):
        # NOCOUNT in the server's user options: no count line to compare with.
        width = len(S33["cols"])
        for name in REFUSED:
            for i in range(width):
                rows = [["x"] * i + [name] + ["x"] * (width - 1 - i)]
                with self.subTest(name=ascii(name), column=i):
                    self.assertIn("error", check(S33, rows, count=False))
        for name in KEPT:
            rows = [[name] + ["x"] * (width - 2) + [name]]
            with self.subTest(name=ascii(name)):
                self.assertEqual(check(S33, rows, count=False), {"rows": rows})

    def test_count_line_in_another_language_is_not_a_name(self):
        self.assertIn("error", check(S10, "ab\n\n(1 Zeilen betroffen)\n"))

    def test_output_that_is_not_valid_text_is_refused(self):
        got = check(S10, b"ab\xff\n\n(1 rows affected)\n")
        self.assertEqual(list(got), ["error"])
        self.assertIn("not valid", got["error"])

    def test_kit_texts_keep_their_form(self):
        # The SQL of these columns ends each item with '; '. The report never showed that space.
        for cid, col, text in (("S04", "options", "AUTO_SHRINK ON; "), ("S26", "issues", "no CHECKSUM; "),
                               ("S29", "issues", "private key export not recorded; "),
                               ("S38", "issues", "sizes differ; "), ("D11", "readonly_detail", "single-user; ")):
            chk = CHECKS[cid]
            i = chk["cols"].index(col)
            row = [" x "] * len(chk["cols"])
            row[i] = text
            want = list(row)
            want[i] = text.strip()
            with self.subTest(check=cid):
                self.assertEqual(check(chk, [row]), {"rows": [want]})
        row = ["db", "1", "1", "1", "  SELECT a "]
        self.assertEqual(check(CHECKS["S14"], [row], full_text=True)["rows"][0][4], "SELECT a")

    def test_check_without_an_id(self):
        self.assertEqual(check({"sql": "SELECT 1", "cols": ["name"]}, [[" ab"]]), {"rows": [[" ab"]]})

    def test_every_check_that_builds_such_a_text_is_listed(self):
        from sqlhc.runner import KIT_TEXT
        ends_item = re.compile(r"; '\)?\s+ELSE ''")
        self.assertEqual({c for c in CHECKS if ends_item.search(CHECKS[c]["sql"])} | {"S14"}, set(KIT_TEXT))
        for cid, col in KIT_TEXT.items():
            self.assertIn(col, CHECKS[cid]["cols"])


class QueryTests(unittest.TestCase):
    def test_server_messages_go_to_stderr(self):
        warn = b"Warning: Null value is eliminated by an aggregate or other SET operation.\n"
        conn, run, patched = fake(lambda sql: printed([["ab"]]), stderr=warn)
        with patched:
            self.assertEqual(run_check(conn, S10, "master"), {"rows": [["ab"]]})
        self.assertIn("-r1", run.cmds[0])


    def test_container_output_is_read_with_the_encoding_that_was_set(self):
        # The host locale says nothing about the locale in the container.
        for host in ("ISO-8859-1", "cp1252", "utf-8"):
            for name in ("caf\xe9", "\u5e97", "a\u2028b"):
                run = FakeRun(lambda sql: printed([[name]]))
                with mock.patch.multiple("sqlhc.runner", subprocess=mock.Mock(run=run),
                                         locale=mock.Mock(getpreferredencoding=lambda *a: host)):
                    conn = Sqlcmd("srv", windows_auth=True, docker="box")
                    with self.subTest(host=host, name=ascii(name)):
                        self.assertEqual(run_check(conn, S10, "master"), {"rows": [[name]]})
                self.assertLess(run.cmds[0].index("LC_ALL=C.UTF-8"), run.cmds[0].index("box"))

    def test_container_that_ignores_the_encoding_is_refused(self):
        run = FakeRun(lambda sql: "caf\xe9\n\n(1 rows affected)\n".encode("latin-1"))
        with mock.patch.multiple("sqlhc.runner", subprocess=mock.Mock(run=run),
                                 locale=mock.Mock(getpreferredencoding=lambda *a: "ISO-8859-1")):
            got = run_check(Sqlcmd("srv", windows_auth=True, docker="box"), S10, "master")
        self.assertEqual(list(got), ["error"])

    def test_local_sqlcmd_uses_the_encoding_of_our_locale(self):
        conn, _, patched = fake(lambda sql: "caf\xe9\n\n(1 rows affected)\n".encode("latin-1"))
        with patched, mock.patch("sqlhc.runner.locale", mock.Mock(getpreferredencoding=lambda *a: "ISO-8859-1")):
            self.assertEqual(run_check(conn, S10, "master"), {"rows": [["caf\xe9"]]})


class CollectTests(unittest.TestCase):
    def test_database_names_are_exact_or_refused(self):
        for name in KEPT:
            with self.subTest(name=ascii(name)):
                data, _ = collected(["Shop", name])
                self.assertEqual(sorted(data["dbs"] + data["skipped_dbs"]), sorted(["Shop", name]))
        for name in REFUSED:
            with self.subTest(name=ascii(name)):
                data, _ = collected(["Shop", name])
                self.assertEqual(data["dbs"], [])
                self.assertEqual(set(data["skipped_dbs"]), {"(unparsable name)"})

    def test_name_with_an_outer_space_is_not_opened(self):
        # A driver can drop the space and open another database, so it is skipped and reported.
        for name in (" ab", "ab "):
            with self.subTest(name=name):
                data, cmds = collected(["Shop", name])
                self.assertEqual((data["dbs"], data["skipped_dbs"]), (["Shop"], [name]))
                self.assertFalse([c for c in cmds if c[c.index("-d") + 1].strip() == "ab"])
                self.assertIn("Skipped 1 database(s) with unusual names", render_markdown(data)[0])

    def test_inner_space_is_still_a_normal_name(self):
        self.assertEqual(collected(["My Shop"])[0]["dbs"], ["My Shop"])


class LayoutTests(unittest.TestCase):
    def test_windows_line_ends(self):
        out = printed([["a", "b"], ["c", "d"]]).replace("\n", "\r\n")
        self.assertEqual(rows_of(out, 2), [["a", "b"], ["c", "d"]])

    def test_mixed_line_ends_are_refused(self):
        for out in ("a\r\n\n(1 rows affected)\n", "a\nb\r\n\r\n(1 rows affected)\r\n",
                    "a\r\r\n\r\n(1 rows affected)\r\n"):
            with self.subTest(out=out):
                dropped = [0]
                self.assertEqual(rows_of(out, 1, dropped), [])
                self.assertGreater(dropped[0], 0)

    def test_carriage_return_without_a_count_line_is_refused(self):
        for out in ("ab\r\n", "ab\r\n\n", "\rab\n", "x\nab\r\n"):
            with self.subTest(out=out):
                dropped = [0]
                self.assertEqual(rows_of(out, 1, dropped), [])
                self.assertGreater(dropped[0], 0)

    def test_no_rows(self):
        for out in ("", "\n", "(0 rows affected)\n", "\n(0 rows affected)\n"):
            dropped = [0]
            self.assertEqual(rows_of(out, 1, dropped), [])
            self.assertEqual(dropped, [0], ascii(out))


class ReportTests(unittest.TestCase):
    def test_separators_cannot_break_a_line_of_the_report(self):
        for c in NOT_LINE_ENDS:
            self.assertEqual(len(esc("a" + c + "b").splitlines()), 1, ascii(c))
        data, _ = collected(["Shop"])
        data["results"]["server"]["S10"] = {"rows": [["a" + "".join(NOT_LINE_ENDS) + "b"]]}
        for text in (render_markdown(data)[0], render_html(data)[0]):
            self.assertFalse(set(NOT_LINE_ENDS) & set(text))


if __name__ == "__main__":
    unittest.main()
