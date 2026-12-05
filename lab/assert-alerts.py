"""LAB ONLY: check that S32 ran as hc_reader and read the planted SQL Agent alerts.

lab/seed-alerts.sql plants in msdb: an enabled and a disabled operator, and alerts for
severity 19 (enabled, notifies the enabled operator), severity 20 (disabled), error 823
(enabled, database-filtered), error 824 (enabled, notifies the disabled operator and the
enabled operator with notification_method 0, i.e. every method off) and error 825 (two
enabled alerts: one notifies the enabled operator, one keyword-filtered).

The lab runs SQL Server on Linux, where Agent alerts are not supported, so S32 must list
all ten conditions with the Linux reason. The enabled_alerts counts then prove that the
reader read msdb.dbo.sysalerts, and a successful run proves it could read the granted
sysnotifications/sysoperators columns, notification_method included (an unreadable table or
column makes S32 error instead). The Windows issue labels and the coverage logic (operator
join, zero-method row) are tested offline only; this proof says so.

Usage: python3 lab/assert-alerts.py OUT_DIR/results.json
Exit 0 = proof holds; 1 = invalid input, S32 errored, or a condition was misjudged.
"""
import json
import sys

WIDTH = 3
LINUX = "Linux: Agent alerts are not supported"
# condition -> enabled alert count planted by seed-alerts.sql
EXPECT = {
    "severity 19": "1", "severity 20": "0", "severity 21": "0", "severity 22": "0",
    "severity 23": "0", "severity 24": "0", "severity 25": "0",
    "error 823": "1", "error 824": "1", "error 825": "2",
}


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        print("FAIL: cannot read results JSON")
        return 1
    if not isinstance(data, dict) or not isinstance(data.get("results"), dict):
        print("FAIL: expected results object")
        return 1
    server = data["results"].get("server")
    if not isinstance(server, dict):
        print("FAIL: expected results.server object")
        return 1
    check = server.get("S32")
    if not isinstance(check, dict):
        print("FAIL: S32 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S32 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S32 expected rows of {WIDTH} strings")
        return 1
    names = [r[0] for r in rows]
    if len(names) != len(set(names)):
        print("FAIL: S32 listed a condition more than once")
        return 1
    if set(names) != set(EXPECT):
        print("FAIL: S32 did not list exactly the ten conditions (Linux lists every one)")
        return 1
    for cond, issue, count in rows:
        if issue != LINUX:
            print(f"FAIL: S32 {cond} issue is not the Linux reason")
            return 1
        if count != EXPECT[cond]:
            print(f"FAIL: S32 {cond} enabled_alerts is not {EXPECT[cond]}")
            return 1
    print("proof: hc_reader read msdb sysalerts/sysnotifications (incl. notification_method)/"
          "sysoperators (S32): all ten conditions listed with the Linux reason and the planted "
          "enabled-alert counts (19=1, 20-25=0, 823=1, 824=1, 825=2); Windows issue labels and "
          "coverage logic (incl. zero-method notification) tested offline only")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("FAIL: expected one results.json path")
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
