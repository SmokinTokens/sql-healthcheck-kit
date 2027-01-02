#!/usr/bin/env python3
"""LAB ONLY: run the kit over a network, from a second container, with a checked certificate.

Two throwaway containers share one private network, and no port is published:
  - a SQL Server 2022 with a certificate from a throwaway lab authority;
  - a client with sqlcmd (mssql-tools18) and Python, which runs the kit by the server's NAME,
    without --docker and without --trust-cert.

The cases and what each must show are in judge_* and in Lab.cases(). One extra pair of runs uses
--docker on the same server, so that differences.md can list what changes with the way in.

Passwords are random, stay in the environment and are never on a command line. The server container
keeps MSSQL_SA_PASSWORD in its config until it is removed. Starting it sets ACCEPT_EULA=Y: you accept
the Microsoft SQL Server Developer Edition licence. Nothing is downloaded (--pull=never).

Usage: python3 lab/run-remote.py NEW_OUT_DIR --python-dir DIR
  DIR is a relocatable Linux Python (DIR/bin/python3). The client gets it read-only, because the SQL
  Server image has sqlcmd but no Python.
  If docker needs sudo:
  DOCKER="sudo -n --preserve-env=MSSQL_SA_PASSWORD,SQLCMDPASSWORD,HC_PW docker" python3 lab/run-remote.py ...
Exit code: 0 every expectation held, 1 one did not, 2 the lab did not finish, 3 something is left over.
"""
import argparse
import datetime
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sqlhc import runner  # noqa: E402
from sqlhc.checks import DB_CHECKS, PROBE_SYSTEM_DBS, SERVER_CHECKS  # noqa: E402
from sqlhc.compare import _canon, _key  # noqa: E402

IMAGE = "mcr.microsoft.com/mssql/server:2022-latest"
TOOLS = "/opt/mssql-tools18/bin"
HOST, OTHER_HOST = "sqllab.test", "sqlother.test"  # both reach the server; only the first is in the certificate
PORT, OTHER_PORT = 1433, 14333
REPORT_FILES = ("report.md", "report.html", "results.json")
NO_CONNECTION = "could not connect or run the privilege probe: "
KIT_HERE = [sys.executable, "-m", "sqlhc"]
POLL, READY_SECS, CUT_SECS, SETTLE, STOP_SECS = 2, 240, 90, 2, 5
LATE = 4  # the late cut comes before this database check (counted from 0), so some of them have answered

CONNECTION_SQL = (
    "SET NOCOUNT ON; SELECT CONCAT(encrypt_option, '|', net_transport, '|', local_tcp_port, '|', "
    "CASE WHEN client_net_address = local_net_address OR client_net_address LIKE '<%' "
    "THEN 'same address' ELSE 'other address' END) FROM sys.dm_exec_connections WHERE session_id = @@SPID")
READY_SQL = "SET NOCOUNT ON; SELECT COUNT(*) FROM sys.databases WHERE state <> 0"
VERSION_SQL = ("SET NOCOUNT ON; SELECT CONCAT(CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)), ' ', "
               "CAST(SERVERPROPERTY('ProductUpdateLevel') AS varchar(30)))")

# The kit starts sqlcmd once per query. This stand-in starts the real sqlcmd every time; before query
# number BREAK_AT it only waits until the driver has cut the network, so the cut is always at one place.
CUT_SQLCMD = """#!/bin/bash
real=%s/sqlcmd
if [ "$1" = --version ]; then exec "$real" "$@"; fi
n=$(( $(cat "$BREAK_DIR/count" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$BREAK_DIR/count"
if [ "$n" = "$BREAK_AT" ]; then
  : > "$BREAK_DIR/reached"
  for _ in $(seq 1 500); do [ -e "$BREAK_DIR/cut" ] && break; sleep 0.2; done
fi
exec "$real" "$@"
""" % TOOLS


class LabError(Exception):
    """A step of the lab itself failed, so it says nothing about the kit."""


def last_server_check():
    """Number of the query that sends the last instance check (query 1 is the rights probe)."""
    return 1 + len(SERVER_CHECKS)


def late_query(databases=1):
    """Number of the query that sends database check LATE of the first database."""
    return last_server_check() + 1 + len(PROBE_SYSTEM_DBS) + databases + LATE + 1


def judge_refused(rc, err, folder_there, text):
    """A connection that must fail: clear text, exit code 1 and no report folder."""
    return [("exit code 1", rc == 1, rc),
            ("the kit says: " + text, text in err, err.strip()[:300]),
            ("no Python traceback", "Traceback" not in err, ""),
            ("no report folder", not folder_there, "")]


def read_results(files):
    try:
        return json.loads(files["results.json"].decode("utf-8"))
    except (KeyError, ValueError):
        return None


def judge_report(files, since, until):
    """The three files are there, and this kit made them during this case."""
    data = read_results(files)
    out = [("three report files", sorted(files) == sorted(REPORT_FILES), sorted(files)),
           ("results.json can be read", data is not None, "")]
    if data is None:
        return out, None
    started = datetime.datetime.fromisoformat(data["started_utc"])
    return out + [("made by this kit", data["kit"] == runner.kit_stamp(), data["kit"]),
                  ("made during this case", since.replace(microsecond=0) <= started <= until, data["started_utc"]),
                  ("database list is DemoShop", data["dbs"] == ["DemoShop"] and not data["skipped_dbs"]
                   and not data["restricted_dbs"], data["dbs"])], data


def judge_full(rc, err, files, since, until):
    out, data = judge_report(files, since, until)
    errors = runner.errors_of(data) if data else ["no results"]
    return out + [("exit code 0", rc == 0, rc), ("no error text", not err.strip(), err.strip()[:300]),
                  ("no check error", not errors, errors)], data


def judge_cut_late(rc, err, files, since, until):
    """A cut between two database checks: the kit writes a report that must name every lost check."""
    out, data = judge_report(files, since, until)
    lost = ["DemoShop/" + c["id"] for c in DB_CHECKS[LATE:]]
    seen = [cid for cid, _ in runner.errors_of(data)] if data else []
    note = "Note: %d check(s) could not run, so this summary may miss risks." % len(lost)
    pages = {n: files.get(n, b"").decode("utf-8", "replace") for n in REPORT_FILES[:2]}
    return out + [("exit code 1", rc == 1, rc), ("no Python traceback", "Traceback" not in err, ""),
                  ("exactly the lost checks are check errors", seen == lost, seen),
                  ("both reports say that checks could not run", all(note in p for p in pages.values()), "")], data


def cut_facts(files, data, full):
    """What a reader of the late-cut report sees next to the report of the full run."""
    def counts(d):
        sev = [f[0]["severity"] for f in runner.findings_of(d)]
        return ", ".join("%d %s" % (sev.count(s), s) for s in ("high", "medium", "low"))
    md = files["report.md"].decode("utf-8")
    return ["- Findings in the full run: %s. In the cut run: %s." % (
                counts(full) if full else "not known", counts(data)),
            "- Check errors in the cut run: %d of %d checks." % (len(runner.errors_of(data)),
                                                                len(SERVER_CHECKS) + len(DB_CHECKS)),
            "- The word INCOMPLETE is in report.md: %s." % ("yes" if "INCOMPLETE" in md else "no"),
            "- The note \"could not run\" comes after the top findings: %s." % (
                "yes" if 0 <= md.find("**", md.find("## Executive summary")) < md.find("could not run") else "no")]


def results_by_place(data):
    places = {("(instance)", cid): r for cid, r in data["results"]["server"].items()}
    places.update({(db, cid): r for db, checks in data["results"]["db"].items() for cid, r in checks.items()})
    return places


def changed(a, b):
    """{(place, check): (only in a, only in b)} for each check whose rows or error differ."""
    a, b = results_by_place(a), results_by_place(b)
    out = {}
    for key in sorted(set(a) | set(b)):
        x, y = a.get(key, {"error": "not in this run"}), b.get(key, {"error": "not in this run"})
        if x != y:
            left = [["error", x["error"]]] if "error" in x else []
            right = [["error", y["error"]]] if "error" in y else []
            xr, yr = list(x.get("rows", [])), list(y.get("rows", []))
            for row in x.get("rows", []):
                if row in yr:
                    xr.remove(row)
                    yr.remove(row)
            out[key] = (left + xr, right + yr)
    return out


def finding_items(data):
    """How often each finding row is there. What makes two rows the same item (for example the table
    name) is the rule of sqlhc.compare; other values, such as a size, are not part of it."""
    return Counter((chk["severity"], chk["id"], where) + _key(chk, _canon(chk, list(row)))
                   for chk, where, rows in runner.findings_of(data) for row in rows)


def compare(remote, docker_before, docker_after):
    """(judgements, text). Each item must be there as often as in a --docker run. When those two
    runs differ for that one item, the remote count may be one of theirs or between them. A check
    with a value that also moves between the --docker runs is marked in the text."""
    here, before, after = map(finding_items, (remote, docker_before, docker_after))
    only = ["%s: %d remote, %d and %d --docker" % (" | ".join(map(str, i)), here[i], before[i], after[i])
            for i in sorted(set(here) | set(before) | set(after), key=repr)
            if not min(before[i], after[i]) <= here[i] <= max(before[i], after[i])]
    own = set(changed(docker_before, docker_after))
    diffs = changed(remote, docker_before)
    text = ["# Remote run and --docker run on the same server", "",
            "%d of %d results differ. \"moves by itself\" = the two --docker runs differ there too." % (
                len(diffs), len(results_by_place(remote))),
            "The PASS or FAIL is about the finding items (check, place, name). Other values, such as sizes and",
            "counts, and the information checks are only listed here. Read them.", ""]
    for (place, cid), (left, right) in diffs.items():
        text += ["## %s %s%s" % (cid, place, " (moves by itself)" if (place, cid) in own else ""), ""]
        text += ["- only remote: " + " | ".join(map(str, r)) for r in left]
        text += ["- only --docker: " + " | ".join(map(str, r)) for r in right]
        text += [""] if left or right else ["- same rows in another order", ""]
    return [("same finding items as the --docker runs", not only, only)], "\n".join(text) + "\n"


class Lab:
    def __init__(self, out, python_dir, image, docker):
        self.out, self.python_dir, self.image, self.docker_cmd = out, python_dir, image, docker
        tag = "test-hcremote-" + secrets.token_hex(4)
        self.tag, self.net, self.server, self.client = tag, tag + "-net", tag + "-server", tag + "-client"
        self.passwords = {"sa": self.password(), "hc_reader": self.password()}
        self.tmp = None
        self.created = self.finished = self.leaked = self.starting = False
        self.signal = 0
        self.procs, self.results, self.notes, self.data = [], [], [], {}

    @staticmethod
    def password():
        return "Lab-" + secrets.token_urlsafe(18) + "9a!"

    # --- commands, files and records -------------------------------------------------------------

    def scrub(self, data):
        for value in self.passwords.values():
            if value.encode() in data:
                self.leaked = True
                data = data.replace(value.encode(), b"[PASSWORD REMOVED]")
        return data

    def clean(self, text):
        return self.scrub(str(text).encode("utf-8", "replace")).decode("utf-8")

    def say(self, text):
        """The only way to print: nothing goes to the screen or a job log with a password in it."""
        print(self.clean(text), flush=True)

    def save(self, name, data):
        path = self.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.scrub(data if isinstance(data, bytes) else data.encode("utf-8")))

    def start(self, argv, login=None, stdin=subprocess.DEVNULL):
        if any(value in arg for arg in argv for value in self.passwords.values()):
            raise LabError("refused: a password would be on a command line")
        with open(self.out / "commands.log", "a", encoding="utf-8") as f:
            f.write(" ".join(shlex.quote(a) for a in argv) + "\n")
        env = dict(os.environ, MSSQL_SA_PASSWORD=self.passwords["sa"], HC_PW=self.passwords["hc_reader"])
        env.pop("SQLCMDPASSWORD", None)
        if login:
            env["SQLCMDPASSWORD"] = self.passwords[login]
        self.starting = True  # a signal waits until the new command is in the list
        try:
            proc = subprocess.Popen(argv, env=env, cwd=str(ROOT), stdin=stdin,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.procs.append(proc)
        except OSError as e:
            raise LabError("could not start %s: %s" % (argv[0], e))
        finally:
            self.starting = False
            if self.signal:
                number, self.signal = self.signal, 0
                self.interrupted(number, None)
        return proc

    def interrupted(self, number, frame):
        if self.starting:
            self.signal = number
        else:
            raise SystemExit("interrupted by signal %d" % number)

    @staticmethod
    def stop(proc):
        """True when the command has ended. Docker through sudo belongs to root and cannot be killed
        from here; clean_up must then not say that everything is gone."""
        if proc.poll() is not None:
            return True
        try:
            proc.kill()
        except OSError:
            pass
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
        try:
            proc.wait(STOP_SECS)
        except subprocess.TimeoutExpired:
            return False
        return True

    def finish(self, proc, secs, data=None):
        """(exit code, stdout, stderr). A command that gives no answer is stopped."""
        try:
            out, err = proc.communicate(data, timeout=secs)
        except BaseException as e:
            self.stop(proc)
            if isinstance(e, subprocess.TimeoutExpired):
                raise LabError("no answer in %d s: %s" % (secs, " ".join(proc.args[:8])))
            raise
        return proc.returncode, out, err

    def docker(self, *args, login=None, data=None, secs=60):
        proc = self.start(self.docker_cmd + list(args), login, subprocess.DEVNULL if data is None else subprocess.PIPE)
        return self.finish(proc, secs, data)

    def must(self, what, *args, **kw):
        rc, out, err = self.docker(*args, **kw)
        if rc:
            self.save("failed-step.txt", err + out)
            raise LabError("%s failed with exit code %d (see failed-step.txt)" % (what, rc))
        return out.decode("utf-8", "replace").strip()

    def in_client(self, path):
        rc, _, _ = self.docker("exec", self.client, "test", "-e", path)
        if rc not in (0, 1):
            raise LabError("could not look for %s in the client (exit code %d)" % (path, rc))
        return rc == 0

    def record(self, case, judgements):
        for what, ok, seen in judgements:
            self.results.append((case, what, bool(ok), self.clean(seen)))
            self.say("%s %s: %s%s" % ("ok  " if ok else "FAIL", case, what, "" if ok else " -- saw: %s" % (seen,)))

    # --- set up ----------------------------------------------------------------------------------

    def openssl(self, *args):
        rc, _, _ = self.finish(self.start(["openssl", *map(str, args)]), 60)
        if rc:
            raise LabError("openssl %s failed" % args[0])

    def write_conf(self, port):
        (self.tmp / "server" / "mssql.conf").write_text(
            "[network]\ntlscert = /lab/mssql.pem\ntlskey = /lab/mssql.key\ntlsprotocols = 1.2\n"
            "forceencryption = 1\ntcpport = %d\n" % port, encoding="ascii")

    def certificates(self):
        # Only this folder (mode 0700) keeps other users of this machine out: the server in the container
        # has another user ID, so its key must be readable there. The client never gets that folder.
        self.tmp = Path(tempfile.mkdtemp(prefix="hcremote-"))
        ca, srv, cli = self.tmp / "ca", self.tmp / "server", self.tmp / "client"
        for d in (ca, srv, cli):
            d.mkdir()
        (ca / "ext.cnf").write_text("subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\n"
                                    "keyUsage=digitalSignature,keyEncipherment\n" % HOST, encoding="ascii")
        new = ("req", "-newkey", "rsa:2048", "-nodes")
        self.openssl(*new, "-x509", "-days", "2", "-subj", "/CN=SQL kit throwaway lab CA",
                     "-keyout", ca / "ca.key", "-out", cli / "ca.pem")
        self.openssl(*new, "-subj", "/CN=" + HOST, "-keyout", srv / "mssql.key", "-out", ca / "mssql.csr")
        self.openssl("x509", "-req", "-in", ca / "mssql.csr", "-CA", cli / "ca.pem", "-CAkey", ca / "ca.key",
                     "-CAserial", ca / "ca.srl", "-CAcreateserial", "-days", "2",
                     "-extfile", ca / "ext.cnf", "-out", srv / "mssql.pem")
        shutil.rmtree(ca)
        self.write_conf(PORT)
        (cli / "sqlcmd-cut").write_text(CUT_SQLCMD, encoding="ascii")
        for d in (srv, cli):
            d.chmod(0o755)
            for f in d.iterdir():
                f.chmod(0o644)
        (cli / "sqlcmd-cut").chmod(0o755)

    def sa(self, sql, port=PORT, secs=60, query=True):
        args = ["exec", "-i", "-e", "SQLCMDPASSWORD", "-e", "HC_PW", self.server, TOOLS + "/sqlcmd",
                "-S", "localhost,%d" % port, "-U", "sa", "-C", "-b", "-l", "5"]
        return self.docker(*args, *(["-h", "-1", "-W"] if query else []), "-i", "/dev/stdin",
                           login="sa", data=sql.encode("utf-8"), secs=secs)

    def wait_ready(self, port):
        end = time.monotonic() + READY_SECS
        while time.monotonic() < end:
            rc, out, _ = self.sa(READY_SQL, port)
            if rc == 0 and out.strip() == b"0":
                return
            rc, out, _ = self.docker("inspect", "-f", "{{.State.Running}}", self.server)
            if rc or out.strip() != b"true":
                break
            time.sleep(POLL)
        _, out, err = self.docker("logs", "--tail", "40", self.server)
        self.save("server-log.txt", out + err)
        raise LabError("SQL Server was not ready (see server-log.txt)")

    def set_up(self):
        self.certificates()
        self.created = True  # before the first create: a command can fail after docker did its work
        self.must("network create", "network", "create", "--internal", self.net)
        self.must("server start", "run", "-d", "--pull=never", "--name", self.server, "--network", self.net,
                  "--network-alias", HOST, "--network-alias", OTHER_HOST, "--memory", "4g",
                  "-e", "MSSQL_MEMORY_LIMIT_MB=3200", "-e", "ACCEPT_EULA=Y", "-e", "MSSQL_SA_PASSWORD",
                  "-v", "%s:/lab:ro" % (self.tmp / "server"), self.image, "bash", "-c",
                  "cp /lab/mssql.conf /var/opt/mssql/mssql.conf && exec /opt/mssql/bin/sqlservr", secs=120)
        self.must("client start", "run", "-d", "--pull=never", "--name", self.client, "--network", self.net,
                  "--memory", "1g", "-e", "LC_ALL=C.UTF-8", "-e", "PYTHONDONTWRITEBYTECODE=1",
                  "-e", "PATH=%s:/opt/python/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin" % TOOLS,
                  "-v", "%s:/lab:ro" % (self.tmp / "client"), "-v", "%s:/opt/python:ro" % self.python_dir,
                  "-v", "%s:/kit/sqlhc:ro" % (ROOT / "sqlhc"), "-w", "/kit",
                  "--entrypoint", "sleep", self.image, "infinity", secs=120)
        self.record("setup", [("no published port", not (self.must("port list", "port", self.server)
                                                         or self.must("port list", "port", self.client)), "")])
        self.must("the kit in the client", "exec", self.client, "python3", "-m", "sqlhc", "--help")
        self.wait_ready(PORT)
        for name in ("lab/seed-demo.sql", "sql/grant-reader.sql", "lab/workload.sql"):
            rc, _, _ = self.sa((ROOT / name).read_text(encoding="utf-8"), secs=300, query=False)
            if rc:
                raise LabError("%s failed (output withheld)" % name)
        self.notes += ["- Kit: commit %s, %s" % (commit(), json.dumps(runner.kit_stamp())),
                       "- Server: SQL Server " + self.sa(VERSION_SQL)[1].decode("utf-8", "replace").strip(),
                       "- Image: " + self.must("image id", "inspect", "-f", "{{.Image}}", self.server),
                       "- Client: " + self.must("client python", "exec", self.client, "python3", "--version") + "; "
                       + " ".join(re.findall(r"Version \S+", self.docker("exec", self.client, "sqlcmd", "-?")[1]
                                             .decode("utf-8", "replace"))[:1])]

    # --- cases -----------------------------------------------------------------------------------

    def kit_args(self, case, server, *extra):
        return ["python3", "-m", "sqlhc", "--server", server, "--user", "hc_reader", *extra, "--out", "/tmp/hc/" + case]

    def keep(self, case, result):
        """Save what the kit printed and wrote; return (exit code, stderr, files, folder is there)."""
        rc, out, err = result
        self.save(case + "/stdout.txt", out)
        self.save(case + "/stderr.txt", err)
        there, files = self.in_client("/tmp/hc/" + case), {}
        for name in REPORT_FILES if there else ():
            got, data, _ = self.docker("exec", self.client, "cat", "/tmp/hc/%s/%s" % (case, name))
            if got == 0:
                files[name] = data
                self.save("%s/%s" % (case, name), data)
        return rc, err.decode("utf-8", "replace"), files, there

    def sqlcmd(self, case, server):
        """The same -S value with plain sqlcmd: its whole text, where the kit shows one line."""
        rc, out, err = self.docker("exec", "-e", "SQLCMDPASSWORD", self.client, "sqlcmd", "-S", server, "-U",
                                   "hc_reader", "-b", "-h", "-1", "-W", "-Q", CONNECTION_SQL, login="hc_reader")
        self.save(case + "/sqlcmd.txt", out + err)
        return rc, out.decode("utf-8", "replace").strip()

    def works(self, case, server, port):
        rc, seen = self.sqlcmd(case, server)
        want = "TRUE|TCP|%d|other address" % port
        self.record(case, [("connection is " + want, rc == 0 and seen == want, seen)])
        since = now()
        got = self.docker("exec", "-e", "SQLCMDPASSWORD", self.client, *self.kit_args(case, server),
                          login="hc_reader", secs=900)
        rc, err, files, _ = self.keep(case, got)
        judgements, self.data[case] = judge_full(rc, err, files, since, now())
        self.record(case, judgements)

    def refused(self, case, server, text):
        rc, _ = self.sqlcmd(case, server)
        self.record(case, [("plain sqlcmd fails too", rc == 1, rc)])
        got = self.docker("exec", "-e", "SQLCMDPASSWORD", self.client, *self.kit_args(case, server),
                          login="hc_reader", secs=300)
        rc, err, _, there = self.keep(case, got)
        self.record(case, judge_refused(rc, err, there, text))

    def by_docker(self, case):
        """The other way in: the lab-only --docker option, from this machine."""
        since, out = now(), self.tmp / case  # not the results folder: save() must see the files first
        proc = self.start(KIT_HERE + ["--server", "localhost", "--user", "hc_reader", "--trust-cert",
                                      "--sqlcmd", TOOLS + "/sqlcmd", "--docker", self.server,
                                      "--docker-cmd", shlex.join(self.docker_cmd), "--out", str(out)], "hc_reader")
        rc, printed, err = self.finish(proc, 900)
        self.save(case + "/stdout.txt", printed)
        self.save(case + "/stderr.txt", err)
        files = {n: (out / n).read_bytes() for n in REPORT_FILES if (out / n).exists()}
        for name, data in files.items():
            self.save("%s/%s" % (case, name), data)
        judgements, self.data[case] = judge_full(rc, err.decode("utf-8", "replace"), files, since, now())
        self.record(case, judgements)

    def compared(self):
        runs = [self.data.get(c) for c in ("full-run", "docker-before", "docker-after")]
        if not all(runs):
            raise LabError("one of the three runs has no results, so nothing was compared")
        judgements, text = compare(*runs)
        self.save("differences.md", text)
        self.record("compare", judgements)

    def cut(self, case, query):
        """Run the kit and take the server off the network just before one query."""
        folder, since = "/tmp/cut-" + case, now()
        self.must("folder for the cut", "exec", self.client, "mkdir", folder)
        proc = self.start(self.docker_cmd + [
            "exec", "-e", "SQLCMDPASSWORD", "-e", "BREAK_DIR=" + folder, "-e", "BREAK_AT=%d" % query, self.client,
            *self.kit_args(case, HOST, "--sqlcmd", "/lab/sqlcmd-cut")], "hc_reader")
        try:
            end = time.monotonic() + CUT_SECS
            while not self.in_client(folder + "/reached"):
                if time.monotonic() > end or proc.poll() is not None:
                    raise LabError("the kit did not get to query %d" % query)
                time.sleep(POLL / 4)
            self.must("network cut", "network", "disconnect", self.net, self.server)
            self.must("go on after the cut", "exec", self.client, "touch", folder + "/cut")
            got = self.finish(proc, 900)
        finally:
            self.stop(proc)
            self.docker("network", "connect", "--alias", HOST, "--alias", OTHER_HOST, self.net, self.server)
        return (*self.keep(case, got), since)

    def cut_early(self):
        rc, err, _, there, _ = self.cut("cut-in-server-checks", last_server_check())
        self.record("cut-in-server-checks", judge_refused(
            rc, err, there, "refusing to run: login can change master (probe failed)"))

    def cut_late(self):
        rc, err, files, _, since = self.cut("cut-in-database-checks", late_query())
        judgements, data = judge_cut_late(rc, err, files, since, now())
        self.record("cut-in-database-checks", judgements)
        if data and "report.md" in files:
            self.notes += ["", "## What the report of the late cut shows", ""]
            self.notes += cut_facts(files, data, self.data.get("full-run"))

    def other_port(self):
        self.write_conf(OTHER_PORT)
        self.must("server restart", "restart", "-t", "60", self.server, secs=120)
        self.wait_ready(OTHER_PORT)
        self.works("other-port", "%s,%d" % (HOST, OTHER_PORT), OTHER_PORT)

    def trust_authority(self):
        self.must("trust in the lab authority", "exec", "-u", "0", self.client, "bash", "-c",
                  "cp /lab/ca.pem /usr/local/share/ca-certificates/hcremote-lab.crt && update-ca-certificates")

    def cases(self):
        certificate = NO_CONNECTION + "Sqlcmd: Error: Microsoft ODBC Driver 18 for SQL Server : SSL Provider: " \
            "[error:0A000086:SSL routines::certificate verify failed:"
        # The client does not know the lab authority yet, so this case comes first.
        yield "unknown-authority", lambda: self.refused(
            "unknown-authority", HOST, certificate + "unable to get local issuer certificate]")
        self.trust_authority()
        yield "docker-before", lambda: self.by_docker("docker-before")
        yield "full-run", lambda: self.works("full-run", HOST, PORT)
        yield "docker-after", lambda: self.by_docker("docker-after")
        yield "compare", self.compared
        yield "wrong-name", lambda: self.refused(
            "wrong-name", OTHER_HOST, certificate + "subject name does not match host name]")
        yield "wrong-port", lambda: self.refused(
            "wrong-port", "%s,%d" % (HOST, OTHER_PORT),
            NO_CONNECTION + "Sqlcmd: Error: Microsoft ODBC Driver 18 for SQL Server : Login timeout expired.")
        yield "cut-in-server-checks", self.cut_early
        yield "cut-in-database-checks", self.cut_late
        yield "other-port", self.other_port

    def run(self):
        self.set_up()
        for case, step in self.cases():
            try:
                step()
            except Exception as e:  # the other cases still run, and this one is never a pass
                self.record(case, [("the lab could run this case", False, "%s: %s" % (type(e).__name__, e))])
        self.finished = True

    # --- clean up --------------------------------------------------------------------------------

    def left_over(self):
        """Names of ours that docker still shows, or None when docker does not answer."""
        names = []
        for args in (("ps", "-a", "--format", "{{.Names}}"), ("network", "ls", "--format", "{{.Name}}")):
            rc, out, _ = self.docker(*args, "--filter", "name=" + self.tag)
            if rc:
                return None
            names += out.decode("utf-8", "replace").split()
        return names

    def clean_up(self):
        """True when docker shows none of our names, no command of ours can still make one, and the keys
        are gone. Every step runs on its own."""
        left, alive = [], []
        if self.created:
            # Look twice: docker can finish a create after its command was interrupted.
            clean = 0
            for _ in range(5):
                for args in (("rm", "-f", "-v", self.client), ("rm", "-f", "-v", self.server),
                             ("network", "rm", self.net)):
                    try:
                        self.docker(*args)
                    except (LabError, OSError):
                        pass
                alive = [p for p in self.procs if not self.stop(p)]  # before the look, not after it
                try:
                    left = self.left_over()
                except (LabError, OSError):
                    left = None
                clean = clean + 1 if left == [] and not alive else 0
                if clean == 2:
                    break
                time.sleep(SETTLE)
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
            if self.tmp.exists():
                self.say("LEFT OVER: folder with the lab keys: %s" % self.tmp)
                left = (left or []) + [str(self.tmp)]
        for p in alive:
            self.say("STILL RUNNING, could not be stopped: process %d: %s" % (p.pid, " ".join(p.args[:8])))
        if left is None or alive:
            self.say("NOT KNOWN if containers are left: docker did not finish. Look for %s and %s" % (
                self.tag, self.tmp))
        if left:
            self.say("LEFT OVER: " + " ".join(left))
        return left == [] and not alive

    def summary(self, clean):
        more = self.notes + ["", "## Expectations", ""]
        more += ["- %s %s: %s%s" % ("PASS" if ok else "FAIL", case, what, "" if ok else " -- saw: %s" % seen)
                 for case, what, ok, seen in self.results]
        more = self.clean("\n".join(more))  # before the verdict, because it can set leaked
        good = self.finished and not self.leaked and all(r[2] for r in self.results)
        lines = ["# Lab run against a remote server", "",
                 "- Result: %s" % ("PASS" if good and clean else "FAIL"),
                 "- All cases ran: %s. Password in an output: %s. Containers, network and keys seen to be gone: %s."
                 % tuple("yes" if x else "no" for x in (self.finished, self.leaked, clean))]
        self.save("summary.md", "\n".join(lines) + "\n" + more + "\n")
        self.say("RESULT: %s (%s)" % ("PASS" if good and clean else "FAIL", self.out / "summary.md"))
        return 3 if not clean else 2 if not self.finished else 0 if good else 1


def commit():
    """The commit of this checkout, with -dirty when a tracked file was changed."""
    try:
        r = subprocess.run(["git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"],
                           cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return "not known"
    return r.stdout.decode("ascii", "replace").strip() or "not known"


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out", type=Path, help="new folder for the results")
    p.add_argument("--python-dir", type=Path, required=True, help="relocatable Linux Python for the client")
    p.add_argument("--image", default=IMAGE, help="SQL Server 2022 image that is already on this machine")
    a = p.parse_args(argv)
    python_dir = a.python_dir.resolve()
    if not (python_dir / "bin" / "python3").exists():
        p.error("no bin/python3 in %s" % python_dir)
    if not shutil.which("openssl"):
        p.error("openssl not found")
    try:
        a.out.mkdir()
    except OSError as e:
        p.error("the results need a new folder: %s" % e)
    lab = Lab(a.out.resolve(), python_dir, a.image, shlex.split(os.environ.get("DOCKER", "docker")))
    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    old = [signal.signal(s, lab.interrupted) for s in signals]
    try:
        lab.run()
    except (Exception, SystemExit) as e:
        lab.say("STOPPED: %s: %s" % (type(e).__name__, e))
        lab.notes.append("- Stopped: %s" % e)
    finally:
        for s in signals:
            signal.signal(s, signal.SIG_IGN)
        try:
            rc = lab.summary(lab.clean_up())
        finally:
            for s, handler in zip(signals, old):
                signal.signal(s, handler)
    return rc


if __name__ == "__main__":
    sys.exit(main())
