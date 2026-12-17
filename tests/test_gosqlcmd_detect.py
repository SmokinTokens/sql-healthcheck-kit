"""Go sqlcmd detection.

go-sqlcmd v1.11.0 run with the runner's argv (-U ... -X1, SQLCMDPASSWORD in the
environment) printed "liner: function not supported in this terminal" and exited 1
without trying to connect, because -X1 makes it ignore SQLCMDPASSWORD. So the runner
refuses a Go sqlcmd for SQL-login mode up front, with a clear message.
"""
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlhc.runner import Sqlcmd, is_go_sqlcmd, sqlcmd_flavor  # noqa: E402

GO_VERSION = ("sqlcmd: Install/Create/Query SQL Server, Azure SQL, and Tools\n\n"
              "Version: v1.11.0\n\nLegal docs and information: aka.ms/SqlcmdLegal\n")
# The ODBC sqlcmd has no --version: it prints a usage hint and exits 1.
ODBC_VERSION = "Sqlcmd: Error: Syntax error at line 1 near command '-'.\n"


def fake_sqlcmd(dirpath, name, stdout, rc=0):
    path = os.path.join(dirpath, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\ncat <<'EOT'\n" + stdout + "EOT\nexit " + str(rc) + "\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


class GoDetectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"SQLCMDPASSWORD": "canary-pw-7731"})
        env.start()
        self.addCleanup(env.stop)

    def test_detects_go(self):
        self.assertTrue(is_go_sqlcmd(fake_sqlcmd(self.tmp.name, "go", GO_VERSION)))

    def test_odbc_is_not_go(self):
        self.assertFalse(is_go_sqlcmd(fake_sqlcmd(self.tmp.name, "odbc", ODBC_VERSION, rc=1)))

    def test_unrunnable_is_not_go(self):
        self.assertFalse(is_go_sqlcmd(os.path.join(self.tmp.name, "missing")))

    def test_flavors(self):
        self.assertEqual(sqlcmd_flavor(fake_sqlcmd(self.tmp.name, "go", GO_VERSION)), "go")
        self.assertEqual(sqlcmd_flavor(fake_sqlcmd(self.tmp.name, "odbc", ODBC_VERSION, rc=1)), "odbc")
        self.assertEqual(sqlcmd_flavor(os.path.join(self.tmp.name, "missing")), "unknown")
        self.assertEqual(sqlcmd_flavor(fake_sqlcmd(self.tmp.name, "empty", "")), "unknown")

    def test_odbc_unknown_option_text_is_odbc(self):
        text = "sqlcmd: '--version': Unknown Option. Enter '-?' for help.\n"
        self.assertEqual(sqlcmd_flavor(fake_sqlcmd(self.tmp.name, "odbc2", text, rc=1)), "odbc")

    def test_nonzero_without_odbc_text_is_unknown(self):
        for i, (text, rc) in enumerate([("", 1), ("configuration error\n", 1),
                                        ("Sqlcmd: Error: something else\n", 1),
                                        (ODBC_VERSION, 0)]):
            p = fake_sqlcmd(self.tmp.name, "other%d" % i, text, rc=rc)
            self.assertEqual(sqlcmd_flavor(p), "unknown", (text, rc))

    def test_signal_exit_is_unknown(self):
        done = subprocess.CompletedProcess(["sqlcmd"], -11, stdout=ODBC_VERSION, stderr="")
        with mock.patch("sqlhc.runner.subprocess.run", return_value=done):
            self.assertEqual(sqlcmd_flavor("sqlcmd"), "unknown")

    def test_timeout_is_unknown(self):
        with mock.patch("sqlhc.runner.subprocess.run",
                        side_effect=subprocess.TimeoutExpired("sqlcmd", 15)):
            self.assertEqual(sqlcmd_flavor("sqlcmd"), "unknown")

    def _raw_sqlcmd(self, name, rc=1):
        # Writes bytes that are not valid UTF-8 to both stdout and stderr.
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\nprintf '\\377\\376\\200 bad\\n'\nprintf '\\351\\377\\n' >&2\n"
                    "exit " + str(rc) + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def test_undecodable_output_is_unknown(self):
        for rc in (0, 1):
            self.assertEqual(sqlcmd_flavor(self._raw_sqlcmd("raw%d" % rc, rc=rc)), "unknown")

    def test_undecodable_bytes_from_run_are_unknown(self):
        done = subprocess.CompletedProcess(["sqlcmd"], 1, stdout=b"\xff\xfe\x80", stderr=b"\xe9\xff")
        with mock.patch("sqlhc.runner.subprocess.run", return_value=done):
            self.assertEqual(sqlcmd_flavor("sqlcmd"), "unknown")

    def test_decode_error_raised_by_run_is_unknown(self):
        boom = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        with mock.patch("sqlhc.runner.subprocess.run", side_effect=boom):
            self.assertEqual(sqlcmd_flavor("sqlcmd"), "unknown")

    def test_go_version_survives_bad_bytes_elsewhere(self):
        done = subprocess.CompletedProcess(["sqlcmd"], 0, stdout=b"\xff\nVersion: v1.11.0\n",
                                           stderr=b"\xe9")
        with mock.patch("sqlhc.runner.subprocess.run", return_value=done):
            self.assertEqual(sqlcmd_flavor("sqlcmd"), "go")

    def _mixed_sqlcmd(self, name, odbc_on, bad_on):
        # ODBC option-error text on one stream, bytes that are not valid UTF-8 on the other
        # (or the same) stream, exit 1.
        path = os.path.join(self.tmp.name, name)
        to = {"out": "", "err": " >&2"}
        with open(path, "w") as f:
            f.write("#!/bin/sh\nprintf '%s\\n' \"" + ODBC_VERSION.strip() + "\"" + to[odbc_on] + "\n"
                    "printf '\\351\\377\\n'" + to[bad_on] + "\nexit 1\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def test_odbc_text_with_lossy_bytes_is_unknown(self):
        for odbc_on in ("out", "err"):
            for bad_on in ("out", "err"):
                p = self._mixed_sqlcmd("mixed-%s-%s" % (odbc_on, bad_on), odbc_on, bad_on)
                self.assertEqual(sqlcmd_flavor(p), "unknown", (odbc_on, bad_on))

    def test_odbc_text_with_lossy_bytes_from_run_is_unknown(self):
        done = subprocess.CompletedProcess(["sqlcmd"], 1, stdout=ODBC_VERSION.encode(),
                                           stderr=b"\xe9\xff\n")
        with mock.patch("sqlhc.runner.subprocess.run", return_value=done):
            self.assertEqual(sqlcmd_flavor("sqlcmd"), "unknown")

    def test_sql_login_refused_for_odbc_text_with_lossy_bytes(self):
        p = self._mixed_sqlcmd("mixed", "out", "err")
        with self.assertRaises(SystemExit) as cm:
            Sqlcmd("srv", user="u", sqlcmd=p)
        self.assertIn("could not tell which sqlcmd", str(cm.exception))
        self.assertNotIn("canary-pw-7731", str(cm.exception))

    def test_sql_login_refused_for_undecodable_output(self):
        p = self._raw_sqlcmd("raw")
        with self.assertRaises(SystemExit) as cm:
            Sqlcmd("srv", user="u", sqlcmd=p)
        self.assertIn("could not tell which sqlcmd", str(cm.exception))
        self.assertNotIn("canary-pw-7731", str(cm.exception))

    def test_sql_login_refused_when_flavor_unknown(self):
        p = fake_sqlcmd(self.tmp.name, "empty", "")
        with self.assertRaises(SystemExit) as cm:
            Sqlcmd("srv", user="u", sqlcmd=p)
        self.assertIn("could not tell which sqlcmd", str(cm.exception))
        self.assertNotIn("canary-pw-7731", str(cm.exception))

    def test_unknown_flavor_allowed_for_windows_auth(self):
        p = fake_sqlcmd(self.tmp.name, "empty", "")
        self.assertIn("-E", Sqlcmd("srv", windows_auth=True, sqlcmd=p).base)

    def test_sql_login_refused_for_go(self):
        p = fake_sqlcmd(self.tmp.name, "go", GO_VERSION)
        with self.assertRaises(SystemExit) as cm:
            Sqlcmd("srv", user="u", sqlcmd=p)
        self.assertIn("Go sqlcmd", str(cm.exception))
        self.assertIn("mssql-tools18", str(cm.exception))

    def test_sql_login_ok_for_odbc(self):
        p = fake_sqlcmd(self.tmp.name, "odbc", ODBC_VERSION, rc=1)
        self.assertEqual(Sqlcmd("srv", user="u", sqlcmd=p).base[:2], [p, "-S"])

    def test_windows_auth_not_refused_for_go(self):
        p = fake_sqlcmd(self.tmp.name, "go", GO_VERSION)
        self.assertIn("-E", Sqlcmd("srv", windows_auth=True, sqlcmd=p).base)

    def test_docker_mode_not_probed(self):
        # Inside a container the host has no sqlcmd to probe; lab image ships ODBC sqlcmd.
        with mock.patch("sqlhc.runner.sqlcmd_flavor") as m:
            Sqlcmd("srv", user="u", docker="c")
        m.assert_not_called()


REAL = os.environ.get("GO_SQLCMD_BIN")


@unittest.skipUnless(REAL and os.path.isfile(REAL), "set GO_SQLCMD_BIN to a real go-sqlcmd binary")
class RealGoBinaryTests(unittest.TestCase):
    def test_real_binary_detected(self):
        self.assertTrue(is_go_sqlcmd(REAL))


if __name__ == "__main__":
    unittest.main()
