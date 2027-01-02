"""Offline tests for lab/run-remote.py with a fake docker and a fake sqlcmd. No container is started.

The fake docker keeps its containers in a folder. For the client container it runs the real kit of
this checkout, and the fake sqlcmd answers from docs/sample-results.json or refuses the connection.
So these tests show what the driver and the kit do, not what a real SQL Server or network does.
"""
import contextlib
import copy
import datetime
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("run_remote", ROOT / "lab" / "run-remote.py")
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)
runner = remote.runner

FAKE = r'''
import json, os, subprocess, sys, time
D = os.environ["FAKE_DIR"]
FAULTS = os.environ.get("FAKE_FAULTS", "").split(",")
P = lambda *a: os.path.join(D, *a)
def read(name, default=""):
    try:
        with open(P(name)) as f:
            return f.read()
    except FileNotFoundError:
        return default
def write(name, text=""):
    with open(P(name), "w") as f:
        f.write(text)
def names(kind):
    return [n[len(kind) + 1:] for n in sorted(os.listdir(D)) if n.startswith(kind + "_")]
def conf_port():
    return [l for l in open(P("server-mount", "mssql.conf")) if l.startswith("tcpport")][0].split("=")[1].strip()

def sqlcmd(a, sql):
    def say(text):
        sys.stderr.write("Sqlcmd: Error: Microsoft ODBC Driver 18 for SQL Server : " + text + "\n")
        return 1
    cert = "SSL Provider: [error:0A000086:SSL routines::certificate verify failed:%s]."
    if a == ["--version"]:
        sys.stderr.write("Sqlcmd: '--version': Unknown Option. Enter '-?' for help.\n")
        return 1
    if a == ["-?"]:
        print("Version 18.7.0001.1 Linux")
        return 0
    host, _, port = a[a.index("-S") + 1].partition(",")
    user = a[a.index("-U") + 1]
    if "-Q" in a:
        sql = a[a.index("-Q") + 1]
    local = host == "localhost"
    if (os.path.exists(P("cut")) and not local) or (port or "1433") != read("port"):
        return say("Login timeout expired.")
    if "-C" not in a:
        if not os.path.exists(P("trusted")):
            return say(cert % "unable to get local issuer certificate")
        if host != "sqllab.test":
            return say(cert % "subject name does not match host name")
    if os.environ.get("SQLCMDPASSWORD") != json.loads(read("pw"))[user]:
        return say("Login failed for user '%s'." % user)
    if sql.endswith("\nGO\n"):
        sql = sql[:-4]
    table = json.loads(read("answers.json"))
    if sql == table["connection"]:
        print("TRUE|TCP|%s|other address" % read("port"))
        return 0
    if sql == table["moving"]:  # a value that is another one in each run
        n = int(read("moves", "0")) + 1
        write("moves", str(n))
        sys.stdout.write("\x1f".join(["a setting"] + [str(n)] * (table["moving_cols"] - 1)) + "\n\n(1 rows affected)\n")
        return 0
    if sql in table["answers"]:
        sys.stdout.write(table["answers"][sql])
        return 0
    if user == "sa":
        if "state <> 0" in sql:
            print("0")
        elif "ProductVersion" in sql:
            print("16.0.9999.1 CU99")
        elif "seed" in FAULTS:
            return say("seed error")
        else:
            write("seeded", read("seeded") + "x")
        return 0
    return say("unknown SQL")

def in_client(path):
    return P("client" + path) if path.startswith("/tmp/") else path

def docker(a):
    with open(P("log"), "a") as f:
        f.write(json.dumps(a) + "\n")
    cmd = a[0] if a[0] != "network" else "network " + a[1]
    name = a[-1]
    if cmd == "network create":
        write("network_" + name)
        return 1 if "network-create" in FAULTS else 0
    if cmd == "run":
        name = a[a.index("--name") + 1]
        kind = name.rsplit("-", 1)[1]
        write("container_" + name)
        mounts = [v.split(":") for x, v in zip(a, a[1:]) if x == "-v"]
        os.symlink([m[0] for m in mounts if m[1] == "/lab"][0], P(kind + "-mount"))
        if kind == "server":
            write("pw", json.dumps({"sa": os.environ["MSSQL_SA_PASSWORD"], "hc_reader": os.environ["HC_PW"]}))
            write("port", conf_port())
        if kind + "-hang" in FAULTS:
            write("hanging")
            time.sleep(60)
        return 1 if kind + "-start" in FAULTS else 0
    if cmd == "port":
        if "port" in FAULTS:
            print("1433/tcp -> 0.0.0.0:1433")
        return 0
    if cmd == "inspect":
        print("sha256:fake" if "Image" in a[2] else "false" if "dead" in FAULTS else "true")
        return 0
    if cmd == "logs":
        print("server log with " + json.loads(read("pw"))["sa"])
        return 0
    if cmd == "restart":
        write("port", conf_port())
        return 0
    if cmd == "network disconnect":
        write("cut")
        return 0
    if cmd == "network connect":
        os.remove(P("cut"))
        return 0
    if cmd in ("rm", "network rm"):
        kind = "container" if cmd == "rm" else "network"
        if "stuck" in FAULTS or name not in names(kind):
            return 1
        os.remove(P(kind + "_" + name))
        return 0
    if cmd in ("ps", "network ls"):
        if "silent" in FAULTS:
            return 1
        part = a[a.index("--filter") + 1].split("=")[1]
        print("\n".join(n for n in names("container" if cmd == "ps" else "network") if part in n))
        return 0
    assert cmd == "exec", a
    env, i = dict(os.environ), 1
    passed = []
    while a[i].startswith("-"):
        if a[i] == "-i":
            i += 1
            continue
        if a[i] == "-e":
            k, eq, v = a[i + 1].partition("=")
            passed.append(k)
            if eq:
                env[k] = in_client(v)
            else:
                assert k in env, k
        i += 2
    if "SQLCMDPASSWORD" not in passed:
        env.pop("SQLCMDPASSWORD", None)
    name, c = a[i], a[i + 1:]
    assert name in names("container"), name
    os.environ.clear()
    os.environ.update(env)
    if c[0].endswith("sqlcmd"):
        if "dead" in FAULTS:
            return 1
        return sqlcmd(c[1:], sys.stdin.read() if "-i" in c else "")
    assert name.endswith("-client"), a
    if c[0] == "bash":
        write("trusted")
        return 0
    if c == ["python3", "--version"]:
        print("Python 3.99")
        return 0
    if c[0] == "test":
        return 0 if os.path.exists(in_client(c[2])) else 1
    if c[0] == "mkdir":
        os.makedirs(in_client(c[1]))
        return 0
    if c[0] == "touch":
        open(in_client(c[1]), "w").close()
        return 0
    if c[0] == "cat":
        sys.stdout.write(open(in_client(c[1]), newline="").read())
        return 0
    assert c[0] == "python3", c
    if "/lab/sqlcmd-cut" in c:
        with open(P("client-mount", "sqlcmd-cut")) as f:
            write("sqlcmd-cut", f.read().replace("/opt/mssql-tools18/bin/sqlcmd", P("bin", "sqlcmd")))
        os.chmod(P("sqlcmd-cut"), 0o755)
    c = [P("sqlcmd-cut") if x == "/lab/sqlcmd-cut" else in_client(x) for x in c]
    env["PATH"] = P("bin") + os.pathsep + env["PATH"]
    return subprocess.run([sys.executable] + c[1:], env=env).returncode

if sys.argv[1] == "docker":
    sys.exit(docker(sys.argv[2:]))
if sys.argv[1] == "openssl":
    a = sys.argv[2:]
    for x, v in zip(a, a[1:]):
        if x in ("-keyout", "-out"):
            open(v, "w").close()
    sys.exit(1 if "openssl" in FAULTS else 0)
sys.exit(sqlcmd(sys.argv[2:], sys.stdin.read() if "-i" in sys.argv else ""))
'''

START = r'''
import importlib.util, sys
spec = importlib.util.spec_from_file_location("run_remote", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.POLL, m.SETTLE = 0.05, 0
if "raw-error" in __import__("os").environ["FAKE_FAULTS"]:
    def raw(self):
        raise KeyError(self.passwords["sa"])
    m.Lab.set_up = raw
sys.exit(m.main(sys.argv[2:]))
'''


def answers():
    """What the fake server says to each query of the kit, taken from the public sample."""
    sample = json.loads((ROOT / "docs" / "sample-results.json").read_text(encoding="utf-8"))

    def text(rows):
        return "".join(runner.SEP.join(r) + "\n" for r in rows) + "\n(%d rows affected)\n" % len(rows)
    out = {runner.PRIV_PROBE["sql"]: text([["0"] * len(runner.PRIV_PROBE["cols"])]),
           runner.DB_PRIV_PROBE["sql"]: text([["0"] * len(runner.DB_PRIV_PROBE["cols"])]),
           "SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 AND HAS_DBACCESS(name) = 1":
           text([["DemoShop"]])}
    res = sample["results"]
    for checks, found in ((remote.SERVER_CHECKS, res["server"]), (remote.DB_CHECKS, res["db"]["DemoShop"])):
        for c in checks:
            out[c["sql"]] = text(found.get(c["id"], {}).get("rows", []))
    moving = next(c for c in remote.SERVER_CHECKS if c["id"] == "S07")
    return {"answers": out, "connection": remote.CONNECTION_SQL,
            "moving": moving["sql"], "moving_cols": len(moving["cols"])}


class Box:
    """A folder with the fakes, and one start of the driver in it."""

    def __init__(self, *faults):
        self.dir = Path(tempfile.mkdtemp())
        self.state, self.tmp = self.dir / "state", self.dir / "tmp"
        for d in (self.state / "bin", self.tmp, self.dir / "python" / "bin", self.state / "client" / "tmp"):
            d.mkdir(parents=True)
        (self.dir / "python" / "bin" / "python3").touch()
        fake = self.dir / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        (self.dir / "start.py").write_text(START, encoding="utf-8")
        (self.state / "answers.json").write_text(json.dumps(answers()), encoding="utf-8")
        for name in ("sqlcmd", "openssl"):
            f = self.state / "bin" / name
            f.write_text('#!/bin/sh\nexec "%s" -S "%s" %s "$@"\n' % (sys.executable, fake, name), encoding="utf-8")
            f.chmod(0o755)
        self.out = self.dir / "out"
        self.env = dict(os.environ, FAKE_DIR=str(self.state), FAKE_FAULTS=",".join(faults), TMPDIR=str(self.tmp),
                        DOCKER="%s -S %s docker" % (sys.executable, fake), LC_ALL="C.UTF-8",
                        PYTHONDONTWRITEBYTECODE="1", PATH=str(self.state / "bin") + os.pathsep + os.environ["PATH"])
        self.argv = [sys.executable, str(self.dir / "start.py"), str(ROOT / "lab" / "run-remote.py"), str(self.out),
                     "--python-dir", str(self.dir / "python")]

    def run(self):
        r = subprocess.run(self.argv, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        self.rc, self.printed = r.returncode, r.stdout.decode("utf-8", "replace")
        return self

    def calls(self):
        log = self.state / "log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def left(self):
        return [n for n in os.listdir(self.state) if n.startswith(("container_", "network_"))]

    def remove(self):
        shutil.rmtree(self.dir, ignore_errors=True)


@unittest.skipIf(os.name == "nt", "the lab driver needs Linux")
class FullRunTests(unittest.TestCase):
    """One run of every case. All tests here read its results."""

    @classmethod
    def setUpClass(cls):
        cls.box = Box().run()
        cls.addClassCleanup(cls.box.remove)
        cls.summary = (cls.box.out / "summary.md").read_text(encoding="utf-8")

    def test_every_expectation_holds(self):
        self.assertEqual(self.box.rc, 0, self.box.printed)
        self.assertIn("Result: PASS", self.summary)
        self.assertNotIn("FAIL", self.summary)
        for case in ("unknown-authority", "docker-before", "full-run", "docker-after", "compare", "wrong-name",
                     "wrong-port", "cut-in-server-checks", "cut-in-database-checks", "other-port"):
            self.assertIn("PASS %s: " % case, self.summary)

    def test_all_names_have_the_test_prefix_and_nothing_is_left(self):
        made = [a[a.index("--name") + 1] for a in self.box.calls() if a[0] == "run"]
        made += [a[-1] for a in self.box.calls() if a[:2] == ["network", "create"]]
        self.assertEqual(len(made), 3)
        self.assertTrue(all(n.startswith("test-hcremote-") for n in made), made)
        self.assertEqual(self.box.left(), [])
        self.assertEqual(os.listdir(str(self.box.tmp)), [])

    def test_containers_are_private_and_nothing_is_pulled(self):
        runs = [a for a in self.box.calls() if a[0] == "run"]
        net = next(a for a in self.box.calls() if a[:2] == ["network", "create"])
        self.assertIn("--internal", net)
        for a in runs:
            self.assertIn("--pull=never", a)
            self.assertEqual(a[a.index("--network") + 1], net[-1])
            self.assertFalse([x for x in a if x in ("-p", "-P", "--privileged") or x.startswith("--publish")])
            self.assertTrue(all(v.endswith(":ro") for x, v in zip(a, a[1:]) if x == "-v"))
        client = next(a for a in runs if a[a.index("--name") + 1].endswith("-client"))
        self.assertFalse([v for v in client if v.endswith("/server:/lab:ro")], "the client got the server's key")

    def test_the_remote_cases_use_neither_docker_nor_trust_cert(self):
        kit = [a for a in self.box.calls() if "sqlhc" in a and "--server" in a]
        self.assertEqual(len(kit), 7)
        for a in kit:
            self.assertFalse({"--docker", "--trust-cert", "-C"} & set(a), a)
            self.assertEqual(a[a.index("--user") + 1], "hc_reader")
        self.assertEqual([a[a.index("--server") + 1] for a in kit],
                         ["sqllab.test", "sqllab.test", "sqlother.test", "sqllab.test,14333", "sqllab.test",
                          "sqllab.test", "sqllab.test,14333"])

    def test_no_password_in_an_argument_or_a_result(self):
        passwords = json.loads((self.box.state / "pw").read_text()).values()
        self.assertEqual(len(set(passwords)), 2)
        texts = [(self.box.state / "log").read_bytes(), self.box.printed.encode()]
        texts += [p.read_bytes() for p in self.box.out.rglob("*") if p.is_file()]
        for value in passwords:
            self.assertFalse([t for t in texts if value.encode() in t])
        self.assertIn("Password in an output: no.", self.summary)

    def test_a_refused_connection_leaves_no_report(self):
        for case in ("unknown-authority", "wrong-name", "wrong-port", "cut-in-server-checks"):
            self.assertFalse((self.box.out / case / "report.md").exists(), case)
            self.assertTrue((self.box.out / case / "stderr.txt").stat().st_size)

    def test_the_summary_says_what_the_late_cut_report_shows(self):
        lost = len(remote.DB_CHECKS) - remote.LATE
        self.assertIn("- Check errors in the cut run: %d of %d checks." % (
            lost, len(remote.DB_CHECKS) + len(remote.SERVER_CHECKS)), self.summary)
        self.assertIn("PASS cut-in-database-checks: both reports say INCOMPLETE above the top findings", self.summary)

    def test_differences_lists_the_value_that_moves_by_itself(self):
        text = (self.box.out / "differences.md").read_text(encoding="utf-8")
        self.assertIn("\n1 of ", text)
        self.assertIn("## S07 (instance) (moves by itself)", text)


@unittest.skipIf(os.name == "nt", "the lab driver needs Linux")
class CleanUpTests(unittest.TestCase):
    def go(self, *faults):
        box = Box(*faults)
        self.addCleanup(box.remove)
        return box.run()

    def stopped(self, box, rc=2):
        self.assertEqual(box.rc, rc, box.printed)
        self.assertIn("Result: FAIL", (box.out / "summary.md").read_text(encoding="utf-8"))
        self.assertEqual(os.listdir(str(box.tmp)), [], "lab keys are left")

    def test_each_failed_step_removes_everything(self):
        # In the fake, a create that fails has already made its object, as docker can do.
        for fault in ("openssl", "network-create", "server-start", "client-start", "dead", "seed"):
            with self.subTest(fault):
                box = self.go(fault)
                self.stopped(box)
                self.assertEqual(box.left(), [])
                self.assertIn("STOPPED: ", box.printed)

    def test_a_password_in_the_server_log_is_removed_and_reported(self):
        box = self.go("dead")
        self.assertEqual((box.out / "server-log.txt").read_text().strip(), "server log with [PASSWORD REMOVED]")
        self.assertIn("Password in an output: yes.", (box.out / "summary.md").read_text(encoding="utf-8"))

    def test_a_password_in_an_exception_is_not_printed(self):
        box = self.go("raw-error")
        self.stopped(box)
        self.assertIn("STOPPED: KeyError: '[PASSWORD REMOVED]'", box.printed)
        self.assertIn("Password in an output: yes.", (box.out / "summary.md").read_text(encoding="utf-8"))

    def test_a_published_port_is_reported(self):
        box = self.go("port", "seed")
        self.stopped(box)
        self.assertIn("FAIL setup: no published port", box.printed)

    def test_left_over_containers_are_named_and_give_exit_code_3(self):
        box = self.go("seed", "stuck")
        self.stopped(box, 3)
        for name in box.left():
            self.assertIn(name.split("_", 1)[1], box.printed)

    def test_a_silent_docker_is_not_called_clean(self):
        box = self.go("seed", "silent")
        self.stopped(box, 3)
        self.assertIn("NOT KNOWN if containers are left", box.printed)

    def test_a_signal_during_a_create_removes_everything(self):
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(number):
                box = Box("server-hang")
                self.addCleanup(box.remove)
                p = subprocess.Popen(box.argv, env=box.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                end = time.monotonic() + 60
                while not (box.state / "hanging").exists() and time.monotonic() < end:
                    time.sleep(0.05)
                p.send_signal(number)
                box.printed = p.communicate(timeout=60)[0].decode()
                box.rc = p.returncode
                self.stopped(box)
                self.assertEqual(box.left(), [])

    def test_an_existing_folder_is_refused_before_docker(self):
        box = Box()
        self.addCleanup(box.remove)
        box.out.mkdir()
        self.assertEqual(box.run().rc, 2)
        self.assertEqual(box.calls(), [])


def results():
    sample = json.loads((ROOT / "docs" / "sample-results.json").read_text(encoding="utf-8"))
    data = {"kit": runner.kit_stamp(), "started_utc": "2027-01-01T10:00:00+00:00", "started": "x", "secs": 1,
            "powerful": [], "dbs": ["DemoShop"], "skipped_dbs": [], "restricted_dbs": [], "full_query_text": False,
            "results": {"server": {}, "db": {"DemoShop": {}}}}
    for checks, new, old in ((remote.SERVER_CHECKS, data["results"]["server"], sample["results"]["server"]),
                             (remote.DB_CHECKS, data["results"]["db"]["DemoShop"],
                              sample["results"]["db"]["DemoShop"])):
        for c in checks:
            new[c["id"]] = {"rows": copy.deepcopy(old.get(c["id"], {}).get("rows", []))}
    return data


def written(data):
    from sqlhc.html_report import render_html
    return {"report.md": runner.render_markdown(data)[0].encode(), "report.html": render_html(data)[0].encode(),
            "results.json": json.dumps(data).encode()}


SINCE = datetime.datetime(2027, 1, 1, 9, 59, tzinfo=datetime.timezone.utc)
UNTIL = datetime.datetime(2027, 1, 1, 10, 1, tzinfo=datetime.timezone.utc)


def failed(judged):
    return [what for what, ok, _ in judged if not ok]


class JudgeTests(unittest.TestCase):
    """Each judgement must be able to fail."""

    def test_refused(self):
        good = (1, "could not connect: reason\n", False, "reason")
        self.assertEqual(failed(remote.judge_refused(*good)), [])
        for i, bad in ((0, 0), (0, 2), (1, "other"), (1, "reason\nTraceback (most"), (2, True)):
            args = list(good)
            args[i] = bad
            self.assertEqual(len(failed(remote.judge_refused(*args))), 1, (i, bad))

    def test_full(self):
        def judge(data, rc=0, err="", files=None):
            return failed(remote.judge_full(rc, err, written(data) if files is None else files, SINCE, UNTIL)[0])
        good = results()
        self.assertEqual(judge(good), [])
        self.assertEqual(judge(good, rc=1), ["exit code 0"])
        self.assertEqual(judge(good, err="x"), ["no error text"])
        self.assertIn("results.json can be read", judge(good, files={}))
        for name in remote.REPORT_FILES[:2]:
            files = written(good)
            del files[name]
            self.assertEqual(judge(good, files=files), ["three report files"])
        for key, value, what in (("kit", {"version": "0"}, "made by this kit"),
                                 ("started_utc", "2027-01-01T09:00:00+00:00", "made during this case"),
                                 ("skipped_dbs", ["x"], "database list is DemoShop"),
                                 ("restricted_dbs", ["x"], "database list is DemoShop")):
            self.assertEqual(judge(dict(good, **{key: value})), [what])
        good["results"]["server"]["S02"] = {"error": "x"}
        self.assertEqual(judge(good), ["no check error"])

    def cut_data(self):
        data = results()
        for c in remote.DB_CHECKS[remote.LATE:]:
            data["results"]["db"]["DemoShop"][c["id"]] = {"error": "connection lost"}
        return data

    def test_late_cut(self):
        def judge(data, rc=1, err="", files=None):
            return failed(remote.judge_cut_late(rc, err, files or written(data), SINCE, UNTIL)[0])
        self.assertEqual(judge(self.cut_data()), [])
        self.assertEqual(judge(self.cut_data(), rc=0), ["exit code 1"])
        self.assertEqual(judge(self.cut_data(), err="Traceback"), ["no Python traceback"])
        whole = results()
        self.assertEqual(len(judge(whole)), 2)  # no lost check, no note
        hidden = self.cut_data()  # one lost check that looks like a clean one
        hidden["results"]["db"]["DemoShop"][remote.DB_CHECKS[-1]["id"]] = {"rows": []}
        self.assertEqual(len(judge(hidden)), 2)
        for name in remote.REPORT_FILES[:2]:
            files = written(self.cut_data())
            page = files[name].decode()
            at = page.index("The assessment is INCOMPLETE")
            note = page[at:page.index("risks.", at) + 6]
            below = page.replace(note, "").replace("## Findings", note + "## Findings").replace(
                "<h2>Findings", note + "<h2>Findings")
            self.assertIn(note, below)
            for bad in (page.replace("INCOMPLETE", "complete"), below):
                files[name] = bad.encode()
                self.assertEqual(judge(None, files=files), ["both reports say INCOMPLETE above the top findings"])

    SAME = "same finding items as the --docker runs"

    def test_compare(self):
        a = results()
        self.assertEqual(failed(remote.compare(a, a, a)[0]), [])
        key = next(c["id"] for c in remote.SERVER_CHECKS if a["results"]["server"][c["id"]]["rows"]
                   and c.get("severity", "info") != "info")
        gone = copy.deepcopy(a)
        row = gone["results"]["server"][key]["rows"][0]
        gone["results"]["server"][key]["rows"] = []
        judged, text = remote.compare(gone, a, a)
        self.assertEqual(failed(judged), [self.SAME])
        self.assertIn("- only --docker: " + " | ".join(row), text)
        self.assertEqual(failed(remote.compare(a, a, gone)[0]), [])  # the --docker runs differ there too
        lost = copy.deepcopy(a)
        lost["results"]["server"][key] = {"error": "lost"}
        self.assertIn("- only remote: error | lost", remote.compare(lost, a, a)[1])

    def test_compare_looks_at_each_item_of_a_check(self):
        cols = next(c["cols"] for c in remote.DB_CHECKS if c["id"] == "D01")

        def heaps(*tables, size="1"):
            data = results()
            data["results"]["db"]["DemoShop"]["D01"] = {
                "rows": [[t if c == "table" else size for c in cols] for t in tables]}
            return data

        def judge(*runs):
            return failed(remote.compare(*runs)[0])
        two = heaps("a", "b")
        self.assertEqual(judge(heaps("b", "a"), two, two), [])
        for other in (heaps("a"), heaps("a", "c"), heaps("a", "b", "b"), heaps("a", "b", "c")):
            self.assertEqual(judge(other, two, two), [self.SAME])
        # Table c comes and goes between the --docker runs: that excuses c, and nothing else.
        three = heaps("a", "b", "c")
        self.assertEqual(judge(three, two, three), [])
        self.assertEqual(judge(heaps("a", "c"), two, three), [self.SAME])
        # Another size is the same item, but it is listed.
        judged, text = remote.compare(heaps("a", "b", size="2"), two, two)
        self.assertEqual(failed(judged), [])
        self.assertIn("## D01 DemoShop\n", text)

    def test_cut_places_follow_the_order_of_the_kit(self):
        asked = []

        class Conn:
            def query(self, sql, db="master"):
                asked.append((sql, db))
                return 0, table.get(sql, ""), ""
        table = answers()["answers"]
        runner.collect(Conn())
        self.assertEqual(asked[remote.last_server_check() - 1], (remote.SERVER_CHECKS[-1]["sql"], "master"))
        self.assertEqual(asked[remote.late_query() - 1], (remote.DB_CHECKS[remote.LATE]["sql"], "DemoShop"))


class DriverTests(unittest.TestCase):
    def lab(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(folder), True)
        return remote.Lab(folder, folder, "image", ["docker"])

    def test_a_password_on_a_command_line_is_refused(self):
        lab = self.lab()
        for value in lab.passwords.values():
            with self.assertRaises(remote.LabError):
                lab.start(["true", "x" + value])
        self.assertFalse((lab.out / "commands.log").exists())

    def test_a_case_that_cannot_run_does_not_stop_the_others_and_is_no_pass(self):
        for fault in (remote.LabError("x"), KeyError("y")):
            lab, ran = self.lab(), []

            def bad(e=fault):
                raise e
            lab.set_up = lambda: None
            lab.cases = lambda: [("one", bad), ("two", lambda: ran.append(1))]
            with contextlib.redirect_stdout(io.StringIO()):
                lab.run()
                self.assertEqual((ran, lab.summary(True)), ([1], 1))

    def test_a_password_in_a_failed_judgement_is_not_printed(self):
        lab, printed = self.lab(), io.StringIO()
        lab.finished = True
        with contextlib.redirect_stdout(printed):
            lab.record("case", remote.judge_refused(1, "odd text " + lab.passwords["hc_reader"], False, "reason"))
            self.assertEqual(lab.summary(True), 1)
        for text in (printed.getvalue(), (lab.out / "summary.md").read_text(encoding="utf-8")):
            self.assertNotIn(lab.passwords["hc_reader"], text)
            self.assertIn("odd text [PASSWORD REMOVED]", text)
        self.assertTrue(lab.leaked)

    def test_a_password_in_a_note_is_found_before_the_verdict(self):
        lab = self.lab()
        lab.finished, lab.notes = True, ["- " + lab.passwords["sa"]]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lab.summary(True), 1)
        self.assertIn("Result: FAIL", (lab.out / "summary.md").read_text(encoding="utf-8"))

    def clean_up_with(self, ends_at):
        """clean_up with a create that cannot be killed. It makes the server when it ends, at the
        given wait, or it does not end (None)."""
        lab, there, waits = self.lab(), [], []

        class RootCommand:
            args, pid, returncode = ["sudo", "docker", "run"], 1, None
            stdin = stdout = stderr = None

            def poll(self):
                return self.returncode

            def kill(self):
                raise PermissionError("not yours")

            def wait(self, secs):
                waits.append(secs)
                if len(waits) != ends_at:
                    raise subprocess.TimeoutExpired("docker", secs)
                self.returncode = 0
                there.append(lab.server)

        def docker(*args):
            if args[0] == "rm" and args[-1] in there:
                there.remove(args[-1])
            return 0, "\n".join(there).encode() if args[0] == "ps" else b"", b""
        lab.procs, lab.docker, lab.created = [RootCommand()], docker, True
        printed, settle = io.StringIO(), remote.SETTLE
        remote.SETTLE = 0
        try:
            with contextlib.redirect_stdout(printed):
                clean = lab.clean_up()
                return clean, lab.summary(clean), there, printed.getvalue()
        finally:
            remote.SETTLE = settle

    def test_a_create_that_cannot_be_stopped_is_never_called_clean(self):
        clean, rc, _, printed = self.clean_up_with(None)
        self.assertEqual((clean, rc), (False, 3))
        self.assertIn("STILL RUNNING", printed)
        self.assertIn("NOT KNOWN if containers are left", printed)

    def test_a_container_that_comes_late_is_removed(self):
        for ends_at in (1, 2, 3):
            clean, rc, there, _ = self.clean_up_with(ends_at)
            self.assertEqual((clean, rc, there), (True, 2, []))

    def test_a_signal_while_a_command_starts_does_not_lose_the_command(self):
        lab, real = self.lab(), remote.subprocess.Popen

        def popen(*args, **kw):
            lab.interrupted(15, None)
            return "the command"
        remote.subprocess.Popen = popen
        try:
            with self.assertRaises(SystemExit):
                lab.start(["true"])
        finally:
            remote.subprocess.Popen = real
        self.assertEqual((lab.procs, lab.signal), (["the command"], 0))

    def test_exit_codes(self):
        for finished, leaked, ok, clean, want in ((True, False, True, True, 0), (True, False, False, True, 1),
                                                  (True, True, True, True, 1), (False, False, True, True, 2),
                                                  (True, False, True, False, 3)):
            lab = self.lab()
            lab.finished, lab.leaked = finished, leaked
            lab.results = [("case", "what", ok, "")]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lab.summary(clean), want)

    @unittest.skipUnless(os.name != "nt" and shutil.which("openssl"), "needs openssl and Unix file rights")
    def test_the_certificate_is_from_the_lab_authority_and_has_one_name(self):
        lab = self.lab()
        lab.certificates()
        self.addCleanup(shutil.rmtree, str(lab.tmp), True)
        ca, pem = str(lab.tmp / "client" / "ca.pem"), str(lab.tmp / "server" / "mssql.pem")

        def verify(host):
            return subprocess.run(["openssl", "verify", "-CAfile", ca, "-verify_hostname", host, pem],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode
        self.assertEqual(verify(remote.HOST), 0)
        self.assertNotEqual(verify(remote.OTHER_HOST), 0)
        self.assertEqual(lab.tmp.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(p.name for p in lab.tmp.rglob("*") if p.is_file()),
                         ["ca.pem", "mssql.conf", "mssql.key", "mssql.pem", "sqlcmd-cut"])
        self.assertFalse([p for p in lab.tmp.rglob("ca.key")], "the authority's key was kept")


if __name__ == "__main__":
    unittest.main()
