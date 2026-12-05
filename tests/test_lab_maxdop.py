"""Offline tests for lab/assert-maxdop.py (the S37 lab proof gate) and its run-lab.sh wiring."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
_spec = importlib.util.spec_from_file_location("assert_maxdop", os.path.join(ROOT, "lab", "assert-maxdop.py"))
assert _spec is not None and _spec.loader is not None
amd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(amd)

import test_s37_maxdop as s37  # noqa: E402

SCRIPT = os.path.join(ROOT, "lab", "assert-maxdop.py")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def as_text(rows):
    # The runner stores every value as text, as sqlcmd prints it.
    return [["NULL" if v is None else str(v) for v in r] for r in rows]


def seen(major, maxdop, per_node):
    return f"{major}|{maxdop}|" + ",".join(str(n) for n in per_node)


class AssertMaxdopTests(unittest.TestCase):
    def run_on(self, s37_result, sa_seen="16|0|4", raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s37_result is None else {"S37": s37_result}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = amd.main(p, sa_seen)
        return rc, buf.getvalue()

    def real(self, maxdop, per_node, major=16):
        # The rows the shipped S37 SQL itself returns offline for that layout.
        nodes = [(i, "ONLINE", n) for i, n in enumerate(per_node)] + [s37.DAC]
        return {"rows": as_text(s37.run(maxdop, nodes, major=major))}

    def test_prediction_matches_shipped_query_on_many_layouts(self):
        # The assert's own copy of Microsoft's table must agree with the shipped SQL, so a
        # live pass is a real cross-check and not two copies of one bug.
        layouts = [[2], [4], [8], [12], [16], [64], [8, 8], [16, 16], [20, 20], [24, 18],
                   [8, 16], [16, 17], [40, 40], [64, 64], [32, 32, 32, 32]]
        for major in (11, 12, 13, 16):
            for per in layouts:
                for maxdop in (0, 1, 4, 8, 9, 12, 16, 17, 64, 200):
                    result = self.real(maxdop, per, major)
                    rc, out = self.run_on(result, seen(major, maxdop, per))
                    self.assertEqual(rc, 0, (major, per, maxdop, result, out))
                    self.assertIn("proof:", out)
                    self.assertIn("offline only", out)

    def test_typical_lab_container_no_row(self):
        rc, out = self.run_on(self.real(0, [4]), "16|0|4")
        self.assertEqual(rc, 0, out)
        self.assertIn("no row", out)

    def test_row_matches_when_above_guidance(self):
        rc, out = self.run_on(self.real(0, [16]), "16|0|16")
        self.assertEqual(rc, 0, out)
        self.assertIn("one row", out)
        self.assertIn("recommended 8", out)

    def test_mismatch_fails(self):
        cases = [
            ({"rows": []}, "16|0|16"),                     # finding missing
            (self.real(0, [16]), "16|0|4"),               # finding although within guidance
            (self.real(0, [16]), "16|8|16"),               # different MAXDOP
            (self.real(12, [24, 18]), "16|12|24,24"),      # different layout
            (self.real(12, [12, 12], major=12), "16|12|12,12"),  # other major -> other table
            ({"rows": [s37.run(0, [(0, "ONLINE", 16)])[0]]}, "16|0|16"),  # not text
        ]
        for result, sa in cases:
            rc, out = self.run_on(result, sa)
            self.assertEqual(rc, 1, (result, sa, out))
            self.assertTrue(out.startswith("FAIL"), out)

    def test_two_rows_fail(self):
        row = self.real(0, [16])["rows"][0]
        rc, out = self.run_on({"rows": [row, row]}, "16|0|16")
        self.assertEqual(rc, 1)
        self.assertIn("exactly one row", out)

    def test_unknown_row_fails(self):
        nodes = [(0, "ONLINE", 4), s37.DAC]
        rows = as_text(s37.run(None, nodes, setting=False))
        rc, out = self.run_on({"rows": rows}, "16|0|4")
        self.assertEqual(rc, 1, out)

    def test_check_error_fails(self):
        rc, out = self.run_on({"error": "Invalid object name 'sys.dm_os_nodes'."})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_malformed_inputs_fail_cleanly(self):
        good = {"rows": []}
        cases = [
            (None, "16|0|4", None), (good, "16|0|0", None), (good, "16|0|4,0", None),
            (good, "16|0|", None), (good, "|0|4", None), (good, "16||4", None), (good, "16|0", None),
            (good, "16|0|4,", None), (good, "16|0|4|x", None), (good, "\u00b9\u2076|0|4", None),
            (good, "16|\u0661|4", None), (good, "1234|0|4", None), (good, "16|123456|4", None),
            (good, "16|0|12345", None), (good, "16|0|" + ",".join(["1"] * 65), None),
            (good, "16 |0|4", None), (good, "16|-1|4", None), (good, None, None), (good, 16, None),
            ({"rows": "x"}, "16|0|4", None), ({"rows": [["a", "b"]]}, "16|0|16", None),
            ({"rows": [["0"] * 7 + [3]]}, "16|0|16", None), ("x", "16|0|4", None),
            (None, "16|0|4", "not json"), (None, "16|0|4", "[]"), (None, "16|0|4", '{"results": []}'),
            (None, "16|0|4", '{"results": {"server": []}}'), (None, "16|0|4", "[" * 100000),
        ]
        for result, sa, raw in cases:
            rc, out = self.run_on(result, sa, raw)
            self.assertEqual(rc, 1, (result, sa, raw and raw[:20], out))
            self.assertEqual(len(out.strip().splitlines()), 1, out)
            self.assertTrue(out.startswith("FAIL:"), out)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"results": {"server": {"S37": {"rows": []}}, "db": {}}}, f)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p, "16|0|4"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 1)
            self.assertIn("FAIL", r.stdout)

    def test_run_lab_wires_proof_14(self):
        sh = read("lab", "run-lab.sh")
        self.assertIn('python3 "$HERE/assert-maxdop.py" "$OUT/results.json" "$MAXDOP"', sh)
        self.assertLess(sh.index("assert-ifi.py"), sh.index("assert-maxdop.py"))
        block = sh[sh.index("MAXDOP=$("):sh.index("assert-maxdop.py")]
        # Read as sa with -b, output stripped, refused unless it has the expected characters.
        self.assertIn("-U sa -C -b", block)
        self.assertIn('*[!0-9,\\|]*) echo "FAIL', block)
        # sa's node filter is the same as S37's: DAC, offline and zero-scheduler nodes left out.
        for part in ("FROM sys.configurations WHERE name = 'max degree of parallelism'",
                     "FROM sys.dm_os_nodes WHERE node_state_desc NOT LIKE '%DAC%'",
                     "node_state_desc NOT LIKE 'OFFLINE%'", "online_scheduler_count > 0",
                     "SERVERPROPERTY('ProductMajorVersion')"):
            self.assertIn(part, block)
        # Neither the driver nor any seed changes the server's MAXDOP.
        for name in ["run-lab.sh"] + sorted(n for n in os.listdir(os.path.join(ROOT, "lab"))
                                            if n.endswith(".sql")):
            text = read("lab", name).lower()
            self.assertNotIn("sp_configure 'max degree", text, name)
            self.assertNotIn("maxdop =", text, name)


if __name__ == "__main__":
    unittest.main()
