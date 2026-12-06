"""Offline tests for lab/assert-triggers.py (the S44/S45 lab proof gate), its seed and its
run-lab.sh wiring."""
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
ASSERT = os.path.join(ROOT, "lab", "assert-triggers.py")
_spec = importlib.util.spec_from_file_location("assert_triggers", ASSERT)
assert _spec is not None and _spec.loader is not None
at = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(at)

import test_s44_triggers as s44  # noqa: E402

D1, D2 = "2026-12-05 12:00:01", "2026-12-05 12:00:02"
LOGON_SA = f"501|{D1}|{D1}"
DDL_SA = f"502|{D2}|{D2}"
CDC_SA = f"505|{D2}|{D2}"
P44 = ["lab_logon_allow", "501", "SQL_TRIGGER", D1, D1, s44.NOTE]
P45 = ["lab_ddl_createdb", "502", "SQL_TRIGGER", "1", D2, D2]
# seed-cdc.sql (after seed-triggers) adds the Microsoft CDC trigger: S45 lists it as context.
PCDC = ["tr_MScdc_db_ddl_event", "505", "SQL_TRIGGER", "2", D2, D2]
R45 = [P45, PCDC]


def run_on(c44, c45, logon=LOGON_SA, ddl=DDL_SA, raw=None, cdc=CDC_SA):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                server = {}
                if c44 is not None:
                    server["S44"] = c44
                if c45 is not None:
                    server["S45"] = c45
                json.dump({"results": {"server": server, "db": {}}}, f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = at.main(p, logon, ddl, cdc)
    return rc, buf.getvalue()


class AssertTriggersTests(unittest.TestCase):
    def test_planted_rows_match_the_real_queries(self):
        trig = [(501, "lab_logon_allow", "SQL_TRIGGER", 0, D1, D1),
                (502, "lab_ddl_createdb", "SQL_TRIGGER", 0, D2, D2),
                (503, "lab_logon_disabled", "SQL_TRIGGER", 1, D1, D1),
                (505, "tr_MScdc_db_ddl_event", "SQL_TRIGGER", 0, D2, D2)]
        ev = [(501, "LOGON"), (502, "CREATE_DATABASE"), (503, "LOGON"),
              (505, "ALTER_DATABASE"), (505, "DROP_DATABASE")]
        r44, r45 = s44.run(s44.S44, trig, ev), s44.run(s44.S45, trig, ev)
        self.assertEqual(r44, [P44])
        self.assertEqual(r45, R45)
        self.assertEqual(at.cdc_s45(("505", D2, D2)), PCDC)
        self.assertEqual(at.NOTE, s44.NOTE)
        self.assertEqual(at.S44_COLS, s44.S44["cols"])
        self.assertEqual(at.S45_COLS, s44.S45["cols"])
        # Success fixture: S45 has both rows (lab_ddl_createdb, then the CDC trigger), as assert-triggers.py requires.
        self.assertEqual(r45, [P45, PCDC])
        rc, out = run_on({"rows": [P44]}, {"rows": [P45, PCDC]})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof:"))
        self.assertIn("offline only", out)

    def test_each_column_corrupted_fails(self):
        for cid, planted, cols, pos in (("S44", P44, at.S44_COLS, 0), ("S45", P45, at.S45_COLS, 0),
                                        ("S45", PCDC, at.S45_COLS, 1)):
            for i, col in enumerate(cols):
                row = list(planted)
                row[i] = row[i] + "x"
                rows45 = list(R45)
                rows45[pos] = row
                args = ({"rows": [row]}, {"rows": R45}) if cid == "S44" else ({"rows": [P44]}, {"rows": rows45})
                rc, out = run_on(*args)
                self.assertEqual(rc, 1, (cid, col))
                self.assertIn(cid, out)
                self.assertIn(col, out)

    def test_failures(self):
        disabled = ["lab_logon_disabled", "503", "SQL_TRIGGER", D1, D1, s44.NOTE]
        bad44 = {
            "no rows": {"rows": []},
            "disabled listed too": {"rows": [P44, disabled]},
            "unknown": {"rows": [s44.UNKNOWN44]},
            "duplicate": {"rows": [P44, P44]},
            "errored": {"error": "boom"},
            "short row": {"rows": [P44[:5]]},
            "non-string": {"rows": [P44[:5] + [1]]},
            "rows not list": {"rows": "x"},
            "rows missing": {},
        }
        for name, check in bad44.items():
            rc, out = run_on(check, {"rows": R45})
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL: S44"), (name, out))
        for name, check in {"no rows": {"rows": []}, "errored": {"error": "x"},
                            "lab trigger only (CDC trigger missing)": {"rows": [P45]},
                            "CDC trigger only": {"rows": [PCDC]},
                            "wrong order": {"rows": [PCDC, P45]},
                            "CDC trigger twice": {"rows": [P45, PCDC, PCDC]},
                            "logon in S45": {"rows": R45 + [P44[:4] + ["1", D1]]}}.items():
            rc, out = run_on({"rows": [P44]}, check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL: S45"), (name, out))
        self.assertEqual(run_on(None, {"rows": R45})[0], 1)
        self.assertEqual(run_on({"rows": [P44]}, None)[0], 1)

    def test_bad_sa_values(self):
        for bad in ("", "NULL", "0|" + D1 + "|" + D1, "01|" + D1 + "|" + D1, "501|" + D1,
                    "501|" + D1 + "|" + D1 + "|", "\u00b3|" + D1 + "|" + D1, "501|2026-12-05T12:00:01|" + D1,
                    "9999999999|" + D1 + "|" + D1, "9" * 5000):
            for logon, ddl, cdc in ((bad, DDL_SA, CDC_SA), (LOGON_SA, bad, CDC_SA), (LOGON_SA, DDL_SA, bad)):
                rc, out = run_on({"rows": [P44]}, {"rows": R45}, logon=logon, ddl=ddl, cdc=cdc)
                self.assertEqual(rc, 1, repr(bad[:20]))
                self.assertTrue(out.startswith("FAIL: LOGON_SA"), repr(bad[:20]))
        for kw in ({"ddl": f"501|{D2}|{D2}"}, {"cdc": f"501|{D2}|{D2}"}, {"cdc": DDL_SA}):
            rc, out = run_on({"rows": [P44]}, {"rows": R45}, **kw)
            self.assertEqual(rc, 1, kw)
            self.assertIn("same object_id", out)
        self.assertEqual(run_on({"rows": [P44]}, {"rows": R45}, logon=f"504|{D1}|{D1}")[0], 1)
        self.assertEqual(run_on({"rows": [P44]}, {"rows": R45}, cdc=f"506|{D2}|{D2}")[0], 1)
        self.assertEqual(run_on({"rows": [P44]}, {"rows": R45})[0], 0)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S44": NaN}}}', '{"results": {"server": {"S44": []}}}',
                    '{"results": {"server": {"S44": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, None, raw=raw)[0], 1, raw)
        for argv in ([], ["x.json"], ["x.json", LOGON_SA], ["x.json", LOGON_SA, DDL_SA]):
            r = subprocess.run([sys.executable, "-I", ASSERT] + argv, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)


class SeedAndWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()
        with open(os.path.join(ROOT, "lab", "seed-triggers.sql"), encoding="utf-8") as f:
            self.seed = f.read()

    def test_seed_and_assert_wired(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-triggers.sql"')
        # After every seed that creates a database (the DDL trigger fires on CREATE_DATABASE),
        # before the reader is created and before the reader's run. seed-cdc is the one exception:
        # sys.sp_cdc_enable_db creates the server trigger tr_MScdc_db_ddl_event, which would trip
        # this seed's fresh-container guard (Msg 50080), so seed-cdc runs right after it.
        for other in re.findall(r'as_sa "\$HERE/(seed-[a-z]+\.sql)"', sh):
            if other not in ("seed-triggers.sql", "seed-audits.sql", "seed-cdc.sql"):
                self.assertLess(sh.index(f'as_sa "$HERE/{other}"'), seed, other)
        cdc = sh.index('as_sa "$HERE/seed-cdc.sql"')
        self.assertLess(seed, cdc)
        self.assertLess(cdc, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertNotIn("as_sa", sh[seed + 1:cdc].replace('as_sa "$HERE/seed-triggers.sql"', ""))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        reader_run = sh.index("python3 -m sqlhc --server localhost --user hc_reader")
        self.assertLess(seed, reader_run)
        self.assertLess(reader_run, sh.index("LOGONSA=$(trig_sa lab_logon_allow)"))
        call = 'python3 "$HERE/assert-triggers.py" "$OUT/results.json" "$LOGONSA" "$DDLSA" "$CDCTRIGSA"'
        self.assertLess(sh.index("DDLSA=$(trig_sa lab_ddl_createdb)"), sh.index(call))
        self.assertLess(reader_run, sh.index("CDCTRIGSA=$(trig_sa tr_MScdc_db_ddl_event)"))
        self.assertLess(sh.index("CDCTRIGSA=$(trig_sa tr_MScdc_db_ddl_event)"), sh.index(call))
        self.assertEqual(sh.count("assert-triggers.py\" "), 1)
        block = sh[sh.index("trig_sa() {"):sh.index("assert-triggers.py")]
        self.assertIn("-U sa", block)
        self.assertIn("FROM sys.server_triggers WHERE name = N'$1'", block)
        self.assertIn('echo "FAIL: could not read lab_logon_allow as sa"; exit 1', block)
        self.assertIn('echo "FAIL: could not read lab_ddl_createdb as sa"; exit 1', block)
        self.assertIn('echo "FAIL: could not read tr_MScdc_db_ddl_event as sa"; exit 1', block)

    def test_seed_plants_and_verifies(self):
        sql = self.seed
        for s in ("LAB ONLY", "CREATE TRIGGER lab_logon_allow ON ALL SERVER FOR LOGON",
                  "CREATE TRIGGER lab_ddl_createdb ON ALL SERVER FOR CREATE_DATABASE",
                  "CREATE TRIGGER lab_logon_disabled ON ALL SERVER FOR LOGON",
                  "DISABLE TRIGGER lab_logon_disabled ON ALL SERVER"):
            self.assertIn(s, sql)
        for n in range(50080, 50085):
            self.assertIn(f"THROW {n}", sql)
        # The disabled control is disabled before the enabled logon trigger exists.
        self.assertLess(sql.index("DISABLE TRIGGER lab_logon_disabled"),
                        sql.index("CREATE TRIGGER lab_logon_allow"))

    def test_seeded_logon_triggers_cannot_block_logins(self):
        # Every trigger body is exactly the no-op 'BEGIN SET NOCOUNT ON; END'.
        bodies = re.findall(r"CREATE TRIGGER \w+ ON ALL SERVER FOR \w+ AS (.*?);\nGO", self.seed, re.S)
        self.assertEqual(len(bodies), 3)
        for body in bodies:
            self.assertEqual(body, "BEGIN SET NOCOUNT ON; END")
        for bad in ("ROLLBACK", "RAISERROR", "INSERT", "EXECUTE AS", "ORIGINAL_LOGIN", "hc_reader", "GRANT "):
            self.assertNotIn(bad, sql_code(self.seed))


def sql_code(sql):
    """The seed without -- comment lines and THROW messages."""
    lines = [ln for ln in sql.splitlines() if not ln.lstrip().startswith("--")]
    return re.sub(r"THROW \d+, '[^']*'", "THROW", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
