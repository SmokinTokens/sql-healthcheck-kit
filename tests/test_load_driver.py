"""Offline tests for lab/load/run-load.sh with a fake docker and a fake collector.

No SQL Server or Docker needed. The fake docker logs every call and names each
`docker exec` by the SQL it receives on stdin, so the tests can check the order of
steps: above all that xe-stop.sql runs on every exit path once the capture start was
attempted (success, failure, interrupt, KEEP=1), and that only our container is removed.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "lab", "load", "run-load.sh")

FAKE_DOCKER = r'''#!{py}
import os, sys, time
a = sys.argv[1:]
log = os.environ["FAKE_LOG"]
fail = set(filter(None, os.environ.get("FAKE_FAIL", "").split(",")))
def out(line):
    with open(log, "a") as f:
        f.write(line + "\n")
cmd = a[0] if a else ""
if cmd == "inspect" and "--type" in a:
    out("inspect-name " + a[-1])
    if os.environ.get("FAKE_INSPECT_HANG"):
        time.sleep(120)
    sys.exit(int(os.environ.get("FAKE_INSPECT_RC", "1")))
if cmd == "inspect":
    print(os.environ.get("FAKE_IMAGE_ID", "sha256:abc123"))
    sys.exit(0)
if cmd == "create":
    out("create " + " ".join(a[1:]))
    rc = int(os.environ.get("FAKE_RUN_RC", "0"))
    if rc == 0 or os.environ.get("FAKE_CREATE_PRINTS"):
        print(os.environ.get("FAKE_CREATE_PRINTS", "cid123"), flush=True)
    if os.environ.get("FAKE_CREATE_HANG"):
        time.sleep(120)
    sys.exit(rc)
if cmd == "start":
    out("start " + " ".join(a[1:]))
    sys.exit(int(os.environ.get("FAKE_START_RC", "0")))
if cmd in ("rm", "stop"):
    out(cmd + " " + " ".join(a[1:]))
    if os.environ.get("FAKE_TEARDOWN_HANG"):
        time.sleep(120)
    sys.exit(0)
if cmd == "exec":
    if "-Q" in a:
        q = a[a.index("-Q") + 1]
        if "dm_exec_sessions" in q:
            kind = "sessions"
            out("exec sessions")
            if os.environ.get("FAKE_SESSIONS_HANG"):
                time.sleep(120)
            print(os.environ.get("FAKE_SESSIONS_LEFT", "0"))
            sys.exit(0)
        else:
            kind = "query"
    else:
        sql = sys.stdin.read() if "-i" in a else ""
        if any(x.startswith("hcload-") for x in a):  # the real collector's -H run token
            kind = "collector"
            print("1")
        elif "STATE = START" in sql:
            kind = "xe-start"
        elif "STATE = STOP" in sql:
            kind = "xe-stop"
            delay = float(os.environ.get("FAKE_STOP_DELAY", "0"))
            if delay:
                open(os.environ["FAKE_MARK"] + ".stop", "w").close()
                time.sleep(delay)
        elif "dm_db_session_space_usage" in sql:
            kind = "tempdb"
            import re as _re
            for n, (nonce, idx) in enumerate(_re.findall(r"SELECT 'TDB', '([0-9a-f]+)', ([0-9]+),", sql)):
                print("\x1f".join(["TDB", nonce, idx, str(n), str(2 * n)]))
        elif "fn_xe_file_target_read_file" in sql:
            kind = "xe-export"
            if os.environ.get("FAKE_EXPORT_HANG"):
                out("exec xe-export")
                time.sleep(120)
            print("XEF\x1f1\x1f0")
        elif "WHILE @i < 200" in sql:
            kind = "workload"
            passes = os.environ["FAKE_MARK"] + ".wl"
            with open(passes, "a") as f:
                f.write("x")
            if os.environ.get("FAKE_WL_BLOCK") and os.path.getsize(passes) >= 2:
                if os.environ.get("FAKE_WL_IGNORE_TERM"):
                    import signal
                    signal.signal(signal.SIGTERM, signal.SIG_IGN)
                with open(os.environ["FAKE_MARK"] + ".wlpid", "w") as f:
                    f.write(str(os.getpid()))
                time.sleep(120)
            time.sleep(0.1)
        elif "DemoShop" in sql and "CREATE DATABASE" in sql:
            kind = "seed"
        else:
            kind = "sql"
    if kind != "workload":
        out("exec " + kind)
    if kind == os.environ.get("FAKE_HANG_KIND"):
        if os.environ.get("FAKE_HANG_IGNORE_TERM"):
            import signal
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        with open(os.environ["FAKE_MARK"] + ".hang", "w") as f:
            f.write(str(os.getpid()))
        time.sleep(120)
    sys.exit(1 if kind in fail else 0)
out("other " + " ".join(a))
sys.exit(0)
'''

FAKE_PY = r'''#!{py}
import json, os, sys, time
a = sys.argv[1:]
if a and a[0] == "lab/load/measure_collector.py":
    mode = os.environ.get("FAKE_COLLECTOR", "ok")
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write("collector " + a[a.index("--run") + 1] + "\n")
    if mode == "real":  # the REAL collector (lab/load/measure_collector.py), via the fake docker
        os.execv({py!r}, [{py!r}] + a)
    if mode == "orphan":  # exits at once, leaving a child in its process group behind
        import subprocess
        c = subprocess.Popen(["sleep", "120"])
        with open(os.environ["FAKE_MARK"] + ".orphan", "w") as f:
            f.write(str(c.pid))
    if mode == "hang":
        open(os.environ["FAKE_MARK"], "w").close()
        time.sleep(60)
        sys.exit(0)
    calls = []
    if mode == "checks":  # two real catalog checks, with the hashes the collector would record
        sys.path.insert(0, "lab/load")
        sys.path.insert(0, ".")
        import measure_collector as mc
        from sqlhc.checks import PRIV_PROBE, SERVER_CHECKS
        for i, (cid, sql) in enumerate(((PRIV_PROBE["id"], PRIV_PROBE["sql"]),
                                        (SERVER_CHECKS[0]["id"], SERVER_CHECKS[0]["sql"])), 1):
            calls.append({"run": 1, "seq": i, "check": cid, "db": "master", "text_sha256_utf16": mc.text_hash(sql)})
    with open(a[a.index("--out") + 1], "x") as f:
        json.dump({"run": int(a[a.index("--run") + 1]), "host_token": "hcload-%016x" % 1,
                   "complete": True, "calls": calls}, f)
    sys.exit(int(mode[2:]) if mode.startswith("rc") else 0)  # rc5/rc6: collector's own nonzero exits
if a and a[0] == "lab/load/aggregate.py":
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write("aggregate" + (" tempdb" if "--tempdb" in a else "") + "\n")
os.execv({py!r}, [{py!r}] + a)
'''


class RunLoadDriverTests(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.log = os.path.join(self.d, "calls.log")
        self.docker = os.path.join(self.d, "fake-docker")
        self.py = os.path.join(self.d, "fake-py")
        for path, body in ((self.docker, FAKE_DOCKER), (self.py, FAKE_PY)):
            with open(path, "w") as f:
                f.write(body.replace("{py}", sys.executable).replace("{py!r}", repr(sys.executable)))
            os.chmod(path, 0o700)
        self.out = os.path.join(self.d, "out")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def env(self, **kw):
        e = dict(os.environ, DOCKER=self.docker, PY=self.py, FAKE_LOG=self.log, PAUSE="0", RUNS="2",
                 FAKE_MARK=os.path.join(self.d, "mark"))
        e.pop("KEEP", None)
        e.update(kw)
        return e

    def run_script(self, **kw):
        return subprocess.run(["bash", SCRIPT, "test-x", self.out], env=self.env(**kw),
                              capture_output=True, text=True, timeout=60)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [ln.split(" ")[0] + (" " + ln.split(" ")[1] if ln.startswith("exec ") else "")
                    for ln in f.read().splitlines()]

    def meta(self):
        with open(os.path.join(self.out, "meta.txt")) as f:
            return f.read()

    def assert_stop_after_start_then_rm(self, calls, stops=1, rm=True):
        self.assertIn("exec xe-start", calls)
        self.assertEqual(calls.count("exec xe-stop"), stops, calls)
        last_stop = len(calls) - 1 - calls[::-1].index("exec xe-stop")
        self.assertGreater(last_stop, calls.index("exec xe-start"))
        if rm:
            self.assertEqual(calls[-1], "rm", calls)
            self.assertLess(last_stop, calls.index("rm"))
        else:
            self.assertNotIn("rm", calls)

    def test_normal_run_stops_once_before_export_and_aggregates(self):
        r = self.run_script()
        c = self.calls()
        # The fake collector sends no calls, so strict aggregate reports INCOMPLETE (exit 4).
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assert_stop_after_start_then_rm(c, stops=1)
        self.assertLess(c.index("exec xe-stop"), c.index("exec xe-export"))
        self.assertLess(c.index("exec xe-export"), c.index("aggregate"))
        self.assertEqual(c.count("collector"), 2)
        self.assertIn("ok: xe-stop.sql", self.meta())
        self.assertNotIn("capture stopped on exit", self.meta())

    def test_failed_xe_start_still_runs_stop(self):
        r = self.run_script(FAKE_FAIL="xe-start")
        c = self.calls()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assert_stop_after_start_then_rm(c)
        self.assertNotIn("collector", c)
        self.assertIn("capture stopped on exit", self.meta())

    def test_failure_before_start_does_not_run_stop(self):
        r = self.run_script(FAKE_FAIL="seed")
        c = self.calls()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("exec xe-start", c)
        self.assertNotIn("exec xe-stop", c)
        self.assertEqual(c[-1], "rm")

    def test_failed_stop_on_normal_path_is_retried_on_exit_and_incomplete(self):
        r = self.run_script(FAKE_FAIL="xe-stop")
        c = self.calls()
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assert_stop_after_start_then_rm(c, stops=2)
        self.assertIn("xe-stop.sql failed on exit", self.meta())
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertIn("xe-stop.sql failed", f.read())

    def test_keep_still_stops_capture_and_container_but_keeps_it(self):
        r = self.run_script(KEEP="1", FAKE_FAIL="xe-start")
        c = self.calls()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assert_stop_after_start_then_rm(c, rm=False)
        self.assertEqual(c[-1], "stop", c)  # docker stop ends any SQL still running in it
        self.assertIn("container stopped and kept", self.meta())

    def pid_alive(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        try:  # a zombie is dead for our purpose
            with open(f"/proc/{pid}/stat") as f:
                return f.read().split(")")[-1].split()[0] != "Z"
        except OSError:
            return True

    def test_blocked_workload_pass_client_is_killed_on_normal_exit(self):
        # One pass succeeds, the next blocks: the driver must kill that docker exec client too.
        r = self.run_script(FAKE_WL_BLOCK="1", PAUSE="1")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        with open(os.path.join(self.d, "mark.wlpid")) as f:
            pid = int(f.read())
        time.sleep(0.2)
        self.assertFalse(self.pid_alive(pid), "blocked workload client still running after driver exit")
        self.assertIn("1 ok, 0 failed passes, 0 sessions left", self.meta())

    def test_blocked_workload_pass_client_is_killed_on_interrupt_with_keep(self):
        p = subprocess.Popen(["bash", SCRIPT, "test-x", self.out],
                             env=self.env(FAKE_WL_BLOCK="1", FAKE_COLLECTOR="hang", KEEP="1"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        wlpid = os.path.join(self.d, "mark.wlpid")
        deadline = time.time() + 30
        while not (os.path.exists(wlpid) and os.path.exists(os.path.join(self.d, "mark"))) \
                and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(wlpid), "workload never blocked")
        with open(wlpid) as f:
            pid = int(f.read())
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=30)
        self.assertEqual(p.returncode, 143)
        time.sleep(0.2)
        self.assertFalse(self.pid_alive(pid), "blocked workload client still running after TERM")
        c = self.calls()
        self.assert_stop_after_start_then_rm(c, rm=False)
        self.assertEqual(c[-1], "stop", c)

    def test_term_ignoring_workload_client_is_not_orphaned(self):
        # 11-29 review: the loop KILLed the client's timeout monitor (3 s) before its own
        # 5 s kill-after, orphaning a client that ignores TERM. Normal exit and TERM+KEEP.
        for label in ("normal", "term-keep"):
            with self.subTest(label=label):
                import shutil
                for path in (self.out, self.log, os.path.join(self.d, "mark.wl"),
                             os.path.join(self.d, "mark.wlpid"), os.path.join(self.d, "mark")):
                    if os.path.isdir(path):
                        shutil.rmtree(path)
                    elif os.path.exists(path):
                        os.remove(path)
                kw = dict(FAKE_WL_BLOCK="1", FAKE_WL_IGNORE_TERM="1", PAUSE="1")
                if label == "normal":
                    r = subprocess.run(["bash", SCRIPT, "test-x", self.out], env=self.env(**kw),
                                       capture_output=True, text=True, timeout=90)
                    self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
                else:
                    p = subprocess.Popen(["bash", SCRIPT, "test-x", self.out],
                                         env=self.env(FAKE_COLLECTOR="hang", KEEP="1", **kw),
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    wlpid = os.path.join(self.d, "mark.wlpid")
                    deadline = time.time() + 30
                    while not (os.path.exists(wlpid) and os.path.exists(os.path.join(self.d, "mark"))) \
                            and time.time() < deadline and p.poll() is None:
                        time.sleep(0.05)
                    p.send_signal(signal.SIGTERM)
                    p.communicate(timeout=60)
                    self.assertEqual(p.returncode, 143)
                with open(os.path.join(self.d, "mark.wlpid")) as f:
                    pid = int(f.read())
                time.sleep(0.3)
                alive = self.pid_alive(pid)
                if alive:
                    os.kill(pid, signal.SIGKILL)
                self.assertFalse(alive, f"TERM-ignoring workload client orphaned ({label})")

    def test_outer_kill_waits_outlast_inner_kill_after(self):
        import re
        with open(SCRIPT) as f:
            code = f.read()
        inner = max(int(k) for k in re.findall(r"timeout -k (\d+) ", code))
        wl = re.search(r"wl_term\(\) \{.*?seq 1 (\d+)\); do .*?sleep 0\.1", code, re.S)
        kj = re.search(r"kill_jobs\(\) \{.*?seq 1 (\d+)\); do .*?sleep 0\.1", code, re.S)
        assert wl is not None and kj is not None, "kill loops not found"
        self.assertGreater(int(wl.group(1)) / 10, inner)
        self.assertGreater(int(kj.group(1)) / 10, int(wl.group(1)) / 10)

    def test_no_wait_without_pids(self):
        # bash 5.3.9 can loop forever in a trap on a bare "wait" ("pid N is not a child of
        # this shell"), which hung the driver at random under load. Every wait names a pid.
        import re
        with open(SCRIPT) as f:
            lines = [re.sub(r"(^|\s)#.*", "", ln) for ln in f.read().splitlines()]
        # What follows each "wait" command, so 'wait "$p"; wait' is caught too.
        args = [(a, ln) for ln in lines for a in re.findall(r"(?:^|[\s;&|({])wait(?![\w-])([^;&|)}]*)", ln)]
        self.assertGreaterEqual(len(args), 6, args)
        for a, ln in args:
            self.assertRegex(a, r"^ \"?\$\w+", ln)

    def test_workload_sessions_left_open_make_result_incomplete(self):
        r = self.run_script(FAKE_SESSIONS_LEFT="2", WL_WAIT="2")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn(self.calls().count("exec sessions"), (2, 3, 4))
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertIn("background workload sessions still open after 2 s: 2", f.read())

    def test_hung_session_poll_is_bounded_and_never_reads_as_zero(self):
        t0 = time.time()
        r = self.run_script(FAKE_SESSIONS_HANG="1", WL_WAIT="1")
        self.assertLess(time.time() - t0, 30, "hung sessions poll was not bounded")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("unknown sessions left", self.meta())
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertIn("background workload sessions still open after 1 s: unknown", f.read())

    def test_hung_container_teardown_is_bounded_and_keeps_exit_code(self):
        for keep, word in (("0", "rm"), ("1", "stop")):
            with self.subTest(keep=keep):
                if os.path.exists(self.out):
                    import shutil
                    shutil.rmtree(self.out)
                t0 = time.time()
                r = self.run_script(FAKE_FAIL="xe-start", FAKE_TEARDOWN_HANG="1", CLEAN_TIMEOUT="1", KEEP=keep)
                self.assertLess(time.time() - t0, 20, "hung docker teardown was not bounded")
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn(f"WARNING: docker {word} failed", self.meta())

    def test_term_between_workload_fork_and_pid_assignment_still_kills_client(self):
        # A DEBUG hook (via BASH_ENV) sends TERM to the loop subshell right before c=$! on
        # the 2nd pass, i.e. after the client is forked but before its pid is recorded.
        hook = os.path.join(self.d, "bash-env")
        with open(hook, "w") as f:
            f.write('set -T\n'
                    'review_debug() {\n'
                    '  if [[ "$BASH_COMMAND" == \'c=$!\' ]]; then\n'
                    '    review_n=$(( ${review_n:-0} + 1 ))\n'
                    '    if [[ "$review_n" == 2 ]]; then printf "%s\\n" "$!" > "$RACE_PID"; kill -TERM "$BASHPID"; fi\n'
                    '  fi\n'
                    '}\n'
                    'trap review_debug DEBUG\n')
        racepid = os.path.join(self.d, "racepid")
        r = self.run_script(FAKE_WL_BLOCK="1", PAUSE="1", RUNS="1", WL_WAIT="1", KEEP="1",
                            BASH_ENV=hook, RACE_PID=racepid)
        self.assertTrue(os.path.exists(racepid), r.stdout + r.stderr)
        with open(racepid) as f:
            pid = int(f.read())
        time.sleep(0.3)
        alive = self.pid_alive(pid)
        if alive:
            os.kill(pid, signal.SIGKILL)
        self.assertFalse(alive, "client forked before c=$! survived the loop's TERM")

    def test_second_signal_during_exit_stop_does_not_cut_it_short(self):
        # TERM during the collector enters cleanup; while xe-stop is running (delayed),
        # TERM again to the whole process group. The stop must still finish and be logged.
        p = subprocess.Popen(["bash", SCRIPT, "test-x", self.out],
                             env=self.env(FAKE_COLLECTOR="hang", FAKE_STOP_DELAY="1.5"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        mark = os.path.join(self.d, "mark")
        deadline = time.time() + 30
        while not os.path.exists(mark) and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(mark), "collector never started")
        p.send_signal(signal.SIGTERM)
        deadline = time.time() + 30
        while not os.path.exists(mark + ".stop") and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(mark + ".stop"), "exit stop never started")
        os.killpg(p.pid, signal.SIGTERM)
        os.killpg(p.pid, signal.SIGINT)
        p.communicate(timeout=30)
        self.assertEqual(p.returncode, 143)
        self.assertIn("capture stopped on exit", self.meta())
        self.assertEqual(self.calls()[-1], "rm")

    def test_interrupt_during_collector_stops_capture_and_removes(self):
        p = subprocess.Popen(["bash", SCRIPT, "test-x", self.out], env=self.env(FAKE_COLLECTOR="hang"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        mark = os.path.join(self.d, "mark")
        deadline = time.time() + 30
        while not os.path.exists(mark) and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(mark), "collector never started")
        t0 = time.time()
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=30)
        self.assertLess(time.time() - t0, 20, "TERM waited for the collector to finish")
        self.assertEqual(p.returncode, 143)
        c = self.calls()
        self.assert_stop_after_start_then_rm(c)
        self.assertNotIn("exec xe-export", c)
        self.assertIn("interrupted (TERM)", self.meta())
        self.assertIn("capture stopped on exit", self.meta())

    def wait_for_pid(self, path, p, secs=30):
        deadline = time.time() + secs
        while not os.path.exists(path) and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(path), f"{os.path.basename(path)} never appeared")
        time.sleep(0.1)  # the pid is written before the file is closed
        with open(path) as f:
            return int(f.read())

    def test_term_kills_hung_docker_client_of_the_real_collector(self):
        # 11-29 pre-publish review: cleanup killed the Python collector but not its docker
        # exec child (sqlhc/runner.py subprocess.run); with Python dead, that child's 120 s
        # timeout is gone too. The REAL collector runs here; its first docker exec hangs.
        for ignore in ("", "1"):
            with self.subTest(client_ignores_term=bool(ignore)):
                import shutil
                for path in (self.out, self.log, os.path.join(self.d, "mark.hang")):
                    if os.path.isdir(path):
                        shutil.rmtree(path)
                    elif os.path.exists(path):
                        os.remove(path)
                p = subprocess.Popen(["bash", SCRIPT, "test-x", self.out],
                                     env=self.env(FAKE_COLLECTOR="real", FAKE_HANG_KIND="collector",
                                                  FAKE_HANG_IGNORE_TERM=ignore),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                pid = self.wait_for_pid(os.path.join(self.d, "mark.hang"), p)
                self.assertTrue(self.pid_alive(pid))
                p.send_signal(signal.SIGTERM)
                p.communicate(timeout=60)
                self.assertEqual(p.returncode, 143)
                time.sleep(0.3)
                alive = self.pid_alive(pid)
                if alive:
                    os.kill(pid, signal.SIGKILL)
                self.assertFalse(alive, "real collector's hung docker client survived the driver")
                c = self.calls()
                self.assertIn("exec collector", c)
                self.assert_stop_after_start_then_rm(c)

    def test_child_left_by_an_exited_collector_is_ended(self):
        # The collector exits normally but leaves a child in its process group behind.
        r = self.run_script(FAKE_COLLECTOR="orphan", RUNS="1")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        with open(os.path.join(self.d, "mark.orphan")) as f:
            pid = int(f.read())
        time.sleep(0.2)
        alive = self.pid_alive(pid)
        if alive:
            os.kill(pid, signal.SIGKILL)
        self.assertFalse(alive, "child left by the collector survived the driver")

    def test_term_before_col_pid_after_collector_exited_still_ends_its_group(self):
        # 11-29 review: TERM lands between the collector's fork and COL_PID=$!, after the
        # collector already exited (no longer in jobs -pr) but left a child in its group.
        hook = os.path.join(self.d, "bash-env-exited")
        with open(hook, "w") as f:
            f.write('race_debug() {\n'
                    '  if [[ "$BASH_COMMAND" == \'COL_PID=$!\' && "$BASHPID" == "$$" && -z "${race_done:-}" ]]; then\n'
                    '    race_done=1; race_col=$!\n'
                    '    while kill -0 "$race_col" 2>/dev/null; do sleep .01; done\n'
                    '    kill -TERM "$$"\n'
                    '  fi\n'
                    '}\n'
                    'trap race_debug DEBUG\n')
        r = self.run_script(FAKE_COLLECTOR="orphan", RUNS="1", BASH_ENV=hook)
        self.assertEqual(r.returncode, 143, r.stdout + r.stderr)
        with open(os.path.join(self.d, "mark.orphan")) as f:
            pid = int(f.read())
        time.sleep(0.3)
        alive = self.pid_alive(pid)
        if alive:
            os.kill(pid, signal.SIGKILL)
        self.assertFalse(alive, "child of an exited collector survived a TERM before COL_PID=$!")
        self.assert_stop_after_start_then_rm(self.calls())

    def test_collector_starts_in_its_own_process_group(self):
        with open(SCRIPT) as f:
            code = f.read()
        self.assertRegex(code, r"exec setsid \"\$PY\" lab/load/measure_collector\.py")
        self.assertIn('kill -TERM -- "-$g"', code)
        self.assertIn('kill -KILL -- "-$g"', code)

    def test_existing_container_is_refused_and_not_touched(self):
        r = self.run_script(FAKE_INSPECT_RC="0")
        c = self.calls()
        self.assertEqual(r.returncode, 2)
        self.assertIn("already exists", r.stdout)
        self.assertEqual(c, ["inspect-name"])

    def test_failed_docker_run_never_removes_by_name_and_never_pulls(self):
        r = self.run_script(FAKE_RUN_RC="125")
        with open(self.log) as f:
            raw = f.read().splitlines()
        self.assertEqual(r.returncode, 2)
        self.assertFalse(any(ln.startswith("rm") or ln.startswith("exec") for ln in raw), raw)
        runs = [ln for ln in raw if ln.startswith("create ")]
        self.assertEqual(len(runs), 1)
        self.assertIn("--pull=never", runs[0])
        self.assertFalse(any(ln.startswith("start") for ln in raw), raw)

    def test_created_container_that_fails_to_start_is_removed_by_id(self):
        r = self.run_script(FAKE_START_RC="1")
        with open(self.log) as f:
            raw = f.read().splitlines()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("docker start failed", self.meta())
        self.assertFalse(any(ln.startswith("exec") for ln in raw), raw)
        self.assertEqual(raw[-1].split(" ")[0], "rm", raw)
        self.assertIn("cid123", raw[-1])        # by id ...
        self.assertNotIn("test-x", raw[-1])     # ... never by name
        self.assertIn("container removed", self.meta())

    def test_expected_image_id_is_a_literal_prefix(self):
        import shutil
        cases = (  # (EXPECT_IMAGE_ID, image id docker reports, accepted?)
            ("abc", "sha256:abc123", True),
            ("abc123", "sha256:abc123", True),
            ("sha256:abc1", "sha256:abc123", True),
            ("def", "sha256:abc123", False),        # 11-29 Warden: a wrong prefix was accepted
            ("abc1234", "sha256:abc123", False),    # longer than the real id
            ("bc12", "sha256:abc123", False),       # not at the start
            ("abc", "", False),                     # inspect gave nothing
        )
        for want, have, ok in cases:
            with self.subTest(want=want, have=have):
                if os.path.exists(self.out):
                    shutil.rmtree(self.out)
                if os.path.exists(self.log):
                    os.remove(self.log)
                r = self.run_script(EXPECT_IMAGE_ID=want, FAKE_IMAGE_ID=have, FAKE_FAIL="seed")
                c = self.calls()
                if ok:
                    self.assertEqual(r.returncode, 3, r.stdout)   # went on to the (failing) seed
                    self.assertIn("start", c)
                else:
                    self.assertEqual(r.returncode, 2, r.stdout)
                    self.assertIn("is not the expected", self.meta())
                    self.assertNotIn("start", c)
                    self.assertNotIn("exec seed", c)
                self.assertEqual(c[-1], "rm", c)
        for bad in ("a*", "ABC", "ab c", "../x", "[a]", "sha256:", "sha256:sha256:"):
            with self.subTest(bad=bad):
                if os.path.exists(self.out):
                    shutil.rmtree(self.out)
                if os.path.exists(self.log):
                    os.remove(self.log)
                r = self.run_script(EXPECT_IMAGE_ID=bad)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn("EXPECT_IMAGE_ID must be", r.stdout)
                self.assertEqual(self.calls(), [])

    def test_create_that_printed_an_id_then_failed_or_hung_is_removed_by_that_id(self):
        import shutil
        for label, kw in (("fails", {"FAKE_RUN_RC": "1", "FAKE_CREATE_PRINTS": "cid999"}),
                          ("hangs", {"FAKE_CREATE_HANG": "1", "FAKE_CREATE_PRINTS": "cid999",
                                     "STEP_TIMEOUT": "1"})):
            with self.subTest(label=label):
                if os.path.exists(self.out):
                    shutil.rmtree(self.out)
                if os.path.exists(self.log):
                    os.remove(self.log)
                t0 = time.time()
                r = self.run_script(**kw)
                self.assertLess(time.time() - t0, 30)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                with open(self.log) as f:
                    raw = f.read().splitlines()
                self.assertEqual(raw[-1], "rm -f cid999", raw)
                self.assertFalse(any(ln.startswith(("start", "exec")) for ln in raw), raw)
        # a create that printed junk (not one plain token) never feeds rm
        if os.path.exists(self.out):
            shutil.rmtree(self.out)
        os.remove(self.log)
        r = self.run_script(FAKE_RUN_RC="1", FAKE_CREATE_PRINTS="x y;z")
        self.assertEqual(r.returncode, 2)
        with open(self.log) as f:
            self.assertFalse(any(ln.startswith("rm") for ln in f.read().splitlines()))

    def test_hung_name_inspect_is_bounded_and_refused(self):
        t0 = time.time()
        r = self.run_script(FAKE_INSPECT_HANG="1", CLEAN_TIMEOUT="1")
        self.assertLess(time.time() - t0, 20, "hung name inspect was not bounded")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("docker inspect timed out", r.stdout)
        self.assertEqual(self.calls(), ["inspect-name"])

    def test_every_docker_call_is_bounded_by_timeout(self):
        # Each line that runs $DOCKER must run it under timeout (a bash trap waits for a
        # foreground command, so one unbounded call can hold INT/TERM and the capture stop).
        with open(SCRIPT) as f:
            lines = [ln.split("#")[0] for ln in f.read().splitlines()]
        uses = [ln for ln in lines if "$DOCKER " in ln and not ln.lstrip().startswith("DOCKER=")]
        self.assertGreaterEqual(len(uses), 12, uses)
        for ln in uses:
            self.assertRegex(ln, r"timeout -k \d+ (\d+|\"\$[A-Z_]+\") \$DOCKER ", ln)

    def wait_for(self, path, p, secs=30):
        deadline = time.time() + secs
        while not os.path.exists(path) and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        return os.path.exists(path)

    def test_term_while_xe_start_client_hangs_still_stops_capture(self):
        # 11-29 pre-publish: a hung setup client deferred INT/TERM, so cleanup never ran.
        p = subprocess.Popen(["bash", SCRIPT, "test-x", self.out], env=self.env(FAKE_HANG_KIND="xe-start"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        hang = os.path.join(self.d, "mark.hang")
        self.assertTrue(self.wait_for(hang, p), "xe-start never hung")
        with open(hang) as f:
            client = int(f.read())
        t0 = time.time()
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=30)
        self.assertLess(time.time() - t0, 20, "TERM waited for the hung client")
        self.assertEqual(p.returncode, 143)
        self.assert_stop_after_start_then_rm(self.calls())
        self.assertIn("capture stopped on exit", self.meta())
        time.sleep(0.2)
        alive = self.pid_alive(client)
        if alive:
            os.kill(client, signal.SIGKILL)
        self.assertFalse(alive, "hung xe-start client outlived the driver")

    def test_hung_setup_client_is_bounded_without_a_signal(self):
        t0 = time.time()
        r = self.run_script(FAKE_HANG_KIND="xe-start", STEP_TIMEOUT="1")
        self.assertLess(time.time() - t0, 30, "hung xe-start was not bounded")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertRegex(self.meta(), r"failed at xe-start.sql \(exit (124|137)")
        self.assert_stop_after_start_then_rm(self.calls())

    def test_refuses_bad_step_timeout(self):
        for bad in ("0", "00", "05", "x", "-1", "1.5"):
            with self.subTest(bad=bad):
                r = self.run_script(STEP_TIMEOUT=bad)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn("refusing: STEP_TIMEOUT must be a positive whole number", r.stdout)
        self.assertEqual(self.calls(), [])

    def race_hook(self, assign):
        # Via BASH_ENV: a DEBUG hook TERMs the driver itself right before `assign` runs, i.e.
        # after the background job is forked but before its pid is stored.
        hook = os.path.join(self.d, "bash-env")
        with open(hook, "w") as f:
            f.write('race_debug() {\n'
                    f'  if [[ "$BASH_COMMAND" == \'{assign}\' && "$BASHPID" == "$$" && -z "${{race_done:-}}" ]]; then\n'
                    '    race_done=1; printf "%s\\n" "$!" > "$RACE_PID"; kill -TERM "$$"\n'
                    '  fi\n'
                    '}\n'
                    'trap race_debug DEBUG\n')
        return hook

    def test_term_between_background_launch_and_pid_assignment_kills_child(self):
        for assign, extra in (("WL_PID=$!", {}), ("COL_PID=$!", {"FAKE_COLLECTOR": "hang"})):
            with self.subTest(assign=assign):
                import shutil
                for path in (self.out, os.path.join(self.d, "racepid"), self.log, os.path.join(self.d, "mark.wl")):
                    if os.path.isdir(path):
                        shutil.rmtree(path)
                    elif os.path.exists(path):
                        os.remove(path)
                racepid = os.path.join(self.d, "racepid")
                t0 = time.time()
                r = self.run_script(BASH_ENV=self.race_hook(assign), RACE_PID=racepid, **extra)
                self.assertLess(time.time() - t0, 30)
                self.assertEqual(r.returncode, 143, r.stdout + r.stderr)
                self.assertTrue(os.path.exists(racepid), "hook never fired")
                with open(racepid) as f:
                    pid = int(f.read())
                time.sleep(0.3)
                alive = self.pid_alive(pid)
                if alive:
                    os.kill(pid, signal.SIGKILL)
                self.assertFalse(alive, f"child launched before {assign} survived the driver")
                # and nothing keeps running the workload after exit
                wl = os.path.join(self.d, "mark.wl")
                n0 = os.path.getsize(wl) if os.path.exists(wl) else 0
                time.sleep(0.6)
                n1 = os.path.getsize(wl) if os.path.exists(wl) else 0
                self.assertEqual(n0, n1, "workload passes continued after driver exit")
                self.assert_stop_after_start_then_rm(self.calls())

    def test_refuses_existing_out_dir_and_bad_runs(self):
        os.mkdir(self.out)
        r = self.run_script()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.calls(), [])
        os.rmdir(self.out)
        for bad in ("0", "00", "000", "01", "x", "-1", "2.5", "1 2"):  # empty RUNS means the default, 3
            r = self.run_script(RUNS=bad)
            self.assertEqual(r.returncode, 2, bad)
        self.assertEqual(self.calls(), [])

    def test_refuses_zero_or_leading_zero_timeouts(self):
        # timeout(1) reads 0 and 00 as "no limit", so they must never pass as positive.
        for var in ("WL_WAIT", "CLEAN_TIMEOUT"):
            for bad in ("0", "00", "000", "05", "x", "-1", "1.5"):
                with self.subTest(var=var, bad=bad):
                    r = self.run_script(**{var: bad})
                    self.assertEqual(r.returncode, 2, (var, bad, r.stdout))
                    self.assertIn(f"refusing: {var} must be a positive whole number", r.stdout)
                    self.assertFalse(os.path.exists(self.out), (var, bad))
        self.assertEqual(self.calls(), [])

    def test_hung_xe_export_is_bounded_and_incomplete(self):
        t0 = time.time()
        r = self.run_script(FAKE_EXPORT_HANG="1", CLEAN_TIMEOUT="1")
        self.assertLess(time.time() - t0, 30, "hung xe export was not bounded")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        c = self.calls()
        self.assertIn("exec xe-export", c)
        self.assertLess(c.index("exec xe-stop"), c.index("exec xe-export"))
        self.assertEqual(c[-1], "rm", c)
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertRegex(f.read(), r"xe export exit (124|137)")

    def test_script_text_rules(self):
        import re
        with open(SCRIPT) as f:
            code = f.read()
        lines = [ln.split("#")[0] for ln in code.splitlines()]
        # Live run 11-23: sqlcmd rejects -h with -y 0, and -W with -y.
        for ln in lines:
            self.assertNotRegex(ln, r"\s-y\s*\d")
        # Live run 11-23: Msg 257, CONCAT of raw SERVERPROPERTY (sql_variant) fails.
        for m in re.finditer(r"SERVERPROPERTY\('[A-Za-z]+'\)", code):
            self.assertRegex(code[max(0, m.start() - 6):m.start()], r"CAST\($")
        # Passwords never on argv: only -e NAME (copied from the environment).
        self.assertNotRegex(code, r"-e (MSSQL_SA_PASSWORD|SQLCMDPASSWORD|HC_PW)=")
        self.assertNotRegex(code, r"-P\s")


class TempdbPassDriverTests(RunLoadDriverTests):
    """The tempdb pass runs only after the capture is stopped and exported, and its
    readings reach aggregate.py; a failed stop skips it (EXECUTE AS hc_reader batches
    would otherwise be captured as hc_reader events)."""

    def test_pass_runs_after_stop_and_export_and_feeds_aggregate(self):
        r = self.run_script(FAKE_COLLECTOR="checks", RUNS="1")
        c = self.calls()
        self.assertIn("exec tempdb", c, r.stdout + r.stderr)
        self.assertLess(c.index("exec xe-stop"), c.index("exec tempdb"))
        self.assertLess(c.index("exec xe-export"), c.index("exec tempdb"))
        with open(self.log) as f:
            self.assertIn("aggregate tempdb", f.read().splitlines())
        self.assertIn("ok: tempdb pass", self.meta())
        with open(os.path.join(self.out, "tempdb.json")) as f:
            t = __import__("json").load(f)
        self.assertEqual(len(t), 2)
        self.assertEqual(t[0]["check"], "P01")
        self.assertEqual([x["db"] for x in t], ["master", "master"])
        self.assertEqual(t[0]["tempdb_kb"], (1 + 2) * 8)  # fake counters rise by 1 user + 2 internal pages
        self.assertEqual(r.returncode, 4)  # the fake XE export has no events, so still INCOMPLETE

    def test_failed_stop_skips_tempdb_pass(self):
        r = self.run_script(FAKE_COLLECTOR="checks", RUNS="1", FAKE_FAIL="xe-stop")
        c = self.calls()
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertNotIn("exec tempdb", c)
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertIn("tempdb pass skipped: capture not stopped", f.read())

    def test_failed_tempdb_exec_is_a_harness_failure(self):
        r = self.run_script(FAKE_COLLECTOR="checks", RUNS="1", FAKE_FAIL="tempdb")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, "tempdb.json")))
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertIn("tempdb pass exit 1", f.read())

    def test_collector_exit_5_or_6_is_recorded_and_gives_driver_exit_4(self):
        # README "Exit codes": measure_collector.py exit 5 (check errors) or 6 (skipped
        # databases) is recorded as "collector run N exit 5|6" and the driver ends with 4.
        for rc in (5, 6):
            with self.subTest(rc=rc):
                import shutil
                shutil.rmtree(self.out, ignore_errors=True)
                r = self.run_script(FAKE_COLLECTOR=f"rc{rc}", RUNS="1")
                self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
                with open(os.path.join(self.out, "SUMMARY.md")) as f:
                    self.assertIn(f"collector run 1 exit {rc}", f.read())
                self.assertIn("RESULT: INCOMPLETE", self.meta())

    def test_collector_exit_0_records_no_collector_failure(self):
        r = self.run_script(FAKE_COLLECTOR="checks", RUNS="1")
        with open(os.path.join(self.out, "SUMMARY.md")) as f:
            self.assertNotIn("collector run 1 exit", f.read(), r.stdout + r.stderr)


# Only the new tests run in TempdbPassDriverTests, not the inherited ones a second time.
for _n in [n for n in dir(RunLoadDriverTests) if n.startswith("test_")]:
    setattr(TempdbPassDriverTests, _n, None)


if __name__ == "__main__":
    unittest.main()
