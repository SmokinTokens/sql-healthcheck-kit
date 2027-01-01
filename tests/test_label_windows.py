"""The label tool on Windows (sqlhc/win_private.py) with a faked platform. All names are invented.

These tests run on Linux with fake answers of Windows. They prove what the tool does with an answer.
They do not prove what a real Windows answers: only RealWindowsTests does, and it is skipped elsewhere.
"""
import dis
import json
import ntpath
import os
import signal
import subprocess
import sys
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from sqlhc import label, win_private  # noqa: E402
from test_label import LabelCase, run  # noqa: E402

USER = "S-1-5-21-1-2-3-1001"
GOOD = f"O:{USER}D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{USER})"
LIST = "new-labels-DO-NOT-SEND.json"


class WindowsCase(LabelCase):
    """label.main() as on Windows: no geteuid, and the answers of a private place unless a test changes them."""

    def setUp(self):
        super().setUp()
        self.first = self.save("run", run())
        self.answers = {"_handle": 7, "_final_path": "\\\\?\\C:\\Users\\numbat\\" + LIST, "_drive_type": 3,
                        "_volume_flags": 0x8 | 0x4, "_stored": GOOD, "_wanted": GOOD}
        self.created = []

        def create(path):
            self.created.append(path)
            return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        patches = [mock.patch.object(win_private, "on_windows", return_value=True),
                   mock.patch.object(win_private, "create", create),
                   mock.patch.object(sys, "version_info", (3, 13, 0)),
                   mock.patch.object(os, "geteuid", side_effect=AttributeError("Windows has no geteuid"), create=True)]
        for name in self.answers:
            patches.append(mock.patch.object(win_private, name, lambda *a, _n=name: self.answer(_n)))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def answer(self, name):
        value = self.answers[name]
        if isinstance(value, BaseException):
            raise value
        return value


class PrivatePlaceTests(WindowsCase):
    def test_writes_the_list_and_the_new_folder(self):
        code, out, err = self.call(self.first, "--out", self.path("new"), "--all-databases")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(label.WINDOWS_NOTE + "\n", out)
        self.assertEqual(self.created, [os.path.realpath(self.path(LIST))])
        self.assertEqual(sorted(os.listdir(self.path("new"))), ["report.html", "report.md", "results.json"])
        self.assertIn("Zebrafink", label.read_list(self.path(LIST))["databases"])

    def test_a_place_that_cannot_be_private(self):
        network = "\\\\?\\UNC\\files\\share\\" + LIST
        others = GOOD + "(A;;FR;;;BU)"
        for says, changes in (
                ("not on a local drive", {"_final_path": network}),
                ("not on a local drive", {"_drive_type": 4}),  # a network drive with a letter
                ("not on a local drive", {"_drive_type": 0}),
                ("not on a local drive", {"_final_path": "\\\\.\\NUL"}),
                ("no access rights", {"_volume_flags": 0x4}),  # FAT32, exFAT
                ("did not keep", {"_stored": others}),
                ("did not keep", {"_stored": GOOD.replace("D:P", "D:")}),  # the rights of the folder can come in
                ("did not keep", {"_stored": GOOD.replace("O:" + USER, "O:S-1-5-21-1-2-3-1002")}),
                ("did not keep", {"_stored": f"O:{USER}D:NO_ACCESS_CONTROL"}),
                ("did not keep", {"_stored": ""}),
                ("did not show", {"_stored": OSError(5, "Access is denied.")}),
                ("did not show", {"_final_path": OSError(1, "Incorrect function.")}),
                ("did not show", {"_volume_flags": OSError(1, "Incorrect function.")}),
                ("did not show", {"_wanted": OSError(1, "Incorrect function.")})):
            with self.subTest(changes=changes):
                good = dict(self.answers)
                self.answers.update(changes)
                err = self.refused(says, self.first, "--out", self.path("new"), "--all-databases")
                self.assertIn("the list cannot be private in this place", err)
                self.assertIn("--list", err)
                self.answers.update(good)

    def test_no_name_is_written_before_the_rights_are_known(self):
        sizes = []

        def problem(fd):
            sizes.append(os.fstat(fd).st_size)
            return "test"
        with mock.patch.object(win_private, "problem", problem):
            self.refused("test", self.first, "--out", self.path("new"), "--all-databases")
        self.assertEqual(sizes, [0])

    def test_notes_about_inheritance_are_no_difference(self):
        for text in (GOOD.replace("D:P", "D:PAI"), GOOD.replace("D:P", "D:PARAI")):
            self.assertTrue(win_private._same_rights(text, GOOD))
        self.assertFalse(win_private._same_rights(GOOD.replace("D:P", "D:AI"), GOOD))
        short = "O:LAD:P(A;;FA;;;SY)"  # Windows has short names for some accounts
        self.assertTrue(win_private._same_rights(short.replace("D:P", "D:PAI"), short))

    def test_only_the_user_administrators_and_the_system_get_rights(self):
        text = win_private.RIGHTS.format(user=USER)
        self.assertEqual(text, GOOD)
        self.assertEqual(text.count("("), 3)

    def test_nothing_is_left_after_ctrl_c(self):
        before = self.tree()
        for calls in ([KeyboardInterrupt], [None, KeyboardInterrupt], [None, None, None, KeyboardInterrupt]):
            with self.subTest(len(calls)), mock.patch("sqlhc.label.os.fsync", side_effect=calls), \
                    self.assertRaises(KeyboardInterrupt):
                self.call(self.first, "--out", self.path("new"))
            self.assertEqual(self.tree(), before)
        with mock.patch.object(win_private, "problem", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.call(self.first, "--out", self.path("new"))
        self.assertEqual(self.tree(), before)

    def ctrl_c_at(self, line):
        """Run the tool and press Ctrl+C just before this line of save(). True = the tool stopped."""
        pressed = []

        def trace(frame, event, arg):
            if frame.f_code is not label.save.__code__:
                return None
            if event == "line" and frame.f_lineno == line and not pressed:
                pressed.append(line)
                signal.raise_signal(signal.SIGINT)
            return trace
        before = sys.gettrace()
        sys.settrace(trace)
        try:
            code = self.call(self.first, "--out", self.path("new"))[0]
        except KeyboardInterrupt:
            return True
        finally:
            sys.settrace(before)
        self.assertEqual((code, pressed), (0, [line]))
        return False

    def test_ctrl_c_at_each_line_leaves_nothing_or_all(self):
        handler = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, handler)
        before, stopped = self.tree(), 0
        undo = {n for n, text in enumerate(self.source(), label.save.__code__.co_firstlineno)
                if "except BaseException" in text or "_undo(" in text or text.strip() == "raise"
                or "raise LabelError" in text}
        # dis, not code.co_lines(): that one is new in Python 3.10.
        lines = {n for _, n in dis.findlinestarts(label.save.__code__) if n} - undo - {label.save.__code__.co_firstlineno}
        for line in sorted(lines):
            with self.subTest(line=line):
                if self.ctrl_c_at(line):
                    stopped += 1
                    self.assertEqual(self.tree(), before)
                else:
                    self.assertEqual(sorted(os.listdir(self.path("new"))), ["report.html", "report.md", "results.json"])
                    self.assertIn("databases", label.read_list(self.path(LIST)))
                    for name in os.listdir(self.path("new")):
                        os.unlink(self.path("new", name))
                    os.rmdir(self.path("new"))
                    os.unlink(self.path(LIST))
            self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        self.assertGreater(stopped, 8)

    @staticmethod
    def source():
        import inspect
        return inspect.getsource(label.save).splitlines()

    def test_a_second_ctrl_c_does_not_stop_the_cleaning(self):
        handler = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, handler)
        before, real = self.tree(), label._undo

        def undo(made, folder):
            signal.raise_signal(signal.SIGINT)
            real(made, folder)
        with mock.patch.object(label, "_undo", undo), \
                mock.patch("sqlhc.label.os.fsync", side_effect=[None, None, KeyboardInterrupt]), \
                self.assertRaises(KeyboardInterrupt):
            self.call(self.first, "--out", self.path("new"))
        self.assertEqual(self.tree(), before)

    def test_a_handler_that_never_stops_python_stays(self):
        # None = another program part set it, and Python could not put it back.
        for handler in (None, signal.SIG_IGN):
            with self.subTest(handler), mock.patch.object(signal, "getsignal", return_value=handler), \
                    mock.patch.object(signal, "signal", return_value=handler) as change:
                out = "new-" + str(handler is None)
                self.assertEqual(self.call(self.first, "--out", self.path(out))[0], 0)
                change.assert_not_called()

    def test_works_outside_the_main_thread(self):
        # Python can change what Ctrl+C does only in the main thread.
        codes = []
        t = threading.Thread(target=lambda: codes.append(self.call(self.first, "--out", self.path("new"))[0]))
        t.start()
        t.join()
        self.assertEqual(codes, [0])

    def test_nothing_is_left_when_the_list_cannot_be_made(self):
        with mock.patch.object(win_private, "create", side_effect=OSError(13, "Access is denied.")):
            self.refused("Access is denied.", self.first, "--out", self.path("new"))

    def test_an_old_python_is_refused(self):
        with mock.patch.object(sys, "version_info", (3, 12, 9)):
            self.refused("Python 3.13", self.first, "--out", self.path("new"))
        self.assertEqual(self.created, [])


class WindowsPathTests(unittest.TestCase):
    """The rules for places with the path functions of Windows. No file is made."""

    def setUp(self):
        p = mock.patch.object(os, "path", ntpath)
        p.start()
        self.addCleanup(p.stop)

    def test_inside_on_one_drive(self):
        for path, folder, want in ((r"C:\a\report\x.json", r"C:\a\report", True), (r"C:\a\report", r"C:\a\report", True),
                                   (r"C:\a\report2\x.json", r"C:\a\report", False), (r"C:\x.json", "C:\\", True),
                                   (r"c:\A\REPORT\x.json", r"C:\a\report", True)):
            with self.subTest(path):
                self.assertIs(label._inside(path, folder), want)

    def test_another_drive_is_not_inside(self):
        for path, folder in ((r"D:\list.json", r"C:\a\report"), (r"C:\list.json", r"\\files\share\report"),
                             (r"\\files\share\list.json", r"C:\a\report")):
            with self.subTest(path):
                self.assertIs(label._inside(path, folder), False)

    def test_special_names_are_refused(self):
        # "file:name" is a hidden stream of a file, and \\?\C:\x is a second spelling of C:\x.
        for path in (r"C:\a\notes.txt:list.json", r"\\?\C:\a\list.json", r"\\.\C:\a\list.json",
                     r"\\files\share\notes.txt:list.json"):
            with self.subTest(path):
                self.assertTrue(win_private.odd_path(path))
        for path in (r"C:\a\list.json", r"\\files\share\list.json", "D:\\"):
            with self.subTest(path):
                self.assertFalse(win_private.odd_path(path))


class SpecialNameTests(WindowsCase):
    def test_each_place_is_looked_at(self):
        for name, args in (("--list", ("--out", self.path("new"), "--list", self.path("odd.json"))),
                           ("--out", ("--out", self.path("odd"), "--list", self.path("list.json")))):
            with self.subTest(name), \
                    mock.patch.object(win_private, "odd_path", lambda p: os.path.basename(p).startswith("odd")):
                self.refused("ordinary path", self.first, *args)
        with mock.patch.object(win_private, "odd_path", lambda p: p == os.path.realpath(self.first)):
            self.refused("ordinary path", self.first, "--out", self.path("new"))
        self.assertEqual(self.created, [])


@unittest.skipIf(os.name == "nt", "needs Unix file rights")
class OtherPlatformTests(LabelCase):
    def test_linux_and_macos_do_not_use_the_windows_code(self):
        first = self.save("run", run())
        with mock.patch.object(win_private, "on_windows", return_value=False), \
                mock.patch.object(win_private, "create") as create, mock.patch.object(win_private, "problem") as problem, \
                mock.patch.object(win_private, "odd_path") as odd, mock.patch.object(sys, "version_info", (3, 8, 0)), \
                mock.patch.object(signal, "signal") as handler:
            code, out, err = self.call(first, "--out", self.path("new"))
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("Windows", out)
        for used in (create, problem, odd, handler):
            used.assert_not_called()


class PageTests(unittest.TestCase):
    def test_page_gives_the_command_and_its_limits(self):
        with open(os.path.join(os.path.dirname(HERE), "docs", "windows.md"), encoding="utf-8") as f:
            page = f.read()
        part = page.split("## Put labels on names")[1].split("\n## ")[0]
        flat = " ".join(part.split())
        self.assertIn("python -m sqlhc.label report-myserver --out ", part)
        self.assertIn("```powershell", part)
        for fact in ("was tested in one Windows setup only", "FAT32", "network", "icacls", "another drive", "copy",
                     "administrator", "OneDrive"):
            self.assertIn(fact, flat)
        self.assertIn("tested in one setup only", label.WINDOWS_NOTE)
        self.assertIn("The label tool", page.split("**Not covered:**")[1])
        self.assertNotIn("is not for Windows", page)


@unittest.skipUnless(os.name == "nt", "needs real Windows")
class RealWindowsTests(LabelCase):
    def test_the_list_has_only_the_three_wanted_entries(self):
        first = self.save("run", run())
        code, _, err = self.call(first, "--out", self.path("new"), "--all-databases")
        self.assertEqual(code, 0, err)
        shown = subprocess.run(["icacls", self.path(LIST)], capture_output=True, text=True, check=True).stdout
        entries = [line for line in shown.splitlines() if ":(" in line]
        self.assertEqual(len(entries), 3, shown)
        for line in entries:
            self.assertTrue(line.rstrip().endswith(":(F)"), shown)  # (I) would be a right of the folder

        # The same from .NET, with full SIDs, and the user from whoami: nothing here comes from win_private.
        script = ("$ErrorActionPreference = 'Stop'; $s = [System.Security.Principal.SecurityIdentifier]; "
                  "$a = [System.IO.File]::GetAccessControl($env:SQLHC_TEST_FILE); "
                  "$r = @($a.GetAccessRules($true, $true, $s) | ForEach-Object { "
                  "'{0} {1} {2} {3}' -f $_.IdentityReference.Value, $_.AccessControlType, $_.FileSystemRights, $_.IsInherited }); "
                  "ConvertTo-Json -Compress @{ owner = $a.GetOwner($s).Value; protected = $a.AreAccessRulesProtected; rules = $r }")
        who = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True).stdout
        user = who.strip().rsplit(",", 1)[1].strip('"')
        got = json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                                        check=True, env=dict(os.environ, SQLHC_TEST_FILE=self.path(LIST))).stdout)
        self.assertEqual((got["owner"], got["protected"]), (user, True))
        self.assertEqual(sorted(got["rules"]),
                         sorted(f"{sid} Allow FullControl False" for sid in ("S-1-5-18", "S-1-5-32-544", user)))

    def test_an_old_file_is_never_opened(self):
        with open(self.path("there.json"), "w", encoding="utf-8") as f:
            f.write("mine")
        with self.assertRaises(FileExistsError):
            win_private.create(self.path("there.json"))
        with open(self.path("there.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "mine")

    def test_nothing_is_left_after_ctrl_c(self):
        first = self.save("run", run())
        with mock.patch("sqlhc.label.os.fsync", side_effect=[None, None, KeyboardInterrupt]), \
                self.assertRaises(KeyboardInterrupt):
            self.call(first, "--out", self.path("new"))
        self.assertEqual(os.listdir(self.dir), ["run"])


if __name__ == "__main__":
    unittest.main()
