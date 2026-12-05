"""LAB ONLY: check that S43 ran as hc_reader and listed only the planted catch-all mapping.

lab/seed-linked.sql plants three linked servers and fails unless exactly one has a catch-all
(every local login) mapping to a fixed remote login:
  LabLinkFixed    catch-all -> lab_link_remote, rpc out on, data access on  (listed)
  LabLinkSelf     catch-all with each login's own credentials               (not listed)
  LabLinkPerLogin per-login mapping only, no catch-all                      (not listed)
SA_ID is LabLinkFixed's sys.servers server_id as sa read it (lab/run-lab.sh). The reader's
S43 result must then be exactly one row:
  ["LabLinkFixed", SA_ID, "lab_link_remote", "on", "on", NOTE]
and no check error (a reader that cannot see the mappings).

Usage: python3 lab/assert-linked.py OUT_DIR/results.json SA_ID
Exit 0 = proof holds; 1 = invalid input, S43 errored, or S43 did not list exactly the planted row.
"""
import json
import re
import sys

COLS = ["linked_server", "server_id", "remote_login", "rpc_out", "data_access", "note"]
NOTE = "catch-all mapping: every local login without its own mapping connects as this remote login"
OFFLINE = "the rpc/data access off, no-remote-login and not-judged branches are proven offline only"
ID_RE = re.compile(r"[1-9][0-9]{0,8}", re.ASCII)


def _reject_constant(name):
    raise ValueError(name)


def planted(sa_id):
    return ["LabLinkFixed", sa_id, "lab_link_remote", "on", "on", NOTE]


def main(path, sa_id):
    if not isinstance(sa_id, str) or not ID_RE.fullmatch(sa_id):
        print("FAIL: SA_ID must be 1-9 ASCII digits (LabLinkFixed server_id as sa read it)")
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
    check = server.get("S43")
    if not isinstance(check, dict):
        print("FAIL: S43 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S43 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(COLS)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S43 expected rows of {len(COLS)} strings")
        return 1
    if len(rows) != 1:
        print(f"FAIL: S43 expected exactly the one planted row, got {len(rows)}")
        return 1
    diff = [c for c, got, exp in zip(COLS, rows[0], planted(sa_id)) if got != exp]
    if diff:
        print(f"FAIL: S43 row differs from the planted LabLinkFixed catch-all mapping in: {', '.join(diff)}")
        return 1
    print("proof: hc_reader ran S43: listed exactly the planted LabLinkFixed catch-all mapping to "
          "lab_link_remote; the self-credential (LabLinkSelf) and per-login (LabLinkPerLogin) controls "
          f"were not listed. NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected results.json path and SA_ID")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
