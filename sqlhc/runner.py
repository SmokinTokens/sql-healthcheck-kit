"""Run the read-only checks with sqlcmd and write a Markdown report, an HTML report and JSON.

The password is never taken on the command line. For SQL logins, set it in the
environment variable SQLCMDPASSWORD (sqlcmd reads it there). For Windows
authentication use --windows-auth.
"""
import argparse
import datetime
import hashlib
import json
import locale
import os
import re
import shutil
import subprocess
import sys

from . import __version__
from .checks import DB_CHECKS, DB_PRIV_PROBE, PRIV_PROBE, PROBE_SYSTEM_DBS, SERVER_CHECKS, TOO_POWERFUL
from .redact import redact
from .summary import IMPACT, top_findings

SEP = "\x1f"
SEV_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}
# A keyword starts where no letter, '_', '@', '#' or '$' comes before it. A digit
# may come before it: T-SQL reads 'SELECT 1DROP TABLE t' as '1' then 'DROP'.
_KW_START = r"(?<![A-Za-z_@#$])"
FORBIDDEN = re.compile(
    _KW_START +
    r"(INSERT|UPDATE|DELETE|MERGE|ALTER|DROP|CREATE|TRUNCATE|EXEC|EXECUTE|DBCC|GRANT|REVOKE|DENY|"
    r"BACKUP|RESTORE|SHUTDOWN|KILL|RECONFIGURE|OPENROWSET|OPENQUERY|OPENDATASOURCE|OPENXML|BULK|INTO|"
    r"WAITFOR|USE|GO|CHECKPOINT|WRITETEXT|UPDATETEXT|READTEXT|RECEIVE|SEND|ENABLE|DISABLE|RAISERROR|THROW|"
    r"PRINT|BEGIN|COMMIT|ROLLBACK|SAVE|TRAN|TRANSACTION|DECLARE|SET|IF|WHILE|GOTO|RETURN|OPEN|FETCH|CLOSE|"
    r"DEALLOCATE|NEXT|SETUSER|REVERT|TABLOCKX|XLOCK|UPDLOCK|HOLDLOCK)\b"
    r"|" + _KW_START + r"(xp_|sp_)|;|--|/\*|\*/|\$\(|^\s*[:!]", re.I | re.M)
# Quoted runs, blanked before the deny-list: 'string' / N'string', [bracketed name], "quoted name".
# One left-to-right pass, so a quote inside [..] or ".." cannot start a fake string literal.
_QUOTED = re.compile(r"N?'(?:[^'\n]|'')*'|\[(?:[^\]\n]|\]\])*\]|\"(?:[^\"\n]|\"\")*\"")
# No space at either end: a driver can drop it and open another database.
DB_NAME_OK = re.compile(r"^(?! )[A-Za-z0-9_\-. $]{1,128}(?<! )$")
# Columns with text that the check itself builds (a list with "; " after each item) or cuts
# (query text). Outer spaces there are not part of a name and are left out of the report.
KIT_TEXT = {"S04": "options", "S14": "statement_110ch", "S26": "issues", "S29": "issues", "S38": "issues",
            "D11": "readonly_detail"}


class GuardError(Exception):
    pass


def guard(sql):
    """Refuse anything that is not one plain SELECT (or ;WITH ... SELECT).

    Defence in depth only: every shipped query is hard-coded, and the server-side
    least-privilege login is the real boundary. The guard is an allow-list shape
    check plus a deny-list: no comments, no ';' after the start, no sqlcmd
    commands (':' or '!' at a line start, $(var)), no GO, and no write, exec,
    transaction, lock or control-flow keyword anywhere outside string literals.
    """
    body = sql.lstrip()
    if body.startswith(";"):
        body = body[1:].lstrip()
    if not re.match(r"(SELECT|WITH)\b", body, re.I):
        raise GuardError(f"not a SELECT: {body[:40]!r}")
    blanked = _QUOTED.sub("''", body)
    if re.search(r"['\"\[\]]", blanked.replace("''", "")):
        raise GuardError("unbalanced or multi-line quote, bracket or string literal")
    # Literals (wait-type names etc.) and quoted names are blanked, then nothing forbidden
    # may remain. Comment markers are forbidden outright, so a comment cannot desync this.
    m = FORBIDDEN.search(blanked)
    if m:
        raise GuardError(f"forbidden token {m.group(0)!r}")


def _probe_text(data):
    """Probe output as text; undecodable bytes become U+FFFD instead of raising."""
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def sqlcmd_flavor(path):
    """Return "go", "odbc" or "unknown" for the sqlcmd at `path`.

    go-sqlcmd prints "Version: v1.x" for --version. The ODBC sqlcmd from mssql-tools18
    has no --version flag: it prints its own option error and exits non-zero. "unknown"
    means the probe could not tell (it would not run, timed out, exited 0 without a
    version, or gave an answer that is neither of the two).
    """
    try:
        # Bytes, decoded here with errors="replace": output in an unexpected encoding must
        # not raise past this function (it would skip the fail-closed refusal).
        r = subprocess.run([path, "--version"], capture_output=True, timeout=15)
        out, err = _probe_text(r.stdout), _probe_text(r.stderr)
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        return "unknown"
    if re.search(r"^Version:\s*v?\d", out, re.M):
        return "go"
    # Positive evidence for ODBC: a non-zero exit AND its own option-error text. Any other
    # answer (empty output, a different error, a signal, exit 0) stays "unknown".
    said = out + "\n" + err
    # Lossy output (any byte that was not valid UTF-8) is never evidence for ODBC: the
    # rest of the answer cannot be trusted, so it stays "unknown" and is refused.
    if "\ufffd" in said:
        return "unknown"
    if r.returncode > 0 and re.search(r"^Sqlcmd:.*(Unknown Option|Syntax error)", said, re.M | re.I):
        return "odbc"
    return "unknown"


def is_go_sqlcmd(path):
    """True if `path` is the Go sqlcmd (go-sqlcmd), not the ODBC one from mssql-tools18."""
    return sqlcmd_flavor(path) == "go"


class Sqlcmd:
    encoding = None  # None: sqlcmd runs here and inherits our locale, so both use its encoding

    def __init__(self, server, user=None, windows_auth=False, trust_cert=False, docker=None,
                 sqlcmd="sqlcmd", timeout=120, docker_cmd="docker"):
        if not windows_auth and not user:
            raise SystemExit("give --user (password in SQLCMDPASSWORD) or --windows-auth")
        if not windows_auth and not os.environ.get("SQLCMDPASSWORD"):
            raise SystemExit("SQLCMDPASSWORD is not set; the password is never read from arguments")
        self.timeout = timeout
        base = [sqlcmd, "-S", server]
        base += ["-E"] if windows_auth else ["-U", user]
        if trust_cert:
            base.append("-C")
        if docker:
            # 'docker exec -e NAME' copies the value from this process's environment: no value on argv.
            # A container has its own locale, so set one and read its output with that encoding.
            self.encoding = "utf-8"
            base = docker_cmd.split() + ["exec", "-i", "-e", "SQLCMDPASSWORD", "-e", "LC_ALL=C.UTF-8", docker] + base
        elif not shutil.which(sqlcmd):
            raise SystemExit(f"{sqlcmd} not found (install mssql-tools18 or pass --sqlcmd PATH)")
        elif not windows_auth:
            # go-sqlcmd ignores SQLCMDPASSWORD under -X1 and then tries a console prompt,
            # which fails with our redirected stdin/stdout. Fail now with a clear reason.
            # An unidentified sqlcmd is refused too (fail closed).
            flavor = sqlcmd_flavor(shutil.which(sqlcmd))
            if flavor == "go":
                raise SystemExit("this is the Go sqlcmd: with -X1 it ignores SQLCMDPASSWORD, so a SQL login "
                                 "cannot connect. Use the ODBC sqlcmd from mssql-tools18 (--sqlcmd PATH), "
                                 "or --windows-auth.")
            if flavor == "unknown":
                raise SystemExit("could not tell which sqlcmd this is ('--version' did not run or gave no "
                                 "answer), so a SQL login is not started. Use the ODBC sqlcmd from "
                                 "mssql-tools18 (--sqlcmd PATH), or --windows-auth.")
        self.base = base

    def query(self, sql, db="master"):
        guard(sql)
        if not DB_NAME_OK.match(db):
            return 1, "", f"database name refused: {db!r}"
        cmd = self.base + ["-d", db, "-b", "-r1", "-X1", "-x", "-W", "-h", "-1", "-s", SEP, "-i", "/dev/stdin"]
        # NOCOUNT stays OFF: sqlcmd's own "(N rows affected)" line lets rows_of() spot
        # a name with a line break that tries to fake an extra row. -r1 sends server messages
        # to stderr, so a "Warning: ..." line on stdout is data, not a message.
        # Bytes, decoded here: text mode would turn a carriage return in a name into a line feed.
        enc = self.encoding or locale.getpreferredencoding(False)
        r = subprocess.run(cmd, input=(sql + "\nGO\n").encode(enc), capture_output=True, timeout=self.timeout)
        err = r.stderr.decode(enc, errors="replace")
        if r.returncode:
            return r.returncode, r.stdout.decode(enc, errors="replace"), err
        try:
            return 0, r.stdout.decode(enc), err
        except UnicodeDecodeError:
            return 1, "", f"sqlcmd output is not valid {enc} text, so names in it cannot be trusted"


MAX_HANGS = 2


class HangLimit:
    """A connection on which a query without an answer is an error, not the end of the run.

    Each such query costs the whole time limit of Sqlcmd. After MAX_HANGS of them with no good
    answer in between, no more queries are sent, so a dead server does not cost that time for
    each check that is left. An error does not start the count again: a lost connection gives
    errors too."""

    def __init__(self, conn):
        self.conn, self.hangs = conn, 0

    def query(self, sql, db="master"):
        if self.hangs >= MAX_HANGS:
            return 1, "", "not run: earlier queries got no answer, so no more were sent"
        try:
            rc, out, err = self.conn.query(sql, db)
        except subprocess.TimeoutExpired as e:
            self.hangs += 1
            return 1, "", f"no answer in {e.timeout:g} s, so sqlcmd was stopped"
        if not rc:
            self.hangs = 0
        return rc, out, err


def first_line(out, err):
    """First line of a failed query's text, capped: the whole text can echo server details."""
    return ((err or out).strip().splitlines() or ["error"])[0][:200]


_ROWCOUNT = re.compile(r"^\((\d+) rows? affected\)$")


def rows_of(out, ncols, dropped=None):
    """Split sqlcmd output into rows; every value is kept exactly as sqlcmd printed it.

    A name can hold almost any character, so only sqlcmd's own line end splits lines (not
    str.splitlines(), which also splits at U+2028, U+0085 and others) and nothing is trimmed.
    sqlcmd prints the rows, one empty line, then "(N rows affected)" as its LAST line, so a
    name cannot fake that line. If the number of lines differs from N, a value held a line
    break: then no row is trusted and every line counts in dropped[0]. A row with the wrong
    number of columns is left out and counted too.

    Without the count line (NOCOUNT is on for the login) one line that does not fit refuses
    all rows, because its neighbours can be parts of the same name. Some line feeds cannot be
    seen then: in a one-column result, at the very end of the rows, in a name that also holds
    SEP and so forms complete rows, and in a last name that ends with a line like the count
    line when sqlcmd prints no empty line after the rows."""
    # Windows line ends count only behind the count line: elsewhere the "\r" can end a name.
    eol = "\r\n" if out.endswith(" affected)\r\n") else "\n"
    lines = out.split(eol)
    if not lines[-1]:
        lines.pop()
    last = _ROWCOUNT.match(lines[-1]) if lines else None
    if last:
        lines.pop()
    if lines and not lines[-1]:
        lines.pop()  # the empty line that ends the rows; any other one is part of a value
    parts = [ln.split(SEP) for ln in lines]
    if last:
        certain = len(lines) == int(last.group(1))
    else:
        certain = all(ln and len(p) == ncols for ln, p in zip(lines, parts))
    if not certain or any("\r" in ln or "\n" in ln for ln in lines):
        if dropped is not None:
            dropped[0] += max(len(lines), 1)
        return []
    rows = [p for p in parts if len(p) == ncols]
    if dropped is not None:
        dropped[0] += len(parts) - len(rows)
    return rows


def major_of(s01):
    """Major version from the S01 (inventory) result, or None when it cannot be read."""
    rows = (s01 or {}).get("rows")
    m = re.fullmatch(r"([0-9]{1,3})(?:\.[0-9]+){1,3}", rows[0][0]) if rows else None
    return int(m.group(1)) if m else None


def run_check(conn, chk, db, full_text=False, major=None):
    absent = chk.get("absent_on")
    if absent is not None and major in absent["majors"]:
        # The settings do not exist there, and the SQL may not even compile. Still a check
        # error, so the report is never clean. An unknown version sends the SQL as always.
        return {"error": absent["error"]}
    rc, out, err = conn.query(chk["sql"], db)
    if rc:
        return {"error": first_line(out, err)}
    dropped = [0]
    rows = rows_of(out, len(chk["cols"]), dropped)
    if chk.get("id") in KIT_TEXT:
        i = chk["cols"].index(KIT_TEXT[chk["id"]])
        for r in rows:
            r[i] = r[i].strip()
    col = chk.get("redact_col")
    if col is not None and not full_text:
        for r in rows:
            r[col] = redact(r[col])
    part, skipped = chk.get("part"), None
    if part is not None:
        # A marker row says one setting is not on this version: the other rows are real
        # results, and the gap is kept as a check error next to them.
        i = chk["cols"].index(part["col"])
        if any(r[i] == part["value"] for r in rows):
            skipped = part["error"]
            rows = [r for r in rows if r[i] != part["value"]]
    # Rows were seen but could not be parsed: report it, never hide it. Opt-in
    # detailed gaps are filtered first so a marker cannot become a real finding.
    bad = (f"{dropped[0]} output line(s) could not be parsed (odd characters in a name?)"
           if dropped[0] else None)
    unj = chk.get("unjudged")
    if bad and not (unj and unj.get("details")):
        return {"rows": rows, "error": bad + "; " + skipped if skipped else bad}
    if unj is not None:
        i = chk["cols"].index(unj["col"])
        if any(r[i] == unj["value"] for r in rows):
            # The check could not assess this server (S35: release not in the date table).
            # That is a coverage gap, not a finding: store it as a check error, so the report
            # is never clean, no impact line asserts a problem, and compare reads it as unknown.
            if unj.get("details"):
                # Keep measured rows beside an explicit gap. The SQL supplies the affected
                # object and cause; missing metadata alone never proves a rights failure.
                gaps = [r for r in rows if r[i] == unj["value"]]
                measured = [r for r in rows if r[i] != unj["value"]]
                detail = "; ".join(r[0] + ": " + r[-1] for r in gaps)
                error = unj["error"] + "; " + detail
                if skipped:
                    error += "; " + skipped
                if bad:
                    error += "; " + bad
                return {"rows": measured, "error": error}
            return {"error": unj["error"]}
    if bad:
        return {"rows": rows, "error": bad + "; " + skipped if skipped else bad}
    return {"rows": rows, "error": skipped} if skipped else {"rows": rows}


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+!|~>-])")
# Bidi controls can make a name read differently from its real bytes ("Trojan Source").
_BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_WORD_JOINER = "\u2060"


def esc(v):
    """Make server-supplied text inert in Markdown and in HTML renderers.

    Names (databases, logins, indexes) and query text come from the target server,
    and anyone who can name an object controls them. Flatten control characters,
    show bidi controls as U+FFFD, HTML-escape &, <, >, backslash-escape Markdown
    punctuation, and break GitHub autolinks: the ':' of '://' and the dot of 'www.'
    become character references, and an invisible word joiner follows each e-mail
    style '@' (which also stops mailto: and xmpp: links). Times like 10:00 and SQL
    variables like @x stay as they are.
    """
    v = str(v)
    v = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", v)
    v = _BIDI.sub("\ufffd", v)
    v = v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    v = _MD_SPECIAL.sub(r"\\\1", v)
    # After the Markdown pass, so the '#' of these references is not backslash-escaped.
    v = re.sub(r":(?=//)", "&#58;", v)
    # Only an '@' right after an e-mail local-part character: '@var' in query text stays clean.
    v = re.sub(r"(?<=[A-Za-z0-9._%+\-])@", "@" + _WORD_JOINER, v)
    return re.sub(r"(?i)(www)\.", r"\1&#46;", v)


def md_table(cols, rows, limit=15):
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows[:limit]:
        lines.append("| " + " | ".join(esc(v) for v in r) + " |")
    if len(rows) > limit:
        lines.append(f"| ... {len(rows) - limit} more |" + " |" * (len(cols) - 1))
    return "\n".join(lines)


# Read from master after a failed per-database probe: which user databases are ONLINE and
# RESTRICTED_USER right now (see collect).
RESTRICTED_SQL = "SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 AND user_access = 2"


def _open_refused(out, err, db):
    """True only when sqlcmd reports that the server refused to open this database at connect
    time (error 4060: 'Cannot open database "<db>" requested by the login'). No SQL ran then."""
    pat = re.compile(r'Cannot open database "' + re.escape(db) + r'" requested by the login')
    return bool(pat.search(err or "") or pat.search(out or ""))


def db_probe(conn, db):
    """Return (rights, problem, refused) for one database.

    rights: the write-capable roles/permissions the login has there ([] = none seen).
    problem: why the rights could not be read, or None. collect() must refuse then.
    refused: the server did not open the database at connect time; collect() can excuse that."""
    rc, out, err = conn.query(DB_PRIV_PROBE["sql"], db)
    if rc:
        return [], first_line(out, err), _open_refused(out, err, db)
    rows = rows_of(out, len(DB_PRIV_PROBE["cols"]))
    if not rows or any(v not in ("0", "1") for v in rows[0]):
        return [], "the answer could not be read", False
    return [k for k, v in zip(DB_PRIV_PROBE["cols"], rows[0]) if v == "1"], None, False


def kit_stamp():
    """Which kit made a result: its version and a hash of what each check reads.

    The hash covers the id, the SQL, the columns, the 'not judged' rule and any version rule
    of every check. Titles, severities and fix texts are left out: they cannot make a row
    appear or vanish.
    """
    what = sorted([scope, c["id"], c["sql"], c["cols"], c.get("unjudged")]
                  + [{k: c[k] for k in ("part", "absent_on") if k in c}]
                  for scope, checks in (("server", SERVER_CHECKS), ("db", DB_CHECKS)) for c in checks)
    text = json.dumps(what, sort_keys=True, separators=(",", ":"))
    return {"version": __version__, "checks_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def collect(conn, full_text=False, allow_powerful=False):
    rc, out, err = conn.query(PRIV_PROBE["sql"])
    if rc:
        raise SystemExit("could not connect or run the privilege probe: " + first_line(out, err))
    probe_rows = rows_of(out, len(PRIV_PROBE["cols"]))
    if not probe_rows or any(v not in ("0", "1") for v in probe_rows[0]):
        # Fail closed: an unreadable probe must never count as "not powerful".
        raise SystemExit("privilege probe returned no usable row; refusing to run")
    probe = dict(zip(PRIV_PROBE["cols"], probe_rows[0]))
    powerful = [k for k in TOO_POWERFUL if probe.get(k) == "1"]
    if powerful and not allow_powerful:
        raise SystemExit("refusing to run: login holds " + ", ".join(powerful) +
                         ". Use a least-privilege login (sql/grant-reader.sql) or pass --allow-powerful-login.")

    started, started_utc = datetime.datetime.now(), datetime.datetime.now(datetime.timezone.utc)
    results = {"server": {}, "db": {}}
    for chk in SERVER_CHECKS:
        # S01 runs first, so its version is there for the checks that need it.
        major = major_of(results["server"].get("S01"))
        results["server"][chk["id"]] = run_check(conn, chk, "master", full_text, major)
    rc, out, err = conn.query(
        "SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 AND HAS_DBACCESS(name) = 1")
    if rc:
        results["server"]["DBLIST"] = {"error": first_line(out, err)}
    dropped = [0]
    dbs = [r[0] for r in rows_of(out, 1, dropped)] if not rc else []
    skipped = [d for d in dbs if not DB_NAME_OK.match(d)]
    skipped += ["(unparsable name)"] * dropped[0]
    dbs = [d for d in dbs if DB_NAME_OK.match(d)]
    db_powerful, unread, failed = {}, {}, []
    for db in list(PROBE_SYSTEM_DBS) + dbs:
        rights, problem, refused = db_probe(conn, db)
        if rights:
            db_powerful[db] = rights
        if problem is not None:
            unread[db] = problem
        if refused and db in dbs:
            failed.append(db)
    # A RESTRICTED_USER database admits only db_owner, dbcreator and sysadmin, so the server
    # refuses to open it for a least-privilege reader (error 4060) and no probe SQL runs. That
    # refusal is not a sign of power: a reader that IS db_owner there can connect, so its probe
    # answers and is judged as usual, and dbcreator/sysadmin are refused by the server probe
    # above. So only a connect-time refusal (`refused`) is excused, and only for a user
    # database that a read from master, made AFTER the refusal, still shows as ONLINE and
    # RESTRICTED_USER. It is skipped by D01-D12 (listed in restricted_dbs) and S41 lists it.
    # Every other failure (SQL errors, deadlocks, unusable output, system databases) still refuses.
    restricted = []
    if failed:
        rc, out, err = conn.query(RESTRICTED_SQL)
        still = {r[0] for r in rows_of(out, 1)} if not rc else set()
        restricted = [d for d in failed if d in still]
        for d in restricted:
            del unread[d]
        dbs = [d for d in dbs if d not in restricted]
    if (db_powerful or unread) and not allow_powerful:
        why, advice = [], []
        if db_powerful:
            why.append("login can change " + "; ".join(f"{d} ({', '.join(p)})" for d, p in db_powerful.items()))
            advice.append("Use a least-privilege login (sql/grant-reader.sql) or pass --allow-powerful-login.")
        if unread:
            # Not a sign of too many rights: a lost connection ends here too.
            same = {}
            for d, p in unread.items():
                same.setdefault(p, []).append(d)
            why.append("could not read the rights of the login in " +
                       "; ".join(f"{', '.join(ds)} ({p})" for p, ds in same.items()))
            advice.append("Test the connection first, then check that sql/grant-reader.sql ran without errors.")
        raise SystemExit("refusing to run: " + "; ".join(why) + ". " + " ".join(advice))
    for db in dbs:
        results["db"][db] = {chk["id"]: run_check(conn, chk, db, full_text) for chk in DB_CHECKS}
    secs = (datetime.datetime.now() - started).total_seconds()
    return {"kit": kit_stamp(), "started_utc": started_utc.isoformat(timespec="seconds"),
            "started": started.isoformat(timespec="seconds"), "secs": round(secs, 1), "probe": probe,
            "powerful": powerful, "dbs": dbs, "skipped_dbs": skipped, "restricted_dbs": restricted,
            "results": results,
            "full_query_text": full_text}


def row_severity(chk, row):
    """S76 rates Common Criteria low by exact option identity, not concern text.

    Other options/checks and check-level gaps retain the catalog severity.
    """
    if chk['id'] == 'S76' and row and row[0] == 'common criteria compliance enabled':
        return 'low'
    return chk.get('severity', 'info')


def findings_of(data):
    res, out = data["results"], []
    for chk in SERVER_CHECKS:
        # Older results may predate a new check; errors_of reports that coverage gap.
        r = res["server"].get(chk["id"], {})
        if chk.get("severity", "info") != "info" and r.get("rows"):
            groups = {}
            for row in r['rows']:
                groups.setdefault(row_severity(chk, row), []).append(row)
            for severity, rows in groups.items():
                out.append((dict(chk, severity=severity), "(instance)", rows))
    for db in data["dbs"]:
        for chk in DB_CHECKS:
            r = res["db"][db].get(chk["id"], {})
            if chk.get("severity", "info") != "info" and r.get("rows"):
                out.append((chk, db, r["rows"]))
    out.sort(key=lambda f: (SEV_ORDER[f[0]["severity"]], f[0]["id"]))
    return out


def partial_reads(data):
    """(check id, database, skipped count) for each per-database check whose run could see
    only part of the items, marked by the check's 'partial_marker' row (D12: statistics
    this login may not view). The count sits in column 'partial_count_col'; a missing or
    non-digit value is kept as '?' so the gap is still reported, never dropped."""
    out = []
    for db in data["dbs"]:
        for chk in DB_CHECKS:
            marker = chk.get("partial_marker")
            if not marker:
                continue
            for r in data["results"]["db"][db].get(chk["id"], NOT_PRESENT).get("rows", []):
                if r and r[0] == marker:
                    i = chk["partial_count_col"]
                    n = r[i] if len(r) > i and re.fullmatch(r"[0-9]{1,9}", str(r[i])) else "?"
                    out.append((chk["id"], db, n))
    return out


def errors_of(data):
    res = data["results"]
    errs = [(cid, r["error"]) for cid, r in res["server"].items() if "error" in r]
    errs += [(chk["id"], "not run: check not present in this result")
             for chk in SERVER_CHECKS if chk["id"] not in res["server"]]
    errs += [(f"{db}/{cid}", r["error"]) for db in data["dbs"] for cid, r in res["db"][db].items() if "error" in r]
    errs += [(f"{db}/{chk['id']}", "not run: check not present in this result")
             for db in data["dbs"] for chk in DB_CHECKS if chk["id"] not in res["db"][db]]
    return errs


# Context checks shown in both reports, in this order; DB_CONTEXT follows the file sizes.
SERVER_CONTEXT = ("S12", "S14", "S45", "S77", "S78", "S79")
DB_CONTEXT = "D13"
NOT_PRESENT = {"error": "not run: check not present in this result"}


def render_markdown(data, title="SQL Server Health Check"):
    res = data["results"]
    findings = findings_of(data)
    errors = errors_of(data)
    inv = (res["server"]["S01"].get("rows") or [["?"] * 6])[0]
    counts = {s: sum(1 for f in findings if f[0]["severity"] == s) for s in ("high", "medium", "low")}
    autoclose = [r[0] for r in res["server"]["S04"].get("rows", []) if "AUTO_CLOSE ON" in r[1]]
    L = [f"# {title}", ""]
    L.append(f"- Run: {data['started']}, {data['secs']} s, {len(SERVER_CHECKS)} instance checks + "
             f"{len(DB_CHECKS)} per-database checks over {len(data['dbs'])} user database(s).")
    L.append("- Server: SQL Server " + esc(f"{inv[0]} {inv[1]}, {inv[2]}, {inv[3]} CPUs, {inv[4]} MB RAM, up {inv[5]} h."))
    L.append("- Access: catalog views and DMVs only, sent as SELECT statements. No user table rows read; "
             "no data or settings changed.")
    L.append("- Query text: " + ("FULL (opt-in)." if data["full_query_text"] else
                                 "literals redacted (strings, numbers, hex replaced with ?)."))
    if data["powerful"]:
        L.append(f"- WARNING: login holds {', '.join(data['powerful'])}. Read-only is enforced by this tool only.")
    try:
        if int(inv[5]) < 168:
            L.append(f"- NOTE: uptime is {esc(inv[5])} h (< 7 days). Wait, index-usage and query stats reset at "
                     "restart, so performance sections may be incomplete.")
    except ValueError:
        pass
    if autoclose:
        L.append(f"- NOTE: AUTO_CLOSE is ON for {', '.join(esc(a) for a in autoclose)}. DMV stats for those databases are "
                 "emptied each time they close, so performance sections are blind for them.")
    if data["skipped_dbs"]:
        L.append(f"- Skipped {len(data['skipped_dbs'])} database(s) with unusual names.")
    restricted = data.get("restricted_dbs", [])
    if restricted:
        L.append(f"- Not opened: {', '.join(esc(d) for d in restricted)} (RESTRICTED_USER; this login cannot "
                 "connect, so per-database checks and its rights there were not checked; S41 lists them).")
    L += ["", "## Executive summary", ""]
    if errors:
        L += [f"**The assessment is INCOMPLETE: {len(errors)} check(s) could not run, so this summary may miss "
              "risks.** See Check errors at the end.", ""]
    top = top_findings(findings)
    partial = partial_reads(data)
    incomplete = bool(errors or data["skipped_dbs"] or partial or restricted)
    if not top and incomplete:
        L.append("No findings from the checks that completed, but the assessment is INCOMPLETE: "
                 "do not treat this as a clean result.")
    elif not top:
        L.append("No findings. Nothing in this run needs action; see the context sections below.")
    else:
        L.append(f"Top {len(top)} category-prioritized findings (data loss before security, "
                 "then configuration, then speed):")
        L.append("")
        for i, (chk, where, rows) in enumerate(top, 1):
            places = len({f[1] for f in findings if f[0]["id"] == chk["id"]})
            scope = esc(where) if places == 1 else f"{places} places"
            L.append(f"{i}. **{chk['title']}** ({chk['area']}, {chk['severity']}, {scope}): {IMPACT[chk['id']]}")
    if data["skipped_dbs"]:
        L += ["", f"Note: {len(data['skipped_dbs'])} database(s) were skipped and not checked, "
                  "so this summary may miss risks in them."]
    if restricted:
        L += ["", f"Note: the assessment is INCOMPLETE: {len(restricted)} RESTRICTED_USER database(s) could "
                  "not be opened and were not checked, so this summary may miss risks in them."]
    if partial:
        where = "; ".join(f"{cid} {esc(db)}: {n} skipped" for cid, db, n in partial)
        L += ["", f"Note: this login could not read some statistics, so those were skipped, not "
                  f"checked, and may be stale ({where}). Coverage of those checks is partial."]
    L += ["", "## Summary", "", f"**{counts['high']} high, {counts['medium']} medium, {counts['low']} low** findings.", ""]
    for chk, where, rows in findings:
        L.append(f"- **{chk['severity'].upper()}** {chk['id']} {chk['title']} - {esc(where)}: {len(rows)} item(s)")
    L += ["", "## Findings"]
    for chk, where, rows in findings:
        L += ["", f"### {chk['id']} [{chk['severity'].upper()}] {chk['title']} ({chk['area']}, {esc(where)})", "",
              md_table(chk["cols"], rows), "", f"**Fix:** {chk.get('fix', '')}"]
    L += ["", "## Context (no action implied)"]
    for cid in SERVER_CONTEXT:
        chk = next(c for c in SERVER_CHECKS if c["id"] == cid)
        r = res["server"].get(cid, NOT_PRESENT)
        # An errored context check is not an empty list: say so instead of an empty table.
        body = (f"Not available: {esc(r['error'])} (see Check errors)." if "error" in r
                else md_table(chk["cols"], r.get("rows", [])))
        L += ["", f"### {cid} {chk['title']}", "", body]
        if "note" in chk:
            L += ["", chk["note"]]
    d06 = next(c for c in DB_CHECKS if c["id"] == "D06")
    for db in data["dbs"]:
        r = res["db"][db].get("D06", NOT_PRESENT)
        body = (f"Not available: {esc(r['error'])} (see Check errors)." if "error" in r
                else md_table(d06["cols"], r.get("rows", [])))
        L += ["", f"### D06 File sizes - {esc(db)}", "", body]
    d13 = next(c for c in DB_CHECKS if c["id"] == DB_CONTEXT)
    for db in data["dbs"]:
        r = res["db"][db].get(DB_CONTEXT, NOT_PRESENT)
        if "error" in r or r.get("rows"):
            body = (f"Not available: {esc(r['error'])} (see Check errors)." if "error" in r
                    else md_table(d13["cols"], r["rows"]))
            L += ["", f"### {DB_CONTEXT} {d13['title']} - {esc(db)}", "", body, "", d13["note"]]
    if errors:
        L += ["", "## Check errors"]
        L += [f"- {esc(cid)}: {esc(e)}" for cid, e in errors]
    L += ["", "---", "Generated by sql-healthcheck-kit. Every fix is for your DBA to review and run in a change window."]
    return "\n".join(L) + "\n", counts, errors


def main(argv=None):
    p = argparse.ArgumentParser(prog="sqlhc", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server", "-S", required=True, help="server name, host,port or host\\instance")
    p.add_argument("--user", "-U", help="SQL login (password from SQLCMDPASSWORD)")
    p.add_argument("--windows-auth", "-E", action="store_true", help="use Windows/Kerberos authentication")
    p.add_argument("--trust-cert", "-C", action="store_true", help="trust the server certificate (lab/self-signed)")
    p.add_argument("--out", "-o", default="sqlhc-out", help="output folder (default sqlhc-out)")
    p.add_argument("--full-query-text", action="store_true", help="do NOT redact literals in query text")
    p.add_argument("--allow-powerful-login", action="store_true",
                   help="run even if the login is sysadmin or can change settings (not recommended)")
    p.add_argument("--sqlcmd", default="sqlcmd", help="path to sqlcmd")
    p.add_argument("--docker", metavar="CONTAINER", help="run sqlcmd inside this container (lab use)")
    p.add_argument("--docker-cmd", default="docker",
                   help="docker command prefix, e.g. 'sudo -n --preserve-env=SQLCMDPASSWORD docker'")
    a = p.parse_args(argv)
    conn = Sqlcmd(a.server, a.user, a.windows_auth, a.trust_cert, a.docker, a.sqlcmd,
                  docker_cmd=a.docker_cmd)
    data = collect(HangLimit(conn), a.full_query_text, a.allow_powerful_login)
    from .html_report import render_html
    md, counts, errors = render_markdown(data)
    page, _, _ = render_html(data)
    os.makedirs(a.out, exist_ok=True)
    rp, hp, jp = (os.path.join(a.out, n) for n in ("report.md", "report.html", "results.json"))
    with open(rp, "w", encoding="utf-8") as f:
        f.write(md)
    with open(hp, "w", encoding="utf-8") as f:
        f.write(page)
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    print(json.dumps({"report": rp, "html": hp, "json": jp, "counts": counts, "errors": len(errors),
                      "databases": len(data["dbs"]), "secs": data["secs"]}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
