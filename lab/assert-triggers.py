"""LAB ONLY: check that S44 and S45 ran as hc_reader and listed only the planted triggers.

lab/seed-triggers.sql plants three server triggers and fails unless they are exactly:
  lab_logon_allow     enabled LOGON trigger (no-op body)        -> S44 lists exactly this
  lab_ddl_createdb    enabled DDL trigger on CREATE_DATABASE    -> S45 lists exactly this
  lab_logon_disabled  disabled LOGON trigger                    -> listed by neither
LOGON_SA and DDL_SA are what sa read from sys.server_triggers for the two planted triggers
(lab/run-lab.sh), each as "object_id|create_date|modify_date" with dates in style 120. The
reader's results must then be, column for column:
  S44: [["lab_logon_allow", id, "SQL_TRIGGER", created, modified, NOTE]]
  S45: [["lab_ddl_createdb", id, "SQL_TRIGGER", "1", created, modified]]
and neither check may be a check error (a reader that cannot see server triggers).

Usage: python3 lab/assert-triggers.py OUT_DIR/results.json LOGON_SA DDL_SA
Exit 0 = proof holds; 1 = invalid input, a check errored, or a check did not list exactly
the planted row.
"""
import json
import re
import sys

S44_COLS = ["trigger", "object_id", "type", "created", "modified", "note"]
S45_COLS = ["trigger", "object_id", "type", "ddl_events", "created", "modified"]
NOTE = "enabled LOGON trigger: runs at every login; a ROLLBACK or a failing error in it rejects the login, sysadmin too"
OFFLINE = ("the not-judged, CLR trigger and multi-event branches are proven offline only; the lab "
           "logon trigger is a no-op, so this does not prove what a blocking trigger looks like")
SA_RE = re.compile(r"([1-9][0-9]{0,9})\|([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})"
                   r"\|([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})", re.ASCII)


def _reject_constant(name):
    raise ValueError(name)


def parse_sa(value):
    """(object_id, created, modified) from sa's 'id|created|modified', or None."""
    if not isinstance(value, str):
        return None
    m = SA_RE.fullmatch(value)
    if not m or int(m.group(1)) > 2147483647:
        return None
    return m.group(1), m.group(2), m.group(3)


def planted_s44(sa):
    oid, created, modified = sa
    return ["lab_logon_allow", oid, "SQL_TRIGGER", created, modified, NOTE]


def planted_s45(sa):
    oid, created, modified = sa
    return ["lab_ddl_createdb", oid, "SQL_TRIGGER", "1", created, modified]


def _one_row(server, cid, cols, expected):
    """None when the check holds exactly the expected row, else a FAIL message."""
    check = server.get(cid)
    if not isinstance(check, dict):
        return f"FAIL: {cid} missing or invalid check object"
    if "error" in check:
        return f"FAIL: {cid} errored as hc_reader"
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(cols)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        return f"FAIL: {cid} expected rows of {len(cols)} strings"
    if len(rows) != 1:
        return f"FAIL: {cid} expected exactly the one planted row, got {len(rows)}"
    diff = [c for c, got, exp in zip(cols, rows[0], expected) if got != exp]
    if diff:
        return f"FAIL: {cid} row differs from the planted trigger in: {', '.join(diff)}"
    return None


def main(path, logon_sa, ddl_sa):
    logon, ddl = parse_sa(logon_sa), parse_sa(ddl_sa)
    if logon is None or ddl is None:
        print("FAIL: LOGON_SA and DDL_SA must be 'object_id|yyyy-mm-dd hh:mi:ss|yyyy-mm-dd hh:mi:ss' as sa read them")
        return 1
    if logon[0] == ddl[0]:
        print("FAIL: LOGON_SA and DDL_SA name the same object_id")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, parse_constant=_reject_constant)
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
    for cid, cols, expected in (("S44", S44_COLS, planted_s44(logon)), ("S45", S45_COLS, planted_s45(ddl))):
        msg = _one_row(server, cid, cols, expected)
        if msg:
            print(msg)
            return 1
    print("proof: hc_reader ran S44 and S45: S44 listed exactly the enabled logon trigger lab_logon_allow, "
          "S45 exactly the enabled DDL trigger lab_ddl_createdb; the disabled logon trigger "
          f"lab_logon_disabled was listed by neither. NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("FAIL: expected results.json path, LOGON_SA and DDL_SA")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
