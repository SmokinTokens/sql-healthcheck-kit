"""Offline tests for lab/assert-alerts.py and lab/seed-alerts.sql (the S32 lab proof gate)."""
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_spec = importlib.util.spec_from_file_location("assert_alerts", os.path.join(ROOT, "lab", "assert-alerts.py"))
assert _spec is not None and _spec.loader is not None
aal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aal)

from sqlhc.checks import SERVER_CHECKS  # noqa: E402

LINUX = "Linux: Agent alerts are not supported"
COUNTS = {"severity 19": "1", "severity 20": "0", "severity 21": "0", "severity 22": "0",
          "severity 23": "0", "severity 24": "0", "severity 25": "0",
          "error 823": "1", "error 824": "1", "error 825": "2"}


def good_rows():
    return [[c, LINUX, n] for c, n in COUNTS.items()]


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class AssertAlertsTests(unittest.TestCase):
    def run_on(self, s32, raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s32 is None else {"S32": s32}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = aal.main(p)
        return rc, buf.getvalue()

    def test_pass(self):
        rc, out = self.run_on({"rows": good_rows()})
        self.assertEqual(rc, 0, out)
        self.assertIn("proof:", out)
        self.assertIn("tested offline only", out)

    def test_row_order_does_not_matter(self):
        self.assertEqual(self.run_on({"rows": list(reversed(good_rows()))})[0], 0)

    def test_missing_condition_fails(self):
        rc, out = self.run_on({"rows": good_rows()[1:]})
        self.assertEqual(rc, 1)
        self.assertIn("ten conditions", out)

    def test_extra_or_duplicate_condition_fails(self):
        self.assertEqual(self.run_on({"rows": good_rows() + [["severity 18", LINUX, "0"]]})[0], 1)
        self.assertEqual(self.run_on({"rows": good_rows() + [good_rows()[0]]})[0], 1)

    def test_wrong_count_fails(self):
        for i in range(len(COUNTS)):
            rows = good_rows()
            rows[i][2] = str(int(rows[i][2]) + 1)
            rc, out = self.run_on({"rows": rows})
            self.assertEqual(rc, 1, rows[i])
            self.assertIn("enabled_alerts", out)

    def test_windows_label_fails_on_linux_lab(self):
        rows = good_rows()
        rows[0][1] = "no enabled alert"
        self.assertEqual(self.run_on({"rows": rows})[0], 1)

    def test_error_and_missing_fail(self):
        self.assertEqual(self.run_on({"error": "Msg 229"})[0], 1)
        self.assertEqual(self.run_on(None)[0], 1)
        self.assertEqual(self.run_on({"rows": []})[0], 1)

    def test_bad_shapes_fail(self):
        for bad in ("x", {"rows": "x"}, {"rows": [["severity 19", LINUX]]},
                    {"rows": [["severity 19", LINUX, 1]]}):
            self.assertEqual(self.run_on(bad)[0], 1, bad)
        self.assertEqual(self.run_on(None, raw="{not json")[0], 1)
        self.assertEqual(self.run_on(None, raw="[]")[0], 1)
        self.assertEqual(self.run_on(None, raw='{"results": {"server": []}}')[0], 1)

    def test_gate_matches_s32_sql(self):
        s32 = next(c for c in SERVER_CHECKS if c["id"] == "S32")
        self.assertIn("'" + LINUX + "'", s32["sql"])
        self.assertEqual(aal.LINUX, LINUX)
        self.assertEqual(len(s32["cols"]), aal.WIDTH)
        self.assertEqual(aal.EXPECT, COUNTS)


class SeedAlertsTests(unittest.TestCase):
    """The seed plants exactly the alerts whose counts the gate expects."""

    def setUp(self):
        self.sql = read("lab", "seed-alerts.sql")
        self.code = re.sub(r"--[^\n]*", "", self.sql)

    def alerts(self):
        return re.findall(r"sp_add_alert @name = N'(\w+)'(.*?);", self.code, re.S)

    def test_planted_counts_match_gate(self):
        counts = {c: 0 for c in COUNTS}
        for _name, args in self.alerts():
            if "@enabled = 1" not in args:
                continue
            m = re.search(r"@message_id = (\d+)", args)
            if m:
                counts["error " + m.group(1)] += 1
            else:
                sev = re.search(r"@severity = (\d+)", args)
                self.assertIsNotNone(sev, _name)
                assert sev is not None
                counts["severity " + sev.group(1)] += 1
        self.assertEqual({c: str(n) for c, n in counts.items()}, COUNTS)
        self.assertEqual(len(self.alerts()), 6)

    def test_error_alerts_use_severity_zero(self):
        for name, args in self.alerts():
            if "@message_id" in args:
                self.assertIn("@severity = 0", args, name)

    def test_branches_planted(self):
        s = self.code
        self.assertIn("@name = N'lab_s32_off', @enabled = 0", s)
        self.assertIn("@database_name = N'DemoShop'", s)
        self.assertIn("@event_description_keyword = N'lab'", s)
        self.assertIn("@alert_name = N'lab_s32_err824', @operator_name = N'lab_s32_off'", s)
        self.assertIn("@alert_name = N'lab_s32_err824', @operator_name = N'lab_s32_on'", s)
        self.assertEqual(s.count("sp_add_notification"), 4)
        self.assertIn("expected 4 lab_s32 notifications", s)

    def test_zero_method_notification_planted_and_checked(self):
        # Warden r1 on PR #27: the lab plants one notification_method 0 row (err824 -> the
        # enabled operator) and the seed fails loudly unless exactly that row exists.
        s = self.code
        self.assertRegex(s, r"UPDATE n SET n\.notification_method = 0\s+FROM msdb\.dbo\.sysnotifications n")
        upd = s[s.index("UPDATE n SET n.notification_method = 0"):]
        upd = upd[:upd.index("GO")]
        self.assertIn("a.name = N'lab_s32_err824' AND o.name = N'lab_s32_on'", upd)
        self.assertIn("THROW 50047", s)
        self.assertLess(s.index("UPDATE n SET n.notification_method = 0"), s.index("THROW 50047"))
        # The zero-method row sits on an alert the gate already counts: counts stay unchanged.
        self.assertEqual(COUNTS["error 824"], "1")

    def test_zero_method_update_bypasses_msdb_trigger_once(self):
        # Lab rerun on 6a8dad9 failed THROW 50045: msdb's trig_notification_ins_or_upd runs
        # DELETE ... WHERE notification_method = 0 on every INSERT/UPDATE of sysnotifications,
        # so the UPDATE removed the row. The seed must disable that trigger right before the
        # UPDATE, re-enable it right after in the same batch, and prove it is enabled again.
        s = self.code
        trig = "TRIGGER dbo.trig_notification_ins_or_upd ON msdb.dbo.sysnotifications;"
        self.assertEqual(s.count("DISABLE " + trig), 1)
        self.assertEqual(s.count("\nENABLE " + trig), 1)
        dis = s.index("DISABLE " + trig)
        upd = s.index("UPDATE n SET n.notification_method = 0")
        en = s.index("\nENABLE " + trig)
        self.assertLess(dis, upd)
        self.assertLess(upd, en)
        self.assertNotIn("\nGO", s[dis:en])  # one batch: no GO between disable and enable
        self.assertNotIn("INSERT INTO msdb.dbo.sysnotifications", s)
        chk = s.index("THROW 50048")
        self.assertLess(en, chk)
        self.assertLess(chk, s.index("THROW 50045"))
        self.assertIn("is_disabled = 0", s[en:chk])

    def test_fails_loudly_and_no_secrets(self):
        for n in range(50040, 50049):
            self.assertIn(f"THROW {n},", self.sql)
        self.assertNotIn("PASSWORD", self.sql.upper())
        for addr in re.findall(r"@email_address = N'([^']*)'", self.sql):
            self.assertTrue(addr.endswith(".invalid"), addr)
        self.assertNotIn("sp_executesql", self.code)

    def test_wired_into_lab(self):
        sh = read("lab", "run-lab.sh")
        self.assertLess(sh.index('as_sa "$HERE/seed-demo.sql"'), sh.index('as_sa "$HERE/seed-alerts.sql"'))
        self.assertLess(sh.index('as_sa "$HERE/seed-alerts.sql"'), sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertLess(sh.index('python3 -m sqlhc --server localhost --user hc_reader'),
                        sh.index('python3 "$HERE/assert-alerts.py" "$OUT/results.json"'))


if __name__ == "__main__":
    unittest.main()
