"""LAB ONLY: check that S42 ran as hc_reader and listed the planted public server permission.

lab/seed-public.sql grants VIEW SERVER STATE to the public server role and fails unless that
is the only GRANT / GRANT_WITH_GRANT_OPTION row on public beyond Microsoft's defaults (GRANT
VIEW ANY DATABASE on the server, GRANT CONNECT on the default TSQL endpoints 2-5), and unless
the default VIEW ANY DATABASE grant is still there as the negative control. The reader's S42
result must then be exactly one row:
  ["VIEW SERVER STATE", "GRANT", "SERVER", "0", "(server)",
   "granted to public; every login is a member of public"]
and nothing else: no default row, and no check error (a public role the reader cannot see).

Usage: python3 lab/assert-public.py OUT_DIR/results.json
Exit 0 = proof holds; 1 = invalid input, S42 errored, or S42 did not list exactly the planted row.
"""
import json
import sys

COLS = ["permission", "state", "class", "securable_id", "securable", "note"]
PLANTED = ["VIEW SERVER STATE", "GRANT", "SERVER", "0", "(server)",
           "granted to public; every login is a member of public"]
OFFLINE = "the grant-option, other class, unnamed securable and not-judged branches are proven offline only"


def _reject_constant(name):
    raise ValueError(name)


def main(path):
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
    check = server.get("S42")
    if not isinstance(check, dict):
        print("FAIL: S42 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S42 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(COLS)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S42 expected rows of {len(COLS)} strings")
        return 1
    if len(rows) != 1:
        print(f"FAIL: S42 expected exactly the one planted row, got {len(rows)}")
        return 1
    diff = [c for c, got, exp in zip(COLS, rows[0], PLANTED) if got != exp]
    if diff:
        print(f"FAIL: S42 row differs from the planted GRANT VIEW SERVER STATE TO public in: {', '.join(diff)}")
        return 1
    print("proof: hc_reader ran S42: listed exactly the planted GRANT VIEW SERVER STATE TO public; the "
          f"default VIEW ANY DATABASE and endpoint CONNECT grants were not listed. NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("FAIL: expected one results.json path")
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
