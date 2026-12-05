"""LAB ONLY: check that S36 ran as hc_reader and judged the lab engine service's own IFI value.

Usage: python3 lab/assert-ifi.py OUT_DIR/results.json SA_SEEN
SA_SEEN is what sa read on its own (lab/run-lab.sh), independent of S36, as
'<engine rows>|<value>': the number of sys.dm_server_services rows whose process_id is
SERVERPROPERTY('ProcessID'), then that row's instant_file_initialization_enabled
('Y', 'N' or 'NULL'), e.g. '1|Y'. S36 needs no seed: instant file initialization is a
service setting that a lab seed cannot change, so the proof is that the reader's S36
result is exactly what sa's own reading predicts. Only the branch the lab server is on is
proven live; the proof line says the other branches stay proven offline only.
Exit 0 = proof holds; 1 = invalid input, S36 errored, or S36 did not match the prediction.
"""
import json
import re
import sys

WIDTH = 3
MISSING = "(engine service row not found)"
# ASCII only, bounded: 1-3 digit row count, then Y, N or NULL.
SEEN_RE = re.compile(r"([0-9]{1,3})\|(Y|N|NULL)", re.ASCII)
OFFLINE = "the other S36 branches are proven offline only in this run"


def expected(count, value):
    """The S36 row this sa reading predicts: None (no row) or (service-is-missing, ifi value)."""
    if count == 0:
        return (True, "unknown")
    if value == "Y":
        return None
    return (False, "N" if value == "N" else "unknown")


def main(path, sa_seen):
    m = SEEN_RE.fullmatch(sa_seen) if isinstance(sa_seen, str) else None
    if not m:
        print("FAIL: SA_SEEN must be '<engine rows>|<Y|N|NULL>' as read by sa")
        return 1
    count, value = int(m.group(1)), m.group(2)
    if count > 1:
        print(f"FAIL: sa saw {count} engine rows for this process id; S36 expects at most one")
        return 1
    if count == 0 and value != "NULL":
        print("FAIL: SA_SEEN has a value but no engine row")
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
    check = server.get("S36")
    if not isinstance(check, dict):
        print("FAIL: S36 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S36 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S36 expected rows of {WIDTH} strings")
        return 1
    want = expected(count, value)
    if want is None:
        if rows:
            print("FAIL: S36 listed the engine service although sa reads instant file initialization as Y")
            return 1
        print("proof: hc_reader ran S36: no row, as sa's own read of the engine service (Y) predicts. "
              f"NOTE: {OFFLINE}")
        return 0
    if len(rows) != 1:
        print(f"FAIL: S36 expected exactly one row, got {len(rows)}")
        return 1
    service, ifi, _note = rows[0]
    missing, want_ifi = want
    if ifi != want_ifi or (service == MISSING) != missing:
        print(f"FAIL: S36 row does not match sa's read ({count} engine row(s), value {value})")
        return 1
    state = "engine row not found" if missing else f"value {value}"
    print(f"proof: hc_reader ran S36: one row ({state} -> {want_ifi}), as sa's own read predicts. "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_SEEN ('<engine rows>|<Y|N|NULL>')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
