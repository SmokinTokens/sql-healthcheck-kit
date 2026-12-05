"""Offline tests for lab/assert-ctfp.py (the S40 lab proof gate) and its run-lab.sh wiring."""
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
_spec = importlib.util.spec_from_file_location("assert_ctfp", os.path.join(ROOT, "lab", "assert-ctfp.py"))
assert _spec is not None and _spec.loader is not None
act = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(act)

import test_s40_ctfp as s40  # noqa: E402

SCRIPT = os.path.join(ROOT, "lab", "assert-ctfp.py")
LAB_SEEN = "5|5|0|4|3"
LAB_ROW = ["5", "5", "0", "4", "default 5 in use"]


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class AssertCtfpTests(unittest.TestCase):
    def run_on(self, s40_result, seen, raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s40_result is None else {"S40": s40_result}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = act.main(p, seen)
        return rc, buf.getvalue()

    @staticmethod
    def state(ct=5, ct_cfg=None, maxdop=0, sched=4, edition=3, setting=True, md_setting=True):
        rows = {"rows": s40.run(ct, ct_cfg, maxdop, sched, edition, setting, md_setting)}
        cfg = ct if ct_cfg is None else ct_cfg
        seen = "|".join([str(ct) if setting else "NULL", str(cfg) if setting else "NULL",
                         str(maxdop) if md_setting else "NULL", str(sched),
                         "NULL" if edition is None else str(edition)])
        return rows, seen

    def test_every_branch_matches_the_real_query(self):
        cases = [dict(), dict(ct=50), dict(ct=0), dict(sched=1), dict(maxdop=1, sched=16),
                 dict(ct_cfg=50), dict(ct=50, ct_cfg=5), dict(setting=False), dict(sched=0),
                 dict(ct=50, sched=0), dict(md_setting=False), dict(edition=8), dict(edition=2),
                 dict(edition=5), dict(edition=None), dict(setting=False, edition=5),
                 dict(ct=5, ct_cfg=50, maxdop=1), dict(maxdop=8, sched=64)]
        for kw in cases:
            rows, seen = self.state(**kw)
            rc, out = self.run_on(rows, seen)
            self.assertEqual(rc, 0, (kw, seen, rows, out))
            self.assertIn("proof:", out)
            self.assertIn("offline only", out)

    def test_lab_default_branch_one_row(self):
        rc, out = self.run_on({"rows": [LAB_ROW]}, LAB_SEEN)
        self.assertEqual(rc, 0, out)
        self.assertIn("one row (cost threshold 5, default 5 in use)", out)

    def test_mismatches_fail(self):
        dflt, _ = self.state()
        cases = [
            (dflt, self.state(ct=50)[1]),
            ({"rows": []}, LAB_SEEN),
            (dflt, self.state(sched=1)[1]),
            (dflt, self.state(maxdop=1)[1]),
            (dflt, self.state(edition=5)[1]),
            ({"rows": []}, self.state(setting=False)[1]),
            (dflt, self.state(ct_cfg=50)[1]),
        ]
        for result, seen in cases:
            rc, out = self.run_on(result, seen)
            self.assertEqual(rc, 1, (result, seen, out))
            self.assertTrue(out.startswith("FAIL"), out)

    def test_each_corrupted_column_is_named(self):
        for i, col in enumerate(act.COLS):
            row = list(LAB_ROW)
            row[i] = row[i] + "x"
            rc, out = self.run_on({"rows": [row]}, LAB_SEEN)
            self.assertEqual(rc, 1, col)
            self.assertIn(col, out)

    def test_two_rows_fail(self):
        rc, out = self.run_on({"rows": [LAB_ROW, LAB_ROW]}, LAB_SEEN)
        self.assertEqual(rc, 1)
        self.assertIn("exactly one row", out)

    def test_check_error_fails(self):
        rc, out = self.run_on({"error": "VIEW SERVER STATE permission was denied"}, LAB_SEEN)
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_malformed_inputs_fail_cleanly(self):
        good = {"rows": [LAB_ROW]}
        cases = [
            (None, LAB_SEEN, None), (good, "5|5|0|4", None), (good, "5|5|0|4|3|x", None),
            (good, "5|5|0||3", None), (good, "5|5|0|NULL|3", None), (good, "\u00b9|5|0|4|3", None),
            (good, "123456|5|0|4|3", None), (good, "5|5|0|123456|3", None), (good, "5|5|0|4|1234", None),
            (good, "5 |5|0|4|3", None), (good, "null|5|0|4|3", None), (good, None, None),
            (good, "5|5|0|4|\u00b3", None), (good, "-5|5|0|4|3", None),
            ({"rows": "x"}, LAB_SEEN, None), ({"rows": [["a", "b", "c", "d"]]}, LAB_SEEN, None),
            ({"rows": [["5", "5", "0", 4, "default 5 in use"]]}, LAB_SEEN, None), ("x", LAB_SEEN, None),
            (None, LAB_SEEN, "not json"), (None, LAB_SEEN, "[]"), (None, LAB_SEEN, '{"results": []}'),
            (None, LAB_SEEN, '{"results": {"server": []}}'), (None, LAB_SEEN, "[" * 100000),
            (None, LAB_SEEN, '{"results": {"server": {"S40": {"rows": []}}}, "x": NaN}'),
            (None, LAB_SEEN, '{"results": {"server": {"S40": {"rows": []}}}, "x": Infinity}'),
        ]
        for result, seen, raw in cases:
            rc, out = self.run_on(result, seen, raw)
            self.assertEqual(rc, 1, (result, seen, raw and raw[:20], out))
            self.assertEqual(len(out.strip().splitlines()), 1, out)
            self.assertTrue(out.startswith("FAIL:"), out)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"results": {"server": {"S40": {"rows": [LAB_ROW]}}, "db": {}}}, f)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p, LAB_SEEN],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 1)
            self.assertIn("FAIL", r.stdout)

    def test_run_lab_wires_proof_17(self):
        sh = read("lab", "run-lab.sh")
        self.assertIn('python3 "$HERE/assert-ctfp.py" "$OUT/results.json" "$CTFP"', sh)
        self.assertLess(sh.index("assert-lpim.py"), sh.index("assert-ctfp.py"))
        block = sh[sh.index("CTFP=$("):sh.index("assert-ctfp.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("name = 'cost threshold for parallelism'", block)
        self.assertIn("name = 'max degree of parallelism'", block)
        self.assertIn("status = 'VISIBLE ONLINE'", block)
        self.assertIn("SERVERPROPERTY('EngineEdition')", block)
        self.assertIn("'NULL|NULL'", block)
        self.assertIn('*[!0-9NUL\\|]*) echo "FAIL', block)


if __name__ == "__main__":
    unittest.main()
