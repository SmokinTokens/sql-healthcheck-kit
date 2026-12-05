"""LAB ONLY: check that S33 ran as hc_reader and judged the planted database owners.

Usage: python3 lab/assert-owner.py OUT_DIR/results.json GONE_OWNER
GONE_OWNER is what sa saw as the owner of OwnerGone after lab/seed-owner.sql detached it,
dropped its owner login and attached it again (lab/run-lab.sh reads it independently):
  NOLOGIN  owner_sid matches no login -> S33 must list OwnerGone as 'owner has no login'
  SA       the attach made sa the owner -> S33 must not list OwnerGone (the no-login
           branch then stays proven offline only; this run says so)
Exit 0 = proof holds; 1 = invalid input, S33 errored, or a planted owner was misjudged.
"""
import json
import sys

WIDTH = 4
NOLOGIN = "owner has no login on this server"
OTHER = "owned by an enabled login other than sa"
# Listed by design: OwnerLogin. Never listed: OwnerDisabled (disabled owner login),
# OwnerSnap (snapshot), OwnerSa (sa), and the other lab databases created by sa.
NOT_LISTED = ("OwnerDisabled", "OwnerSnap", "OwnerSa", "DemoShop")
GONE_STATES = ("NOLOGIN", "SA")


def main(path, gone):
    if gone not in GONE_STATES:
        print("FAIL: GONE_OWNER must be NOLOGIN or SA")
        return 1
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
    check = server.get("S33")
    if not isinstance(check, dict):
        print("FAIL: S33 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S33 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S33 expected rows of {WIDTH} strings")
        return 1
    names = [r[0] for r in rows]
    if len(names) != len(set(names)):
        print("FAIL: S33 listed a database more than once")
        return 1
    got = {r[0]: r for r in rows}
    if got.get("OwnerLogin") != ["OwnerLogin", "lab_db_owner", "SQL_LOGIN", OTHER]:
        print("FAIL: S33 did not list OwnerLogin as owned by the enabled non-sa login lab_db_owner")
        return 1
    for db in NOT_LISTED:
        if db in got:
            print(f"FAIL: S33 listed {db} (negative control)")
            return 1
    expect = {"OwnerLogin"}
    if gone == "NOLOGIN":
        if got.get("OwnerGone") != ["OwnerGone", "NO LOGIN", "NONE", NOLOGIN]:
            print("FAIL: S33 did not list OwnerGone as 'owner has no login' (sa saw no owner login)")
            return 1
        expect.add("OwnerGone")
    elif "OwnerGone" in got:
        print("FAIL: S33 listed OwnerGone, which sa saw owned by sa after the attach")
        return 1
    if set(got) != expect:
        extra = sorted(set(got) - expect)
        print(f"FAIL: S33 listed unexpected database(s): {len(extra)}")
        return 1
    if gone == "NOLOGIN":
        print("proof: hc_reader ran S33 (OwnerGone listed as owner has no login, OwnerLogin as enabled "
              "non-sa owner; disabled owner, snapshot and sa-owned controls not listed)")
    else:
        print("proof: hc_reader ran S33 (OwnerLogin listed as enabled non-sa owner; disabled owner, snapshot "
              "and sa-owned controls not listed). NOTE: the attach made sa the owner of OwnerGone, so the "
              "'owner has no login' branch is proven offline only in this run")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and GONE_OWNER (NOLOGIN or SA)")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
