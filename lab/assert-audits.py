"""LAB ONLY: assert S46 before (baseline) and after (seeded) seed-audits.sql.

Usage: python3 lab/assert-audits.py OUT_DIR/results.json baseline|seeded
The gate checks metadata/runtime status only; it does not prove persisted events.
"""
import json
import sys

COLS = ["scope", "audit_id", "audit", "status", "on_failure", "issue"]
BASELINE = [
    ["server", "0", "(all audits)", "none", "n/a", "no started server audit"],
    ["logins", "0", "(all audits)", "none", "n/a",
     "no started unfiltered audit with enabled FAILED_LOGIN_GROUP specification"],
]


def _reject_constant(_name):
    raise ValueError("non-finite JSON constant")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def main(path, phase):
    if phase not in ("baseline", "seeded"):
        print("FAIL: expected baseline or seeded phase")
        return 1
    try:
        with open(path, encoding="utf-8") as source:
            data = json.load(source, parse_constant=_reject_constant,
                             object_pairs_hook=_unique_object)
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
    check = server.get("S46")
    if not isinstance(check, dict) or "error" in check:
        print("FAIL: S46 missing, invalid or errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(COLS)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S46 expected rows of {len(COLS)} strings")
        return 1
    if phase == "seeded":
        if rows != []:
            print("FAIL: S46 expected seeded rows []")
            return 1
        print("proof: hc_reader ran S46: seeded rows []; this does not prove persisted events")
        return 0
    if len(rows) != len(BASELINE):
        print("FAIL: S46 expected exactly two no-audit baseline rows")
        return 1
    remaining = list(rows)
    differing = set()
    for expected in BASELINE:
        got = min(remaining, key=lambda row: sum(a != b for a, b in zip(row, expected)))
        remaining.remove(got)
        differing.update(col for col, a, b in zip(COLS, got, expected) if a != b)
    if differing:
        print("FAIL: S46 no-audit baseline differs in: " +
              ", ".join(col for col in COLS if col in differing))
        return 1
    print("proof: S46 no-audit baseline matched; this does not prove persisted events")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected results.json path and baseline|seeded")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
