"""Put labels on names in a finished report, before you send it.

Usage: python3 -m sqlhc.label REPORT_FOLDER --out NEW_FOLDER [--all-databases]

It reads results.json in REPORT_FOLDER and writes a new folder with results.json,
report.md and report.html. It never changes the first folder.

  always              the SIDs in check S49 (column grantee_sid) become SID1, SID2, ...
  --all-databases     each user database becomes DB1, DB2, ... and its files DB1_FILE1, ...
  --database NAME     the same, only for this database (you can use it more than once)

The list of labels goes into a file of its own, outside the new folder. Only you can
read it. Do not send it: it holds the real names. Keep it for a second run and give it
with --old-list, so that the same database gets the same label again.

The new files are NOT anonymous: the tool prints what it does not hide.
It needs no network and no SQL Server.
"""
import argparse
import contextlib
import copy
import heapq
import json
import os
import re
import signal
import sys
import threading

from . import win_private
from .checks import DB_CHECKS, PRIV_PROBE, SERVER_CHECKS, TOO_POWERFUL
from .compare import SYSTEM_DBS, CompareError, _db_of, load, read_json
from .html_report import render_html
from .runner import kit_stamp, render_markdown

FORMAT = "sqlhc-labels-1"
NOTE = "Do not send this file. It holds the real names behind the labels. Keep it for the next run."
UNPARSABLE = "(unparsable name)"  # the collector's own word in skipped_dbs; in another list it is a real name
# What these checks show when DB_NAME() cannot name the database. All others read sys.databases.name, which is
# always a real name, also when it is spelled NULL or ?, or show the number of the database (S21, S22).
MISSING = {"S06": "NULL", "S13": "NULL", "S14": "?", "S48": "NULL"}
# From 3.13 on, os.mkdir(mode=0o700) makes a private folder on Windows too; before that the mode is ignored.
WINDOWS_PYTHON = (3, 13)
WINDOWS_NOTE = ("  Note: on Windows this tool was tested in one setup only. Look at the rights of the list with icacls, "
                "as docs/windows.md shows.")
# The collector stores what S59 could not judge as one text: START; NAME: CAUSE; NAME: CAUSE. These are its causes.
S59_START = next(c for c in SERVER_CHECKS if c["id"] == "S59")["unjudged"]["error"] + "; "
S59_CAUSES = (
    "NULL settings with AUTO_CLOSE ON: consistent with a database closed by AUTO_CLOSE; closure itself not measured; "
    "delayed durability or target recovery time unknown",
    "unknown: delayed durability or target recovery time is NULL or undocumented; cause not established")
S59_CAUSE = re.compile(": (?:" + "|".join(map(re.escape, S59_CAUSES)) + r")(?=; |\Z)")
S59_HIDDEN = re.compile(r"\(not visible to this login\): [0-9]+ database\(s\) have files in sys\.master_files but no "
                        r"sys\.databases row this login can see; settings unknown(?=; |\Z)")
S59_TAIL = re.compile(r"(?:; [0-9]+ output line\(s\) could not be parsed \(odd characters in a name\?\))?\Z")
S59_LEFT_OUT = ("the label tool left out the databases and causes here, because it could not tell for sure where a "
                "database name ends")
S59_NO_NAMES = re.compile(re.escape(S59_START + S59_LEFT_OUT) + S59_TAIL.pattern)
LONGEST_NAME = 128  # of a database in SQL Server, which counts a character above U+FFFF as two
COUNT_NOTE = re.compile(r"[0-9]+ (?:ONLINE user )?database\(s\) have ")
NOT_HIDDEN = """\
The new files are NOT anonymous. The tool does not hide:
  - login, user, owner, role, credential, proxy, audit, endpoint and linked server names
  - schema, table, index, column, constraint, statistic, trigger, procedure, key and certificate names
  - job names, the query text in S14, and drive or mount point names
  - the instance name, which can be part of the service name in S36 and S47
  - the text of check errors, which can hold any name, also the server name (only S59 gets the database labels)
  - server version, sizes, counts and dates"""


class LabelError(Exception):
    pass


def show(text):
    """One line for the screen: a name can hold control characters, or letters this terminal cannot show."""
    text = "".join(c if c.isprintable() else "\\u%04x" % ord(c) for c in str(text))
    code = getattr(sys.stdout, "encoding", None) or "utf-8"
    return text.encode(code, "backslashreplace").decode(code)


def _strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _check_ok(chk, r):
    if not isinstance(r, dict) or not r or set(r) - {"rows", "error"} or not isinstance(r.get("error", ""), str):
        return False
    rows = r.get("rows", [])
    return isinstance(rows, list) and all(_strings(x) and len(x) == len(chk["cols"]) for x in rows)


def _listed(data):
    """The names in the three database lists. Only skipped_dbs can hold the collector's own word."""
    return data["dbs"] + data["restricted_dbs"] + [n for n in data["skipped_dbs"] if n != UNPARSABLE]


def _not_ours(data):
    """What does not fit a results.json that this kit writes, or None. Never quotes the file."""
    if set(data) != {"kit", "started_utc", "started", "secs", "probe", "powerful", "dbs", "skipped_dbs",
                     "restricted_dbs", "results", "full_query_text"}:
        return "its fields are not the fields that this kit writes"
    if set(data["kit"]) != {"version", "checks_sha256"} or data["kit"]["checks_sha256"] != kit_stamp()["checks_sha256"]:
        return "another version of the checks made it; use the kit that made the file"
    time = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d"
    probe, lists = data["probe"], [data["dbs"], data["restricted_dbs"], data["skipped_dbs"]]
    if not (isinstance(data["started"], str) and re.fullmatch(time, data["started"], re.A)
            and isinstance(data["started_utc"], str) and re.fullmatch(time + r"\+00:00", data["started_utc"], re.A)
            and type(data["secs"]) in (int, float) and abs(data["secs"]) < 1e9 and type(data["full_query_text"]) is bool
            and isinstance(probe, dict) and set(probe) == set(PRIV_PROBE["cols"])
            and all(v in ("0", "1") for v in probe.values())
            and _strings(data["powerful"]) and set(data["powerful"]) <= set(TOO_POWERFUL)):
        return "the facts about the run are not in the form that this kit writes"
    if not all(_strings(x) for x in lists) or len(_listed(data)) != len(set(_listed(data))):
        return "its database lists are not in the form that this kit writes"
    res = data["results"]
    server = {k: v for k, v in res["server"].items() if k != "DBLIST"}  # compare.load() looked at DBLIST
    parts = [(SERVER_CHECKS, server)] + [(DB_CHECKS, checks) for checks in res["db"].values()]
    if set(res) != {"server", "db"} or set(res["db"]) != set(data["dbs"]) or any(
            set(part) != {c["id"] for c in checks} for checks, part in parts):
        return "its list of checks or databases is not complete, or holds something else"
    for checks, part in parts:
        for chk in checks:
            if not _check_ok(chk, part[chk["id"]]):
                return f"the result of check {chk['id']} is not in the form that this kit writes"
    return None


def read_results(folder):
    data = load(os.path.join(folder, "results.json"), "results.json")
    why = _not_ours(data)
    if why:
        raise LabelError("results.json: " + why)
    try:
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise LabelError("results.json: it holds broken Unicode text") from None
    return data


def _one_to_one(labels):
    return len({v.lower() for v in labels.values()}) == len(labels)


def read_list(path):
    """A list that this tool wrote. A list that is wrong in any way is refused."""
    d = read_json(path, "old list")
    keys = {"format": str, "note": str, "all_databases": bool, "databases": dict, "sids": dict, "files": dict}
    if not isinstance(d, dict) or set(d) != set(keys) or d["format"] != FORMAT \
            or not all(isinstance(d[k], t) for k, t in keys.items()):
        raise LabelError("old list: this is not a list of labels that this tool wrote")

    def fits(labels, name, label):
        return isinstance(labels, dict) and all(isinstance(v, str) and re.fullmatch(label, v)
                                                and re.fullmatch(name, k, re.S) for k, v in labels.items())
    number = "[1-9][0-9]{0,8}"
    if not (fits(d["databases"], ".+", "DB" + number) and fits(d["sids"], "0x[0-9A-F]+", "SID" + number)
            and all(fits(files, ".*", re.escape(db) + "_FILE" + number) for db, files in d["files"].items())):
        raise LabelError("old list: a name or a label in it is not in the form that this tool writes")
    if not all(_one_to_one(x) for x in [d["databases"], d["sids"]] + list(d["files"].values())):
        raise LabelError("old list: it gives one label to two names")
    if not set(d["files"]) <= set(d["databases"].values()):
        raise LabelError("old list: it has file names of a database that is not in it")
    return d


def new_list():
    return {"format": FORMAT, "note": NOTE, "all_databases": False, "databases": {}, "sids": {}, "files": {}}


def _give(labels, name, prefix, taken=()):
    """The label of a name. A new one is never a label or a real name that is already in use."""
    if name not in labels:
        used, n = {v.lower() for v in labels.values()} | set(taken), 1
        while f"{prefix}{n}".lower() in used:
            n += 1
        labels[name] = f"{prefix}{n}"
    return labels[name]


def _database(chk, row, real=()):
    """The user database an instance row is about, or None for a system database or a word of the kit.

    'real' = names that are known from another place, for a check that can also show a missing name."""
    name = _db_of(chk, row)
    if name is None or name in SYSTEM_DBS:
        return None
    if name == MISSING.get(chk["id"]) and name not in real:
        return None
    # A row like '(not visible to this login)' counts databases that the login cannot see. Only its note shows
    # that for sure: a real database can have the same name, and its state can be 'unknown' too.
    if name.startswith("(") and f"'{name}'" in chk["sql"] and COUNT_NOTE.match(row[-1]):
        return None
    return name


def _s59(data):
    """(parts, tail) of the S59 error, or None when it is not the text that lists databases.

    parts = [(name, rest)], with name None for hidden databases. It is None when there is more than one way to
    read the text, or none: a name can hold any sign, also "; " and a whole cause."""
    error = data["results"]["server"]["S59"].get("error", "")
    if not error.startswith(S59_START):
        return None
    tail = S59_TAIL.search(error, len(S59_START)).group(0)
    text = error[len(S59_START):len(error) - len(tail)]
    cause = {m.start(): m.end() for m in S59_CAUSE.finditer(text)}
    # Each place where a part can start: how many ways lead there (2 = more than one), and the last step.
    ways, todo, end = {0: (1, None)}, [0], len(text) + 2
    while todo:
        start = heapq.heappop(todo)  # the first one, so that every way to it is known
        steps = [(text[start:i], text[i:cause[i]], cause[i] + 2)
                 for i in range(start + 1, start + LONGEST_NAME + 1)
                 if i in cause and i - start + sum(c > "\uffff" for c in text[start:i]) <= LONGEST_NAME]
        hidden = S59_HIDDEN.match(text, start)
        if hidden:
            steps.append((None, hidden.group(0), hidden.end() + 2))
        for name, rest, after in steps:
            if after not in ways:
                heapq.heappush(todo, after)
            ways[after] = (min(2, ways[start][0] + ways.get(after, (0,))[0]), (start, name, rest))
    if ways.get(end, (0,))[0] != 1:
        return None, tail
    parts = []
    while end:
        end, name, rest = ways[end][1]
        parts.append((name, rest))
    return parts[::-1], tail


def _label_s59(data, names):
    """Put the labels into the S59 error. When a name cannot be found for sure, leave all names and causes out."""
    found, dbs = _s59(data), names["databases"]
    if found is None or not (dbs or names["all_databases"]):
        return
    parts, tail = found
    text = S59_LEFT_OUT if parts is None else "; ".join(
        rest if name is None else dbs.get(name, name) + rest for name, rest in parts)
    data["results"]["server"]["S59"]["error"] = S59_START + text + tail


def _rows(data):
    """(check, name of the database or None, row) for each row; None = a check of the instance."""
    for chk in SERVER_CHECKS:
        for row in data["results"]["server"][chk["id"]].get("rows", []):
            yield chk, None, row
    for db in data["dbs"]:
        for chk in DB_CHECKS:
            for row in data["results"]["db"][db][chk["id"]].get("rows", []):
                yield chk, db, row


def names_in(data):
    """Each user database that the file names, once, in a fixed order."""
    found = [_database(chk, row) for chk, db, row in _rows(data) if db is None]
    found += [name for name, _ in (_s59(data) or [None])[0] or []]  # S59 can be the only place of a name
    return list(dict.fromkeys(_listed(data) + [n for n in found if n is not None]))


def unnamed(data, real):
    """{"S06": 2}: rows with a file or table name for which the server did not name the database."""
    out = {}
    for chk, db, row in _rows(data):
        if db is None and {"file", "table"} & set(chk["cols"]) and chk["id"] in MISSING \
                and _db_of(chk, row) == MISSING[chk["id"]] and MISSING[chk["id"]] not in real:
            out[chk["id"]] = out.get(chk["id"], 0) + 1
    return out


def shared_word(data, real):
    """{"S06": 2}: rows that show the word for a missing name while a real database has that name too.

    They get the label of that database, so no name stays, but a row can be of another, hidden database."""
    out = {}
    for chk, db, row in _rows(data):
        word = MISSING.get(chk["id"])
        if db is None and word in real and _db_of(chk, row) == word:
            out[chk["id"]] = out.get(chk["id"], 0) + 1
    return out


def _table(cell, name, label):
    """S13 writes [database].[schema].[table]: put the label in the first part."""
    first = re.match(r"\[(?:[^\]]|\]\])*\](?=\.)", cell)
    for start in ("[" + name.replace("]", "]]") + "]", "[" + name + "]", first and first.group(0)):
        if start and cell.startswith(start + "."):
            return f"[{label}]" + cell[len(start):]
    raise LabelError("results.json: a table name in check S13 is not in the form [database].[schema].[table]")


def put_labels(data, names, chosen=()):
    """New data with labels. 'names' is the list: it gets the new labels. 'chosen' = databases to label."""
    data, dbs = copy.deepcopy(data), names["databases"]
    present = names_in(data)
    for name in chosen:
        if name not in present:
            raise LabelError(f"--database: no user database has exactly this name in results.json: {show(name)}")
    for name in present:  # v0.3.0 cut the spaces at the ends of a name, so its list can hold the shorter one
        short = name.strip()
        if name not in dbs and name not in chosen and not names["all_databases"] and short in dbs and short not in present:
            raise LabelError(f'old list: it has a label for "{show(short)}", but results.json has "{show(name)}", with '
                             "spaces around it. A label never moves to another name: give this name a label of its own "
                             "with --database and the spaces, or use --all-databases")
    lost = [c for c in unnamed(data, present) if names["all_databases"] or MISSING[c] in dbs]
    if lost:  # a hidden database, or one that is really called NULL: its file or table name would stay
        raise LabelError(f"results.json: check {lost[0]} has a row without a database name, so the tool cannot put a "
                         "label on it. Run the collector again with a login that can see every database "
                         "(VIEW ANY DATABASE), or start without an old list and use --database for each name")
    real = {n.lower() for n in present} | {n.lower() for n in dbs}
    for name in present:
        if names["all_databases"] or name in chosen:
            _give(dbs, name, "DB", real)
    for name in present:
        if name not in dbs and name.lower() in {v.lower() for v in dbs.values()}:
            raise LabelError(f"a database without a label has the name of a label: {show(name)}. "
                             "Give it a label too: use --database or --all-databases")
    for chk, db, row in _rows(data):
        cols = chk["cols"]
        if chk["id"] == "S49":
            i = cols.index("grantee_sid")
            if re.fullmatch("0[xX][0-9A-Fa-f]+", row[i]):
                row[i] = _give(names["sids"], "0x" + row[i][2:].upper(), "SID")
            elif row[i] != "(no sid)":
                raise LabelError("results.json: a grantee_sid in check S49 is not a SID. Use the files that the "
                                 "collector wrote, without changes by hand")
        name = db if db is not None else _database(chk, row, present)
        if name not in dbs:
            continue
        label = dbs[name]
        if db is None:
            row[cols.index("database" if "database" in cols else "name")] = label
        if chk["id"] == "S13":
            row[cols.index("table")] = _table(row[cols.index("table")], name, label)
        if "file" in cols:
            i = cols.index("file")
            row[i] = _give(names["files"].setdefault(label, {}), row[i], label + "_FILE")
    for x in ("dbs", "restricted_dbs", "skipped_dbs"):
        data[x] = [n if x == "skipped_dbs" and n == UNPARSABLE else dbs.get(n, n) for n in data[x]]
    data["results"]["db"] = {dbs.get(n, n): checks for n, checks in data["results"]["db"].items()}
    _label_s59(data, names)
    return data


def still_there(data, names):
    """{"S14 statement_110ch": 2}: cells that still hold a name or SID that has a label."""
    # A text can hold a name without its outer spaces (v0.3.0 also wrote it so), so look for both.
    words = list(dict.fromkeys(w for n in names["databases"] for w in (n, n.strip()))) + list(names["sids"])
    files = [f for x in names["files"].values() for f in x]
    # A very short name is in almost every text, and so is a file name like "data": they count only as a whole word.
    parts = [re.escape(w) for w in words if len(w) > 3 and w.strip()]
    parts += [r"(?<![^\W_])" + re.escape(w) + r"(?![^\W_])" for w in words + files if w.strip()]
    if not parts:
        return {}
    find, out = re.compile("|".join(parts), re.I), {}

    def look(place, text):
        if find.search(text):
            out[place] = out.get(place, 0) + 1
    labels = set(names["databases"].values())
    for chk, db, row in _rows(data):
        name = db if db is not None else _db_of(chk, row)
        for col, cell in zip(chk["cols"], row):
            if name in labels:  # skip only what put_labels() wrote: a label can also be the real name of something else
                if col == "file" or db is None and col == ("database" if "database" in chk["cols"] else "name"):
                    continue
                if chk["id"] == "S13" and col == "table":
                    cell = cell[len(f"[{name}]"):]
            look(f"{chk['id']} {col}", cell)
    for part in [data["results"]["server"]] + list(data["results"]["db"].values()):
        for cid, r in part.items():
            look(f"{cid} error", r.get("error", ""))
    return out


def _inside(path, folder):
    # normcase() changes nothing on Linux and macOS. Windows reads C:\Report and c:\report as one place.
    path, folder = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    if os.path.splitdrive(path)[0] != os.path.splitdrive(folder)[0]:
        return False  # two drives of Windows; commonpath() stops there
    return os.path.commonpath([path, folder]) == folder


def _fixed(path):
    """The same place without links in the folders above it, so that a link that changes later has no effect."""
    folder, name = os.path.split(os.path.abspath(path))
    return os.path.join(os.path.realpath(folder), name)


def _places(first, new, names_path):
    """Refuse a place where a file could be lost, or where the list could be sent by accident."""
    if win_private.on_windows():
        for name, path in (("REPORT_FOLDER", os.path.realpath(first)), ("--out", new), ("--list", names_path)):
            if win_private.odd_path(path):
                raise LabelError(f"{name}: use an ordinary path such as C:\\folder\\name")
    if os.path.lexists(new):
        raise LabelError(f"--out must be a new folder: {show(new)} is already there")
    if not os.path.isdir(os.path.dirname(new)):
        raise LabelError(f"--out: the folder above {show(new)} does not exist")
    if _inside(new, first):
        raise LabelError("--out must not be inside the report folder")
    if _inside(names_path, new) or _inside(names_path, first):
        raise LabelError("--list must be outside the new folder and outside the report folder")
    if os.path.lexists(names_path):
        raise LabelError(f"the file for the list is already there: {show(names_path)}. Use --list with a new name")


def _write(f, text):
    f.write(text)
    f.flush()
    os.fsync(f.fileno())


def _undo(made, folder):
    """Remove what this run made, and nothing else: another program can have put a file there since."""
    for path, st in made:
        with contextlib.suppress(OSError):
            if os.path.samestat(os.lstat(path), st):
                os.unlink(path)
    if folder:
        with contextlib.suppress(OSError):
            os.rmdir(folder)  # does nothing when there is something else in it


def _new_list(path):
    """A new, empty file for the list, as a file descriptor."""
    if win_private.on_windows():
        return win_private.create(path)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def _not_private(fd, st):
    """What to tell the user when others may be able to read the list, or ""."""
    if win_private.on_windows():
        why = win_private.problem(fd)
        return why and (f"the list cannot be private in this place: {why}. "
                        "Use --list with a file on a local NTFS drive, for example in your user folder")
    if st.st_mode & 0o077 or st.st_uid != os.geteuid():
        return ("the list cannot be private in this place (for example on a Windows drive in WSL). "
                "Use --list with a file in your Linux home folder")
    return ""


@contextlib.contextmanager
def _hold_ctrl_c():
    """On Windows, note Ctrl+C and stop only where the code calls what this gives.

    Else it can come after a file was made and before the tool noted it, and the file would stay.
    After the last call everything is written, so a later Ctrl+C in here changes nothing."""
    pressed = []

    def stop_if_pressed():
        if pressed:
            raise KeyboardInterrupt
    # Without these, Ctrl+C never raises KeyboardInterrupt in here: another thread, a handler that is not from
    # Python (None; Python could not put it back), or Ctrl+C that is switched off.
    if not win_private.on_windows() or threading.current_thread() is not threading.main_thread() \
            or signal.getsignal(signal.SIGINT) in (None, signal.SIG_IGN):
        yield stop_if_pressed
        return
    before = signal.signal(signal.SIGINT, lambda *_: pressed.append(True))
    try:
        yield stop_if_pressed
    finally:
        signal.signal(signal.SIGINT, before)


def save(new, files, names_path, names):
    """All of it or nothing. The list is first, because it must be private before a name goes into it."""
    with _hold_ctrl_c() as stop_if_pressed:
        fd = _new_list(names_path)
        folder, made = None, []
        try:
            with open(fd, "w", encoding="utf-8") as f:
                st = os.fstat(f.fileno())
                made.append((names_path, st))
                why = _not_private(f.fileno(), st)
                if why:
                    raise LabelError(why)
                stop_if_pressed()
                _write(f, json.dumps(names, indent=1) + "\n")
            os.mkdir(new, 0o700)  # stops when somebody made it in the meantime
            folder = new
            for name, text in files.items():
                with open(os.path.join(new, name), "x", encoding="utf-8") as f:
                    made.append((f.name, os.fstat(f.fileno())))
                    stop_if_pressed()
                    _write(f, text)
            stop_if_pressed()
        except BaseException:  # also Ctrl+C: leave no half folder and no list behind
            _undo(made, folder)
            raise


def run(a):
    if not a.out or a.list == "":
        raise LabelError("--out and --list need a name")
    if win_private.on_windows() and sys.version_info < WINDOWS_PYTHON:
        raise LabelError("on Windows this tool needs Python %d.%d or newer" % WINDOWS_PYTHON)
    new = _fixed(a.out)
    names_path = _fixed(a.list) if a.list else new + "-labels-DO-NOT-SEND.json"
    data = read_results(a.folder)
    names = read_list(a.old_list) if a.old_list else new_list()
    names["all_databases"] = names["all_databases"] or a.all_databases
    _places(a.folder, new, names_path)
    present = names_in(data)  # of the first file: with labels in it, the S59 text can have more than one reading
    shared = shared_word(data, present)
    data = put_labels(data, names, a.database)
    save(new, {"results.json": json.dumps(data, indent=1), "report.md": render_markdown(data)[0],
               "report.html": render_html(data)[0]}, names_path, names)
    plain = [n for n in present if n not in names["databases"]]
    left, lost = still_there(data, names), unnamed(data, present)
    print(f"New folder: {show(new)} (results.json, report.md, report.html)")
    print(f"List of labels: {show(names_path)}")
    print("  This list holds the real names: do not send it. Keep it for the next run (--old-list).")
    if win_private.on_windows():
        print(WINDOWS_NOTE)
    print("Databases without a label: " + (", ".join(show(n) for n in plain) or "none"))
    if lost:
        print("Rows without a database name; their file or table names have no label: "
              + ", ".join(f"{c} ({n}x)" for c, n in lost.items()))
    if shared:
        print("A database here is really called NULL or ?, the word for a missing name. These rows count as rows of it, "
              "but some can be of a database that this login cannot see: "
              + ", ".join(f"{c} ({n}x)" for c, n in shared.items()))
    if S59_NO_NAMES.match(data["results"]["server"]["S59"].get("error", "")):
        print("S59 error: the tool left out the databases and causes, because it could not tell for sure where a "
              "database name ends. They are in the first report.")
    print(NOT_HIDDEN)
    if left:
        print("A name or SID that has a label is still in these places: "
              + ", ".join(f"{place} ({n}x)" for place, n in left.items()))
    print("Read the new files before you send them. Send only files from the new folder.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="sqlhc.label", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder", metavar="REPORT_FOLDER", help="the folder that the collector wrote")
    p.add_argument("--out", "-o", required=True, metavar="NEW_FOLDER", help="a folder that does not exist yet")
    p.add_argument("--all-databases", action="store_true", help="put a label on each user database")
    p.add_argument("--database", action="append", default=[], metavar="NAME",
                   help="put a label on this database (exact name; can be used more than once)")
    p.add_argument("--list", metavar="FILE", help="where the list goes (default NEW_FOLDER-labels-DO-NOT-SEND.json)")
    p.add_argument("--old-list", metavar="FILE", help="the list of the first run: use the same labels again")
    a = p.parse_args(argv)
    try:
        return run(a)
    except OSError as e:
        why = f"{e.strerror or type(e).__name__}" + (f": {show(e.filename)}" if e.filename else "")
        print(f"label failed: {why}", file=sys.stderr)
    except (LabelError, CompareError) as e:
        print(f"label failed: {e}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
