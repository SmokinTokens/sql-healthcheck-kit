"""Run the health check on Windows without WSL: python -m sqlhc.win_sqlcmd --server ...

TESTED IN TWO SETUPS ONLY, both on a local server and English Windows (Windows Server 2025):
on 30 December 2026 a SQL login, SQL Server 17.0 Express (LocalDB), ODBC SQLCMD.EXE
15.0.1300.359; on 31 December 2026 a Windows login without administrator rights, SQL Server
2022 Developer (16.0.1000.6) with SQL Server Agent, ODBC SQLCMD.EXE 16.0.1000.6.
Not covered: a domain login, a remote server, another Windows language, Windows PowerShell
5.1, Windows 10 or 11, any other SQL Server on Windows. The other tests run on Linux with a
fake sqlcmd. See docs/windows.md.

Windows has no /dev/stdin, so the SQL goes to sqlcmd in a short-lived file. That file
holds only the kit's own SQL: never a password and never server data.

This is a separate entry point with the same options as python3 -m sqlhc. runner.py does
not know it, so the Linux and macOS path cannot change.

The output code page of the console window is set to UTF-8 (65001) while the kit runs, and
the old one is put back after it. It belongs to the window, not to this program: see
utf8_console() and docs/windows.md.
"""
import contextlib
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile

from . import runner

SQL_FILE = "query.sql"
# From 3.13 on, os.mkdir(mode=0o700) limits a new folder to this user and administrators on
# Windows. Before that the mode is ignored, and another user could change the SQL file.
MIN_PYTHON = (3, 13)
NOTICE = ("note: Windows without WSL was tested in two setups only, both local, on English Windows (SQL login, "
          "SQL Server 17.0 Express, sqlcmd 15.0.1300.359; Windows login, SQL Server 2022 Developer, "
          "sqlcmd 16.0.1000.6); see docs/windows.md")
# Printable ASCII, tab and line feed: the same bytes in every Windows code page, so the
# code page that sqlcmd reads the file with cannot change the SQL.
_NOT_PLAIN = re.compile(r"[^\t\n\x20-\x7e]")
# Sent once, before the first query. sqlcmd puts a "?" for each character that its output
# code page does not have. That is valid UTF-8, so only a known text can show the loss.
ENCODING_SQL = "SELECT NCHAR(252) + NCHAR(1078) + NCHAR(24215)"
ENCODING_TEXT = "\u00fc\u0436\u5e97"
# rows_of() keeps these characters, but no real Windows run has shown what sqlcmd does with them
# there, so the output is refused. Tab, line feed and SEP stay allowed.
_ODD = re.compile(r"[\x00-\x08\x0b-\x1e\x7f-\x9f\u2028\u2029]")

# A line that sqlcmd itself would run: ":r file", "!! command" or ED (an editor). -X1 stops !! and ED only.
_COMMAND = re.compile(r"^[ \t]*(:|!!|ed[ \t]*$)", re.M | re.I)
_NO_VALUE = re.compile(r"^Sqlcmd: Error: '-' or '/' does not have an associated argument\.", re.M)


def on_windows():
    return os.name == "nt"


def _kernel32():
    """The two console calls of Windows, or None where there are none."""
    load = getattr(ctypes, "WinDLL", None)
    if load is None:
        return None
    k = load("kernel32", use_last_error=True)
    k.GetConsoleOutputCP.argtypes, k.GetConsoleOutputCP.restype = [], ctypes.c_uint
    k.SetConsoleOutputCP.argtypes, k.SetConsoleOutputCP.restype = [ctypes.c_uint], ctypes.c_int
    return k


@contextlib.contextmanager
def utf8_console():
    """Set the output code page of the console to UTF-8 for this block, then put the old one back.

    The first sqlcmd of a console answers in the code page that the console has at its start,
    although -f o:65001 is given. Seen on 31 December 2026 with SQLCMD.EXE 16.0.1000.6: start
    page 437 or 1252 gave a wrong first answer, start page 65001 a right one. Every check of
    the output stays. Without a console there is nothing to set, and there each answer was
    wrong, so the kit refuses it.

    Gives "utf-8", "none" without a console, or "refused" when Windows did not set the page.
    After "refused" no query may be sent: its answer could hold changed names.

    All programs in one window share the code page. While the block runs, they see UTF-8. A
    program that sets another page then can spoil the answer of a running query, also in a way
    that no check sees ("?" for a letter). Two runs that end in the wrong order can leave the
    window in UTF-8. A killed process puts nothing back.
    """
    k = _kernel32()
    old = k.GetConsoleOutputCP() if k else 0  # 0: no console
    state = "none"
    if old:
        state = "utf-8" if k.SetConsoleOutputCP(65001) and k.GetConsoleOutputCP() == 65001 else "refused"
    try:
        yield state
    finally:
        if old:
            k.SetConsoleOutputCP(old)
            if k.GetConsoleOutputCP() != old:
                # A closed error output must not hide the result or the first error.
                with contextlib.suppress(OSError, ValueError):
                    print(f"note: this window did not get its old code page back; to set it, type: chcp {old}", file=sys.stderr)


def find(sqlcmd):
    """Full path of the sqlcmd.exe to run, or SystemExit with the reason."""
    exe = shutil.which(sqlcmd)
    if not exe:
        raise SystemExit(f"{sqlcmd} not found (install the Microsoft Command Line Utilities for SQL Server "
                         "or pass --sqlcmd PATH)")
    exe = os.path.abspath(exe)
    if not exe.lower().endswith(".exe"):
        # Windows can start a .bat or .cmd in a shell, which reads the arguments by its own rules.
        raise SystemExit(f"{exe} is not an .exe file; pass the full path of sqlcmd.exe with --sqlcmd")
    here = os.path.normcase(os.path.abspath(os.getcwd()))
    if not os.path.dirname(sqlcmd) and os.path.normcase(os.path.dirname(exe)) == here:
        # Windows also looks in the current folder. That program would get the password.
        raise SystemExit(f"found {exe} in the current folder; if you trust it, pass its full path with --sqlcmd")
    return exe


def flavor(exe):
    """runner.sqlcmd_flavor(), which does not know the answer of SQLCMD.EXE 15 on Windows.

    15.0.1300.359 on Windows Server 2025 reads --version as an option without its value and exits 1.
    As in runner: only its own error text together with a failure is evidence.
    """
    kind = runner.sqlcmd_flavor(exe)
    if kind != "unknown":
        return kind
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unknown"
    said = (r.stdout + b"\n" + r.stderr).decode("utf-8", errors="replace")
    if r.returncode > 0 and "\ufffd" not in said and _NO_VALUE.search(said):
        return "odbc"
    return "unknown"


def output_options(kind):
    """Options that make this sqlcmd write UTF-8 to its standard output."""
    if kind == "odbc":
        # Default is the console code page, which loses characters that it does not have.
        return ["-f", "o:65001"]
    if kind == "go":
        return []  # has no -f option and writes UTF-8
    raise SystemExit("could not tell which sqlcmd this is ('--version' did not run, or its answer is not in "
                     "English). On Windows the kit needs an sqlcmd.exe that it knows, with English messages.")


def layout_error(out):
    """Why rows_of() cannot trust this output, or "" when it can.

    Expected: the rows, one empty line, then sqlcmd's English row count as last line. No line
    is left out here, so rows_of() sees a line break in a value as a wrong number of lines.
    """
    if out.startswith("\ufeff"):
        # The first bytes can be a mark that sqlcmd wrote or the start of the first name.
        return "sqlcmd output starts with U+FEFF: a byte order mark or a part of a name, so names cannot be trusted"
    out = out.replace("\r\n", "\n")
    if _ODD.search(out):
        return "sqlcmd output holds a control character or an unusual line separator, so names cannot be trusted"
    lines = out.rstrip("\n").split("\n")
    if any(ln.startswith("Warning: ") and runner.SEP not in ln for ln in lines):
        # Server messages go to stderr here (-r1), so this line can be a part of a name. It stays
        # refused until a real Windows run shows that.
        return "sqlcmd output holds a line that starts with 'Warning: ', which can be a part of a name"
    if not runner._ROWCOUNT.match(lines[-1]):
        return ("sqlcmd output does not end with '(N rows affected)': sqlcmd is not in English, "
                "or NOCOUNT is on for this login")
    if [i for i, ln in enumerate(lines) if not ln.strip()] != [len(lines) - 2]:
        # A name that ends with a line break adds an empty line.
        return "sqlcmd output does not have its one empty line before the row count (a line break in a name?)"
    if any(cell.strip() != cell.strip(" \t") for ln in lines for cell in ln.split(runner.SEP)):
        return "a value starts or ends with an unusual space character, so names cannot be trusted"
    return ""


def run(cmd, sql, timeout, env=None):
    """Run `sql` with `cmd`; return (exit code, output, error text) as Sqlcmd.query does.

    Exit code 0 is returned only when the output is valid UTF-8 and has the layout that
    rows_of() can read without changing a name or missing a forged row.
    """
    if _NOT_PLAIN.search(sql):
        return 1, "", "query refused: it holds a character that is not plain ASCII"
    if _COMMAND.search(sql):
        return 1, "", "query refused: it holds a line that sqlcmd would run as its own command"
    folder = tempfile.mkdtemp(prefix="sqlhc-")
    try:
        with open(os.path.join(folder, SQL_FILE), "x", encoding="ascii", newline="\r\n") as f:
            f.write(sql + "\nGO\n")
        # The bare file name with cwd: -i splits its value at a comma, and the path of the
        # temp folder can hold one. No standard input, so nothing can wait for it.
        r = subprocess.run(cmd + ["-i", SQL_FILE], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=timeout, cwd=folder, env=env)
    finally:
        # A virus scanner can hold the file for a moment. What stays behind is public SQL text.
        shutil.rmtree(folder, ignore_errors=True)
    err = r.stderr.decode("utf-8-sig", errors="replace")
    if r.returncode:
        return r.returncode, r.stdout.decode("utf-8-sig", errors="replace"), err
    try:
        # Bytes, decoded here: in text mode Python decodes in a helper thread on Windows,
        # and an error there does not reach the caller.
        # Not utf-8-sig: that drops a U+FEFF that starts the first name (see layout_error).
        out = r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return 1, "", "sqlcmd output is not valid UTF-8, so names in it cannot be trusted"
    problem = layout_error(out)
    return (1, "", problem) if problem else (0, out, err)


class WindowsSqlcmd(runner.Sqlcmd):
    """runner.Sqlcmd with the same checks; it feeds the SQL in a file and reads the output more strictly."""

    def __init__(self, server, user=None, windows_auth=False, trust_cert=False, docker=None,
                 sqlcmd="sqlcmd", timeout=120, docker_cmd="docker"):
        if docker:
            raise SystemExit("--docker is for the Linux lab only; use python3 -m sqlhc")
        exe = find(sqlcmd)
        # Not super().__init__(): it asks runner.sqlcmd_flavor(), which refuses SQLCMD.EXE 15. A change in
        # runner.py would make every lab proof stale, so the same checks are here.
        if not windows_auth and not user:
            raise SystemExit("give --user (password in SQLCMDPASSWORD) or --windows-auth")
        if not windows_auth and not os.environ.get("SQLCMDPASSWORD"):
            raise SystemExit("SQLCMDPASSWORD is not set; the password is never read from arguments")
        kind = flavor(exe)
        self.options = output_options(kind)
        if kind == "go" and not windows_auth:
            raise SystemExit("this is the Go sqlcmd: with -X1 it ignores SQLCMDPASSWORD, so a SQL login cannot "
                             "connect. Use the ODBC sqlcmd.exe (--sqlcmd PATH), or --windows-auth.")
        self.timeout = timeout
        self.base = [exe, "-S", server] + (["-E"] if windows_auth else ["-U", user]) + (["-C"] if trust_cert else [])
        # SQLCMD.EXE 15 on Windows ignores SQLCMDPASSWORD under -X1, so a SQL login goes without that option.
        # -X1 does three things: no start script (SQLCMDINI), no settings from the environment, no !! and ED.
        # Here the first two come from a cleaned environment, and run() refuses the last for every login.
        # The password is the only setting that sqlcmd gets, and a Windows login gets none.
        self.safe = ["-X1"] if windows_auth else []
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SQLCMD", "OSQL"))}
        if not windows_auth:
            self.env["SQLCMDPASSWORD"] = os.environ["SQLCMDPASSWORD"]
        self.encoding_ok, self.console = False, None

    def query(self, sql, db="master"):
        # Set again for each query: another program in the window can change it between two.
        with utf8_console() as state:
            if state == "refused":
                return 1, "", "Windows did not set this console window to UTF-8, so names cannot be trusted; no query sent"
            if state != self.console:  # the test text was right for another console only
                self.encoding_ok, self.console = False, state
            return self._query(sql, db)

    def _query(self, sql, db):
        runner.guard(sql)
        if not runner.DB_NAME_OK.match(db):
            return 1, "", f"database name refused: {db!r}"
        # -r1: server messages go to stderr, so standard output holds only rows and the count.
        cmd = self.base + ["-d", db, "-b", "-r1"] + self.safe + ["-x", "-W", "-h", "-1", "-s", runner.SEP] + self.options
        if not self.encoding_ok:
            runner.guard(ENCODING_SQL)
            rc, out, err = run(cmd, ENCODING_SQL, self.timeout, self.env)
            if rc:
                return rc, out, err
            if runner.rows_of(out, 1) != [[ENCODING_TEXT]]:
                return 1, "", "sqlcmd changed the characters of a test text, so names in its output cannot be trusted"
            self.encoding_ok = True
        return run(cmd, sql, self.timeout, self.env)


def main(argv=None):
    if not on_windows():
        raise SystemExit("this entry point is for Windows only; use python3 -m sqlhc")
    if sys.version_info < MIN_PYTHON:
        raise SystemExit("on Windows the kit needs Python %d.%d or newer" % MIN_PYTHON)
    print(NOTICE, file=sys.stderr)
    runner.Sqlcmd = WindowsSqlcmd
    with utf8_console():
        return runner.main(argv)


if __name__ == "__main__":
    sys.exit(main())
