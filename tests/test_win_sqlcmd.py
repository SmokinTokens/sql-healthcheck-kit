"""Windows path (sqlhc/win_sqlcmd.py) with a fake sqlcmd and a faked platform.

These tests run on Linux. They prove what the kit sends and how it reads an answer.
They do not prove that a real sqlcmd.exe on Windows behaves like the fake one.
"""
import contextlib
import ctypes
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlhc import checks, runner, win_sqlcmd  # noqa: E402
from sqlhc.runner import SEP, GuardError, Sqlcmd, rows_of  # noqa: E402
from sqlhc.win_sqlcmd import ENCODING_SQL, ENCODING_TEXT, WindowsSqlcmd  # noqa: E402

CANARY = "canary-pw-5512"
ODBC = "Sqlcmd: '--version': Unknown Option. Enter '-?' for help.\n"
ODBC15 = "Sqlcmd: Error: '-' or '/' does not have an associated argument.\r\n"  # 15.0.1300.359 on Windows
GO = "Version: v1.11.0\n"
FAKE = """#!%(python)s
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
if sys.argv[1:] == ["--version"]:
    sys.stdout.write(open(os.path.join(here, "version.txt")).read())
    sys.exit(int(open(os.path.join(here, "version.rc")).read()))
name = sys.argv[sys.argv.index("-i") + 1]
with open(name, "rb") as f:
    sql = f.read().decode("ascii")
with open(os.path.join(here, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "files": os.listdir("."), "sql": sql,
                        "mode": os.stat(".").st_mode & 0o777, "stdin": sys.stdin.read(),
                        "settings": sorted(k for k in os.environ if k.startswith(("SQLCMD", "OSQL"))),
                        "pw": os.environ.get("SQLCMDPASSWORD")}) + "\\n")
probe = "NCHAR(24215)" in sql and os.path.exists(os.path.join(here, "probe.bin"))
sys.stdout.buffer.write(open(os.path.join(here, "probe.bin" if probe else "out.bin"), "rb").read())
if probe:
    sys.exit(0)
sys.stderr.buffer.write(open(os.path.join(here, "err.bin"), "rb").read())
sys.exit(int(open(os.path.join(here, "rc")).read()))
"""


class WindowsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, "bin")
        self.temp = os.path.join(tmp.name, "te,mp dir")  # a comma and a space, on purpose
        os.mkdir(self.dir)
        os.mkdir(self.temp)
        self.exe = self.program("sqlcmd.exe")
        self.answer(b"1\r\n\r\n(1 rows affected)\r\n")
        self.version(ODBC, 1)
        self.put("probe.bin", (ENCODING_TEXT + "\r\n\r\n(1 rows affected)\r\n").encode())
        for p in (mock.patch.dict(os.environ, {"SQLCMDPASSWORD": CANARY}),
                  mock.patch.object(win_sqlcmd, "on_windows", return_value=True),
                  mock.patch.object(tempfile, "tempdir", self.temp)):
            p.start()
            self.addCleanup(p.stop)

    def program(self, name, folder=None):
        path = os.path.join(folder or self.dir, name)
        with open(path, "w") as f:
            f.write(FAKE % {"python": sys.executable})
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def put(self, name, data):
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(data)

    def answer(self, out, err=b"", rc=0):
        self.put("out.bin", out)
        self.put("err.bin", err)
        self.put("rc", str(rc).encode())

    def version(self, text, rc):
        self.put("version.txt", text.encode())
        self.put("version.rc", str(rc).encode())

    def conn(self, **kw):
        kw.setdefault("user", None if kw.get("windows_auth") else "hc_reader")
        kw.setdefault("sqlcmd", self.exe)
        return WindowsSqlcmd(r"sql01\prod", **kw)

    def calls(self):
        """Every call but the encoding test."""
        return [c for c in self.all_calls() if c["sql"] != ENCODING_SQL + "\r\nGO\r\n"]

    def all_calls(self):
        path = os.path.join(self.dir, "calls.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]


class RunTests(WindowsCase):
    def test_arguments_and_file(self):
        rc, out, err = self.conn().query("SELECT 1\nFROM t", "Shop")
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(rows_of(out, 1), [["1"]])
        call, = self.calls()
        self.assertEqual(call["argv"], ["-S", r"sql01\prod", "-U", "hc_reader", "-d", "Shop", "-b", "-r1",
                                        "-x", "-W", "-h", "-1", "-s", SEP, "-f", "o:65001", "-i", "query.sql"])
        self.assertEqual(call["sql"], "SELECT 1\r\nFROM t\r\nGO\r\n")
        self.assertEqual(call["files"], ["query.sql"])
        self.assertEqual(call["mode"], 0o700)
        self.assertEqual(call["stdin"], "")

    def test_sql_login_gets_the_password_and_no_other_setting(self):
        # SQLCMDINI names a script that sqlcmd runs at the start, unless -X1 is there.
        more = {"SQLCMDINI": "start.sql", "SQLCMDUSER": "sa", "OSQLPASSWORD": "x"}
        with mock.patch.dict(os.environ, more):
            self.conn().query("SELECT 1")
            self.assertEqual(os.environ["SQLCMDINI"], "start.sql")
        for call in self.all_calls():
            self.assertNotIn("-X1", call["argv"])
            self.assertEqual((call["settings"], call["pw"]), (["SQLCMDPASSWORD"], CANARY))
            self.assertNotIn(CANARY, " ".join(call["argv"]))

    def test_windows_login_keeps_x1_and_gets_no_setting(self):
        self.conn(windows_auth=True).query("SELECT 1")
        for call in self.all_calls():
            self.assertIn("-X1", call["argv"])
            self.assertEqual(call["settings"], [])

    def test_sql_with_an_operating_system_command_is_refused(self):
        for sql in ("SELECT 1\n!!dir", "SELECT 1\n  !! dir", "SELECT 1\n:!!dir", "SELECT 1\n:r x.sql", "SELECT 1\nED",
                    "SELECT 1\n\ted\n"):
            rc, out, err = win_sqlcmd.run([self.exe], sql, 5)
            self.assertEqual((rc, out), (1, ""), sql)
            self.assertIn("query refused", err)
        self.assertEqual(self.all_calls(), [])

    def test_no_query_of_the_kit_looks_like_a_command(self):
        for c in checks.SERVER_CHECKS + checks.DB_CHECKS + [checks.PRIV_PROBE, checks.DB_PRIV_PROBE]:
            self.assertIsNone(win_sqlcmd._COMMAND.search(c["sql"]), c["id"] if "id" in c else c["cols"])

    def test_child_does_not_get_our_standard_input(self):
        conn = self.conn()
        r, w = os.pipe()
        os.write(w, b"typed by the user\n")
        os.close(w)
        saved = os.dup(0)
        try:
            os.dup2(r, 0)
            conn.query("SELECT 1")
        finally:
            os.dup2(saved, 0)
            os.close(saved)
            os.close(r)
        self.assertEqual([c["stdin"] for c in self.all_calls()], ["", ""])

    def test_password_only_in_environment(self):
        self.conn().query("SELECT 1")
        self.assertEqual(len(self.all_calls()), 2)
        for call in self.all_calls():
            self.assertEqual(call["pw"], CANARY)
            self.assertNotIn(CANARY, json.dumps([call["argv"], call["sql"], call["cwd"], call["files"]]))

    def test_folder_is_removed(self):
        conn = self.conn()
        conn.query("SELECT 1")
        self.answer(b"", b"boom", 1)
        conn.query("SELECT 1")
        with mock.patch.object(win_sqlcmd.subprocess, "run", side_effect=subprocess.TimeoutExpired("sqlcmd", 1)):
            with self.assertRaises(subprocess.TimeoutExpired):
                conn.query("SELECT 1")
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(os.listdir(self.temp), [])

    def test_cleanup_failure_does_not_lose_the_result(self):
        def locked(path, ignore_errors=False, **kw):
            if not ignore_errors:
                raise PermissionError(path)
        with mock.patch.object(win_sqlcmd.shutil, "rmtree", side_effect=locked):
            self.assertEqual(self.conn().query("SELECT 1")[0], 0)

    def test_guard_runs_first(self):
        conn = self.conn()
        for sql in ("DELETE FROM t", "SELECT 1\nGO\nSELECT 2", "SELECT 1\n:r other.sql", "SELECT 1\n  :quit",
                    "SELECT 1\n!!dir", "SELECT 1 -- x", "SELECT $(var)", "SELECT 'a\nGO\nb'"):
            with mock.patch.object(win_sqlcmd.tempfile, "mkdtemp") as made, self.assertRaises(GuardError, msg=sql):
                conn.query(sql)
            made.assert_not_called()
        self.assertEqual(self.all_calls(), [])

    def test_bad_database_name_runs_nothing(self):
        self.assertEqual(self.conn().query("SELECT 1", "a;b")[0], 1)
        self.assertEqual(self.all_calls(), [])

    def test_text_that_is_not_plain_ascii_is_refused(self):
        conn = self.conn()
        for sql in ("SELECT N'\u00fc'", "SELECT 1\r:quit", "SELECT 1\x0b", "SELECT 1\x1a"):
            rc, out, err = conn.query(sql)
            self.assertEqual((rc, out), (1, ""), sql)
            self.assertIn("plain ASCII", err)
        self.assertEqual(self.calls(), [])  # only the encoding test ran
        self.assertEqual(len(self.all_calls()), 1)

    def test_every_shipped_query_is_accepted(self):
        conn = self.conn()
        sqls = [str(c["sql"]) for c in checks.SERVER_CHECKS + checks.DB_CHECKS]
        sqls += [str(checks.PRIV_PROBE["sql"]), str(checks.DB_PRIV_PROBE["sql"]), runner.RESTRICTED_SQL]
        for sql in sqls:
            self.assertEqual(conn.query(sql)[0], 0, sql[:60])
        self.assertEqual([c["sql"].replace("\r\n", "\n") for c in self.calls()], [s + "\nGO\n" for s in sqls])

    def test_exit_code_and_error_text(self):
        self.answer("Msg 208, Level 16\r\n".encode(), "Fehler \u00fc".encode("cp850"), 1)
        rc, out, err = self.conn().query("SELECT 1")
        self.assertEqual(rc, 1)
        self.assertIn("Msg 208", out)
        self.assertEqual(err, "Fehler \ufffd")

    def test_utf8_names(self):
        self.answer(("K\u00fcche" + SEP + "\u5e97\r\n\r\n(1 rows affected)\r\n").encode())
        rc, out, _ = self.conn().query("SELECT 1")
        self.assertEqual((rc, rows_of(out, 2)), (0, [["K\u00fcche", "\u5e97"]]))

    def test_byte_order_mark_is_refused(self):
        # The same bytes can be the first character of the first name, so they are never dropped.
        for text in ("K\u00fcche\r\n\r\n(1 rows affected)\r\n", "\r\n(0 rows affected)\r\n"):
            self.answer(b"\xef\xbb\xbf" + text.encode())
            rc, out, err = self.conn().query("SELECT 1")
            self.assertEqual((rc, out), (1, ""), text)
            self.assertIn("starts with U+FEFF", err)

    def test_sqlcmd_that_always_writes_a_byte_order_mark_stops_the_run(self):
        self.put("probe.bin", b"\xef\xbb\xbf" + (ENCODING_TEXT + "\r\n\r\n(1 rows affected)\r\n").encode())
        with self.assertRaises(SystemExit) as cm:
            runner.collect(self.conn())
        self.assertIn("starts with U+FEFF", str(cm.exception))
        self.assertEqual(self.calls(), [])  # only the encoding test ran

    def test_console_code_page_output_is_refused(self):
        self.answer("K\u00fcche\r\n\r\n(1 rows affected)\r\n".encode("cp850"))
        rc, out, err = self.conn().query("SELECT 1")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("not valid UTF-8", err)

    def test_missing_english_count_line_is_refused(self):
        for text in ("a\r\n\r\n(1 Zeilen betroffen)\r\n", "a\r\n", "", "a\r\n\r\n(1 rows affected)\r\n1> ",
                     "a\n(1 row affected)\n\n(2 Zeilen betroffen)\n"):
            self.answer(text.encode())
            rc, out, err = self.conn().query("SELECT 1")
            self.assertEqual((rc, out), (1, ""), text)
            self.assertIn("rows affected", err)

    def test_zero_rows_and_warning_on_stderr(self):
        self.answer(b"\r\n(0 rows affected)\r\n", b"Warning: Null value is eliminated by an aggregate.\r\n")
        rc, out, _ = self.conn().query("SELECT 1")
        dropped = [0]
        self.assertEqual((rc, rows_of(out, 1, dropped), dropped), (0, [], [0]))

    def test_messages_fit_the_report_limit(self):
        # run_check keeps the first line of an error, 200 characters.
        self.answer(b"a\r\n")
        got = runner.run_check(self.conn(), {"sql": "SELECT 1", "cols": ["a"]}, "master")
        self.assertTrue(got["error"].endswith("NOCOUNT is on for this login"), got)

    def test_unusable_output_stops_the_privilege_probe(self):
        self.answer(b"0\r\n")
        with self.assertRaises(SystemExit) as cm:
            runner.collect(self.conn())
        self.assertIn("rows affected", str(cm.exception))


class LayoutTests(WindowsCase):
    """Names must arrive unchanged or not at all (rows_of alone would change these)."""
    BAD = ("Shop\u2028", "Shop\u2029", "Shop\x85", "Shop\x0b", "Shop\x0c", "Shop\x1c", "Sh\u2028op", "Shop\r",
           "Shop\x00", "Shop\u00a0", "\u3000Shop", "Shop\r\n", "\r\nShop")

    def output(self, *names):
        return ("\r\n".join(names) + "\r\n\r\n(%d rows affected)\r\n" % len(names)).encode()

    def test_check_reports_an_error(self):
        chk = {"sql": "SELECT 1", "cols": ["name"]}
        for name in self.BAD:
            for names in ((name,), (name, "Other"), ("Other", name)):
                self.answer(self.output(*names))
                got = runner.run_check(self.conn(), chk, "master")
                self.assertIn("error", got, ascii(names))
                self.assertNotIn("rows", got, ascii(names))

    def test_first_name_that_starts_with_feff(self):
        for cols, rows in ((1, ("\ufeffShop",)), (1, ("\ufeffShop", "Other")), (2, ("\ufeffShop" + SEP + "x",)),
                           (1, ("\ufeff",)), (2, ("\ufeff" + SEP + "x",)), (1, ("\ufeff\ufeffShop",))):
            self.answer(self.output(*rows))
            got = runner.run_check(self.conn(), {"sql": "SELECT 1", "cols": ["c"] * cols}, "master")
            self.assertNotIn("rows", got, ascii(rows))
            self.assertIn("starts with U+FEFF", got["error"], ascii(rows))

    def test_feff_in_another_place_is_kept(self):
        names = ["Shop\ufeff", "\ufeffShop", "Sh\ufeffop"]
        self.answer(self.output(*names))
        got = runner.run_check(self.conn(), {"sql": "SELECT 1", "cols": ["name"]}, "master")
        self.assertEqual(got, {"rows": [[n] for n in names]})

    def test_warning_line_can_be_a_part_of_a_name(self):
        text = "Warning: Null value is eliminated by an aggregate."
        for cols, rows in ((1, ("Shop\r\n" + text,)), (1, ("Other", "Shop\r\n" + text)), (1, (text,)),
                           (2, ("a" + SEP + "Shop\r\n" + text,)), (1, ("Shop\r\nWarning: ",))):
            self.answer(self.output(*rows))
            got = runner.run_check(self.conn(), {"sql": "SELECT 1", "cols": ["c"] * cols}, "master")
            self.assertNotIn("rows", got, rows)
            self.assertIn("part of a name", got["error"], rows)
        # In front of the rows, or after the count: refused too, never dropped without a word.
        for out in (text + "\r\na\r\n\r\n(1 rows affected)\r\n", "a\r\n\r\n(1 rows affected)\r\n" + text + "\r\n"):
            self.answer(out.encode())
            self.assertEqual(self.conn().query("SELECT 1")[:2], (1, ""), out)

    def test_the_empty_line_has_one_place(self):
        for out in ("a\r\n(1 rows affected)\r\n", "\r\na\r\n(1 rows affected)\r\n",
                    "a\r\n\r\n\r\n(1 rows affected)\r\n"):
            self.answer(out.encode())
            rc, out, err = self.conn().query("SELECT 1")
            self.assertEqual((rc, out), (1, ""))
            self.assertIn("one empty line", err)

    def test_line_break_in_the_middle_of_a_name(self):
        self.answer(self.output("Shop\r\nfake"))
        got = runner.run_check(self.conn(), {"sql": "SELECT 1", "cols": ["name"]}, "master")
        self.assertEqual(got["rows"], [])
        self.assertIn("could not be parsed", got["error"])

    def test_database_list_keeps_no_changed_name(self):
        zeros = {len(p["cols"]): SEP.join(["0"] * len(p["cols"])) for p in (checks.PRIV_PROBE, checks.DB_PRIV_PROBE)}

        def answer(cmd, sql, timeout, env=None):
            if "HAS_DBACCESS(name) = 1" in sql:
                return real_run(cmd, sql, timeout, env)
            if sql == ENCODING_SQL:
                return 0, ENCODING_TEXT + "\n\n(1 rows affected)\n", ""
            for probe in (checks.PRIV_PROBE, checks.DB_PRIV_PROBE):
                if sql == probe["sql"]:
                    return 0, zeros[len(probe["cols"])] + "\n\n(1 rows affected)\n", ""
            return 0, "\n(0 rows affected)\n", ""
        real_run = win_sqlcmd.run
        with mock.patch.object(win_sqlcmd, "run", side_effect=answer):
            self.answer(self.output("Shop"))
            self.assertEqual(runner.collect(self.conn())["dbs"], ["Shop"])
            for name, why in (("Shop\u2028", "unusual line separator"), ("Shop\r\nWarning: x", "part of a name"),
                              ("\ufeffShop", "starts with U+FEFF")):
                self.answer(self.output(name))
                data = runner.collect(self.conn())
                self.assertEqual(data["dbs"], [])
                self.assertIn(why, data["results"]["server"]["DBLIST"]["error"])

    def test_ordinary_values_pass(self):
        rows = ["K\u00fcche\u00a0\u5e97" + SEP + "", "a b" + SEP + "\tselect 1", "NULL" + SEP + " x"]
        self.answer(self.output(*rows))
        rc, out, _ = self.conn().query("SELECT 1")
        self.assertEqual((rc, rows_of(out, 2)), (0, [["K\u00fcche\u00a0\u5e97", ""], ["a b", "\tselect 1"], ["NULL", " x"]]))

    def test_warning_with_a_separator_is_a_row(self):
        self.answer(self.output("Warning: x" + SEP + "y"))
        rc, out, _ = self.conn().query("SELECT 1")
        self.assertEqual((rc, rows_of(out, 2)), (0, [["Warning: x", "y"]]))
        # After the count line it is not a row, and the count line is not the last line.
        self.answer(self.output("a" + SEP + "b") + ("Warning: x" + SEP + "y\r\n").encode())
        rc, out, err = self.conn().query("SELECT 1")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("does not end with", err)


class StartTests(WindowsCase):
    def refused(self, text, **kw):
        with self.assertRaises(SystemExit) as cm:
            self.conn(**kw)
        self.assertIn(text, str(cm.exception))
        self.assertNotIn(CANARY, str(cm.exception))
        self.assertEqual(self.all_calls(), [])

    def test_go_with_windows_login_gets_no_f_option(self):
        self.version(GO, 0)
        self.conn(windows_auth=True).query("SELECT 1")
        argv = self.calls()[0]["argv"]
        self.assertIn("-E", argv)
        self.assertNotIn("-f", argv)

    def test_the_odbc_answer_of_version_15_is_known(self):
        self.version(ODBC15, 1)
        for kw in ({}, {"windows_auth": True}):
            conn = self.conn(**kw)
            self.assertEqual(conn.options, ["-f", "o:65001"])
            self.assertEqual(conn.base[3:], ["-E"] if kw else ["-U", "hc_reader"])

    def test_no_user_or_no_password_is_refused(self):
        self.refused("give --user", user=None)
        with mock.patch.dict(os.environ, {"SQLCMDPASSWORD": ""}):
            self.refused("SQLCMDPASSWORD is not set")

    def test_go_with_sql_login_is_refused(self):
        self.version(GO, 0)
        self.refused("Go sqlcmd")

    def test_unknown_sqlcmd_is_refused_for_both_logins(self):
        self.version("Sqlcmd: '--version': Unbekannte Option.\n", 1)
        self.refused("could not tell which sqlcmd")
        self.refused("could not tell which sqlcmd", windows_auth=True)

    def test_missing_program(self):
        self.refused("not found", sqlcmd=os.path.join(self.dir, "none.exe"))

    def test_batch_file_is_refused(self):
        self.refused("not an .exe file", sqlcmd=self.program("sqlcmd.cmd"))

    def test_program_in_current_folder_needs_a_full_path(self):
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.dir)
        with mock.patch.dict(os.environ, {"PATH": self.dir}):
            self.refused("current folder", sqlcmd="sqlcmd.exe")
        self.assertEqual(self.conn(sqlcmd=self.exe).base[0], self.exe)

    def test_found_on_path_runs_with_full_path(self):
        with mock.patch.dict(os.environ, {"PATH": self.dir + os.pathsep + os.environ["PATH"]}):
            self.assertEqual(self.conn(sqlcmd="sqlcmd.exe").base[0], self.exe)

    def test_container_option_is_refused(self):
        self.refused("--docker", docker="lab")


class FlavorTests(unittest.TestCase):
    """No program starts here, so these tests also run on Windows."""
    def flavor(self, text, rc, stream="stderr"):
        parts = {"stdout": b"", "stderr": b"", stream: text if isinstance(text, bytes) else text.encode()}
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], rc, **parts)):
            return win_sqlcmd.flavor("sqlcmd.exe")

    def test_known_answers(self):
        for stream in ("stdout", "stderr"):
            self.assertEqual(self.flavor(ODBC15, 1, stream), "odbc")
            self.assertEqual(self.flavor(ODBC, 1, stream), "odbc")
        self.assertEqual(self.flavor(GO, 0, "stdout"), "go")

    def test_anything_else_stays_unknown(self):
        for text, rc in ((ODBC15, 0), (ODBC15, -9), ("", 1), ("x " + ODBC15, 1), (ODBC15.encode() + b"\xff", 1),
                         ("Sqlcmd: Error: Login failed for user 'x'.\n", 1)):
            self.assertEqual(self.flavor(text, rc), "unknown", (text, rc))

    def test_a_program_that_does_not_run_stays_unknown(self):
        for problem in (OSError("x"), subprocess.TimeoutExpired("x", 15)):
            with mock.patch.object(subprocess, "run", side_effect=problem):
                self.assertEqual(win_sqlcmd.flavor("sqlcmd.exe"), "unknown")


class EncodingTests(WindowsCase):
    def test_sent_once_and_first(self):
        conn = self.conn()
        conn.query("SELECT 1")
        conn.query("SELECT 2")
        self.assertEqual([c["sql"].split("\r\n")[0] for c in self.all_calls()], [ENCODING_SQL, "SELECT 1", "SELECT 2"])

    def test_lost_or_changed_characters_stop_the_run(self):
        for text in ("???", "\u00fc??", "\u251c\u255d\u2568\u00c2\u03c5\u2551\u00f9"):
            self.put("probe.bin", (text + "\r\n\r\n(1 rows affected)\r\n").encode())
            rc, out, err = self.conn().query("SELECT 1")
            self.assertEqual((rc, out), (1, ""), text)
            self.assertIn("changed the characters", err)
        self.assertEqual(self.calls(), [])

    def test_failed_login_gives_its_own_error(self):
        os.remove(os.path.join(self.dir, "probe.bin"))
        self.answer(b"", b"Sqlcmd: Error: Login failed for user 'hc_reader'.", 1)
        self.assertEqual(self.conn().query("SELECT 1"), (1, "", "Sqlcmd: Error: Login failed for user 'hc_reader'."))


class FakeConsole:
    """The two console calls of kernel32. page 0 = no console."""
    def __init__(self, page):
        self.page, self.set = page, []
        self.refuses = ()  # pages that Windows does not set
        self.ignores = False  # says yes and sets nothing

    def GetConsoleOutputCP(self):
        return self.page

    def SetConsoleOutputCP(self, page):
        self.set.append(page)
        if not self.page or page in self.refuses:
            return 0
        if self.ignores:
            return 1
        self.page = page
        return 1


class ConsoleTests(unittest.TestCase):
    """The code page of the console window. No program starts here, so these tests also run on Windows."""
    GOOD = (0, ENCODING_TEXT + "\n\n(1 rows affected)\n", "")

    def start(self, page=437):
        self.console, self.seen = FakeConsole(page), []
        self.fails = self.leaves = None
        for p in (mock.patch.object(win_sqlcmd, "_kernel32", return_value=self.console),
                  mock.patch.object(win_sqlcmd, "find", return_value="sqlcmd.exe"),
                  mock.patch.object(win_sqlcmd, "flavor", return_value="odbc"),
                  mock.patch.object(win_sqlcmd, "run", side_effect=self.sqlcmd)):
            p.start()
            self.addCleanup(p.stop)
        return WindowsSqlcmd("srv", windows_auth=True)

    def sqlcmd(self, cmd, sql, timeout, env=None):
        self.seen.append(self.console.page)
        if self.leaves:
            self.console.page = self.leaves
        if self.fails:
            raise self.fails
        return self.GOOD

    def test_utf8_before_the_first_sqlcmd_and_the_old_page_after(self):
        conn = self.start()
        self.assertEqual(conn.query("SELECT 1")[0], 0)
        self.assertEqual((self.seen, self.console.page), ([65001, 65001], 437))

    def test_old_page_comes_back_after_an_error(self):
        conn = self.start()
        for problem in (subprocess.TimeoutExpired("sqlcmd", 1), OSError("x"), KeyboardInterrupt()):
            self.fails = problem
            with self.assertRaises(type(problem)):
                conn.query("SELECT 1")
            self.assertEqual(self.console.page, 437, problem)
        self.assertEqual(self.seen, [65001, 65001, 65001])

    def test_old_page_comes_back_after_a_refused_test_text(self):
        conn = self.start()
        self.GOOD = (0, "???\n\n(1 rows affected)\n", "")
        self.assertEqual(conn.query("SELECT 1")[0], 1)
        self.assertEqual((len(self.seen), self.console.page), (1, 437))  # refused, and not sent again

    def test_a_page_that_sqlcmd_leaves_is_replaced_by_the_old_one(self):
        conn = self.start()
        self.leaves = 850
        conn.query("SELECT 1")
        self.assertEqual(self.console.page, 437)

    def test_a_change_between_two_queries_does_not_reach_the_next_one(self):
        conn = self.start()
        with win_sqlcmd.utf8_console():
            conn.query("SELECT 1")
            self.console.page = 1252  # another program in the same window
            conn.query("SELECT 2")
        self.assertEqual(self.seen, [65001, 65001, 65001])
        self.assertEqual(self.console.page, 437)

    def test_a_refused_page_sends_no_query(self):
        for first_works in (False, True):  # True: the test text was right before, in the same run
            for how in ("refuses", "ignores"):
                conn = self.start()
                if first_works:
                    self.assertEqual(conn.query("SELECT 1")[0], 0)
                sent = len(self.seen)
                setattr(self.console, how, (65001,) if how == "refuses" else True)
                rc, out, err = conn.query("SELECT 2")
                self.assertEqual((rc, out, len(self.seen), self.console.page), (1, "", sent, 437), (first_works, how))
                self.assertIn("did not set this console window to UTF-8", err)
                mock.patch.stopall()

    def test_works_again_when_the_page_can_be_set_again(self):
        conn = self.start()
        self.console.refuses = (65001,)
        self.assertEqual(conn.query("SELECT 1")[0], 1)
        self.console.refuses = ()
        self.assertEqual(conn.query("SELECT 1")[0], 0)
        self.assertEqual(self.seen, [65001, 65001])

    def test_a_console_that_goes_away_needs_the_test_text_again(self):
        conn = self.start()
        self.assertEqual(conn.query("SELECT 1")[0], 0)
        self.console.page = 0
        self.GOOD = (0, "???\n\n(1 rows affected)\n", "")
        self.assertEqual(conn.query("SELECT 2")[0], 1)
        self.assertEqual(len(self.seen), 3)  # the test text only, not the query

    def test_an_old_page_that_does_not_come_back_is_said(self):
        for end in (None, OSError("x")):
            self.start()
            self.console.refuses = (437,)
            said = io.StringIO()
            with contextlib.redirect_stderr(said):
                try:
                    with win_sqlcmd.utf8_console():
                        if end:
                            raise end
                    self.assertIsNone(end)
                except OSError as e:
                    self.assertIs(e, end)  # the note does not hide the first error
            self.assertIn("chcp 437", said.getvalue())
            mock.patch.stopall()
        self.start()
        said = io.StringIO()
        with contextlib.redirect_stderr(said), win_sqlcmd.utf8_console():
            pass
        self.assertEqual(said.getvalue(), "")

    def test_a_refusal_counts_also_when_the_page_is_utf8_already(self):
        conn = self.start(65001)
        self.console.refuses = (65001,)
        self.assertEqual(conn.query("SELECT 1")[:2], (1, ""))
        self.assertEqual(self.seen, [])

    def test_a_note_that_cannot_be_written_hides_nothing(self):
        for broken in (BrokenPipeError("closed"), ValueError("closed file")):
            for end in (None, OSError("x"), KeyboardInterrupt()):
                self.start()
                self.console.refuses = (437,)
                with mock.patch.object(win_sqlcmd.sys, "stderr", mock.Mock(**{"write.side_effect": broken})):
                    try:
                        with win_sqlcmd.utf8_console():
                            if end:
                                raise end
                        self.assertIsNone(end)
                    except (OSError, KeyboardInterrupt) as e:
                        self.assertIs(e, end)
                mock.patch.stopall()

    def test_no_console_is_not_an_error(self):
        conn = self.start(0)
        self.assertEqual(conn.query("SELECT 1")[0], 0)
        self.assertEqual((self.seen, self.console.set), ([0, 0], []))

    def test_the_whole_run_is_in_utf8_and_the_old_page_comes_back(self):
        self.start()
        for end in (None, SystemExit("refusing to run"), KeyboardInterrupt(), OSError("x")):
            during = []

            def main(argv):
                during.append(self.console.page)
                if end:
                    raise end
                return 0
            with mock.patch.object(runner, "Sqlcmd", runner.Sqlcmd), mock.patch.object(runner, "main", main), \
                    mock.patch.object(win_sqlcmd, "on_windows", return_value=True), \
                    mock.patch.object(win_sqlcmd, "MIN_PYTHON", (3, 0)), contextlib.redirect_stderr(io.StringIO()):
                if end:
                    with self.assertRaises(type(end)):
                        win_sqlcmd.main([])
                else:
                    self.assertEqual(win_sqlcmd.main([]), 0)
            self.assertEqual((during, self.console.page), ([65001], 437), end)


class Kernel32Tests(unittest.TestCase):
    def test_none_on_a_system_without_it(self):
        with mock.patch.object(ctypes, "WinDLL", None, create=True):
            self.assertIsNone(win_sqlcmd._kernel32())

    def test_loads_kernel32_and_declares_both_calls(self):
        with mock.patch.object(ctypes, "WinDLL", create=True) as load:
            k = win_sqlcmd._kernel32()
        load.assert_called_once_with("kernel32", use_last_error=True)
        self.assertEqual((k.GetConsoleOutputCP.argtypes, k.GetConsoleOutputCP.restype), ([], ctypes.c_uint))
        self.assertEqual((k.SetConsoleOutputCP.argtypes, k.SetConsoleOutputCP.restype), ([ctypes.c_uint], ctypes.c_int))


class MainTests(WindowsCase):
    def test_refuses_another_platform(self):
        with mock.patch.object(win_sqlcmd, "on_windows", return_value=False), self.assertRaises(SystemExit) as cm:
            win_sqlcmd.main(["--server", "x", "-E"])
        self.assertIn("python3 -m sqlhc", str(cm.exception))

    def test_refuses_an_old_python(self):
        with mock.patch.object(win_sqlcmd, "MIN_PYTHON", (99, 0)), \
                mock.patch.object(runner, "main") as main, self.assertRaises(SystemExit) as cm:
            win_sqlcmd.main(["--server", "x", "-E"])
        self.assertIn("Python 99.0", str(cm.exception))
        main.assert_not_called()

    # Keep the name: a test run on Windows leaves this test out by name.
    def test_uses_the_windows_class_and_says_not_proven(self):
        seen = []

        def collect(conn, *a):
            seen.append(conn)
            raise SystemExit("stop here")
        said = io.StringIO()
        with mock.patch.object(runner, "Sqlcmd", runner.Sqlcmd), mock.patch.object(runner, "collect", collect), \
                mock.patch.object(win_sqlcmd, "MIN_PYTHON", (3, 0)), \
                contextlib.redirect_stderr(said), self.assertRaises(SystemExit):
            win_sqlcmd.main(["--server", "srv", "--user", "hc_reader", "--sqlcmd", self.exe])
        self.assertIsInstance(seen[0], runner.HangLimit)
        self.assertIsInstance(seen[0].conn, WindowsSqlcmd)
        self.assertIn(win_sqlcmd.NOTICE, said.getvalue())
        self.assertIs(runner.Sqlcmd, Sqlcmd)


class ClaimTests(unittest.TestCase):
    """What the code and the docs say about Windows is what ran, with its limits. No program starts here."""
    RAN = ("SQL login", "SQL Server 17.0 Express", "15.0.1300.359", "English Windows",
           "Windows login", "SQL Server 2022 Developer", "16.0.1000.6")
    NOT_COVERED = ("domain login", "remote server", "Windows language", "Windows PowerShell 5.1", "Windows 10 or 11")

    @staticmethod
    def read(page):
        with open(os.path.join(ROOT, page), encoding="utf-8") as f:
            return " ".join(f.read().split())

    def test_page_and_code_name_what_ran_and_what_did_not(self):
        page = self.read("docs/windows.md")
        tested = page.partition("## What was tested")[2]
        ran, _, not_covered = tested.partition("**Not covered:**")
        doc = " ".join(str(win_sqlcmd.__doc__).split())
        for fact in self.RAN:
            self.assertIn(fact, ran)
            self.assertIn(fact, doc)
            self.assertIn(fact, win_sqlcmd.NOTICE)
        for limit in self.NOT_COVERED:
            self.assertIn(limit, not_covered)
            self.assertIn(limit, doc)
        self.assertIn("two setups only", win_sqlcmd.NOTICE)

    def test_nothing_still_says_that_no_run_exists(self):
        for text in (str(win_sqlcmd.__doc__), win_sqlcmd.NOTICE, self.read("docs/windows.md")):
            self.assertNotRegex(text, r"(?i)not proven|no complete run")

    def test_user_docs_link_the_page(self):
        for page, link in (("README.md", "(docs/windows.md)"), ("docs/safety.md", "(windows.md)"),
                           ("docs/run-the-collector.md", "(windows.md)"), ("docs/connection-edges.md", "(windows.md)")):
            self.assertIn(link, self.read(page), page)

    def test_no_page_says_that_windows_was_never_tested(self):
        for page in ("README.md", "docs/inherited-sql-server.md"):
            text = self.read(page)
            self.assertNotRegex(text, r"SQL Server on Windows, Azure SQL", page)
            self.assertIn("windows.md#what-was-tested)", text, page)
            self.assertIn("17.0 Express", text, page)

    def test_page_removes_only_a_login_that_this_run_created(self):
        page = self.read("docs/windows.md")
        self.assertIn(r"-E -b -i sql\grant-reader.sql $LASTEXITCODE", page)
        stop = page.index("do not remove any login")
        only = page.index("only if step 1 of this run created it")
        self.assertLess(page.index(r"sql\grant-reader.sql"), stop)
        self.assertLess(stop, only)
        self.assertLess(only, page.index(r"-i sql\remove-reader.sql"))

    def test_page_keeps_the_certificate_bypass_in_a_lab(self):
        page = self.read("docs/windows.md")
        self.assertIn("only in an isolated, disposable test lab", page)
        self.assertNotIn("your team accepts", page)

    def test_page_says_what_the_code_needs(self):
        page = self.read("docs/windows.md")
        self.assertIn("Python %d.%d or newer" % win_sqlcmd.MIN_PYTHON, page)
        self.assertIn("python -m sqlhc.win_sqlcmd --server", page)


class OtherPlatformTests(unittest.TestCase):
    def test_linux_call_is_unchanged(self):
        done = subprocess.CompletedProcess([], 0, stdout=b"x", stderr=b"y")
        with mock.patch.object(win_sqlcmd, "run") as win, \
                mock.patch("sqlhc.runner.shutil.which", return_value="/usr/bin/sqlcmd"), \
                mock.patch("sqlhc.runner.subprocess.run", return_value=done) as run:
            self.assertEqual(Sqlcmd("srv", windows_auth=True).query("SELECT 1", "Shop"), (0, "x", "y"))
        win.assert_not_called()
        run.assert_called_once_with(
            ["sqlcmd", "-S", "srv", "-E", "-d", "Shop", "-b", "-r1", "-X1", "-x", "-W", "-h", "-1", "-s", SEP,
             "-i", "/dev/stdin"], input=b"SELECT 1\nGO\n", capture_output=True, timeout=120)

    def test_platform_switch(self):
        self.assertEqual(win_sqlcmd.on_windows(), os.name == "nt")


if __name__ == "__main__":
    unittest.main()
