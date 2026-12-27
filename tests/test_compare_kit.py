"""Offline tests: results.json says which kit made it, and compare warns when the kits differ."""
import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import sqlhc  # noqa: E402
from sqlhc import runner  # noqa: E402
from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from sqlhc.compare import CompareError, compare, load, main, render_markdown  # noqa: E402
from test_compare_evidence import AFTER, KIT, result  # noqa: E402


class KitStampTests(unittest.TestCase):
    def test_collect_records_version_and_checks_hash(self):
        stamp = runner.kit_stamp()
        self.assertEqual(stamp["version"], sqlhc.__version__)
        self.assertRegex(stamp["checks_sha256"], r"\A[0-9a-f]{64}\Z")

        class Conn:
            def query(self, sql, db="master"):
                ncols = {runner.PRIV_PROBE["sql"]: runner.PRIV_PROBE["cols"],
                         runner.DB_PRIV_PROBE["sql"]: runner.DB_PRIV_PROBE["cols"]}.get(sql)
                return 0, (runner.SEP.join("0" for _ in ncols) + "\n") if ncols else "", ""
        data = runner.collect(Conn())
        self.assertEqual(data["kit"], stamp)
        # The same moment on two clocks: local for the report, UTC so that compare can subtract two runs.
        utc = datetime.datetime.fromisoformat(data["started_utc"])
        self.assertEqual(utc.utcoffset(), datetime.timedelta(0))
        local = datetime.datetime.fromisoformat(data["started"]).astimezone()
        self.assertLess(abs((utc - local).total_seconds()), 5)

    def test_hash_follows_what_a_check_reads_not_its_prose(self):
        base = runner.kit_stamp()["checks_sha256"]
        chk = SERVER_CHECKS[7]
        for key, value in (("sql", chk["sql"] + " "), ("cols", chk["cols"] + ["x"]),
                           ("unjudged", {"col": "login", "value": "?", "error": "e"})):
            with self.subTest(key=key), mock.patch.dict(chk, {key: value}):
                self.assertNotEqual(runner.kit_stamp()["checks_sha256"], base)
        for key in ("title", "area", "fix", "severity"):
            with self.subTest(key=key), mock.patch.dict(chk, {key: "other"}):
                self.assertEqual(runner.kit_stamp()["checks_sha256"], base)
        extra = {"id": "S99", "sql": "SELECT 1", "cols": ["a"]}
        with mock.patch.object(runner, "SERVER_CHECKS", SERVER_CHECKS + [extra]):
            self.assertNotEqual(runner.kit_stamp()["checks_sha256"], base)
        with mock.patch.object(runner, "SERVER_CHECKS", SERVER_CHECKS[::-1]):
            self.assertEqual(runner.kit_stamp()["checks_sha256"], base)

    def test_same_kit_no_warning(self):
        diff = compare(result(), result(started=AFTER))
        self.assertEqual(diff["warnings"], [])
        self.assertNotIn("WARNING", render_markdown(diff))

    def test_different_or_missing_kit_warns(self):
        newer = dict(KIT, version="0.2.0")
        other = dict(KIT, checks_sha256="b" * 64)
        for b, a, want in ((KIT, newer, "different kits"), (KIT, other, "different kits"),
                           (None, KIT, "before file does not say"), (KIT, None, "after file does not say"),
                           (None, None, "before file and the after file do not say")):
            with self.subTest(b=b, a=a):
                diff = compare(result(kit=b), result(kit=a, started=AFTER))
                self.assertEqual(len(diff["warnings"]), 1)
                self.assertIn(want, diff["warnings"][0])
                self.assertIn("- WARNING: ", render_markdown(diff))
                self.assertEqual((diff["before"]["kit"], diff["after"]["kit"]), (b, a))

    def _write(self, data):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        self.addCleanup(os.remove, path)
        return path

    def test_old_file_loads_and_bad_stamp_is_refused(self):
        load(self._write(result(kit=None)), "x")
        load(self._write(result(kit=dict(KIT, later_field=1))), "x")
        for bad in (None, 1, "x", [], {}, {"version": "1"}, dict(KIT, version=2), dict(KIT, version="1\x1b[2J"),
                    dict(KIT, version=""), dict(KIT, checks_sha256="zz")):
            data = result()
            data["kit"] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(CompareError, "malformed kit entry"):
                load(self._write(data), "x")

    def test_cli_prints_the_warning(self):
        b, a = self._write(result(kit=None)), self._write(result(started=AFTER))
        with tempfile.TemporaryDirectory() as out, contextlib.redirect_stderr(io.StringIO()) as err, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([b, a, "--out", os.path.join(out, "c")]), 0)
        self.assertIn("warning: the before file does not say", err.getvalue())


if __name__ == "__main__":
    unittest.main()
