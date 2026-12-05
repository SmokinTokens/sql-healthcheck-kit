"""LAB ONLY: check that S39 ran as hc_reader and judged the lab server's own memory model.

Usage: python3 lab/assert-lpim.py OUT_DIR/results.json SA_SEEN
SA_SEEN is what sa read on its own (lab/run-lab.sh), independent of S39, as
'<model>|<max server memory MB>|<physical memory MB>|<L|W>': sys.dm_os_sys_info's
sql_memory_model_desc ('NULL' if NULL), max server memory (MB) value_in_use from
sys.configurations ('NULL' if no row), physical_memory_kb / 1024, and L when the @@VERSION
banner says 'on Linux', else W. Example: 'CONVENTIONAL|2147483647|15995|L'.
S39 needs no seed: the memory model belongs to the service and the lab does not change it.
The proof is that the reader's S39 result matches, column by column, what sa's own read
predicts. Only the branch the lab server is on is proven live (the Linux container: no
row); the proof line says the other branches stay proven offline only.
Exit 0 = proof holds; 1 = invalid input, S39 errored, or S39 did not match the prediction.
"""
import json
import re
import sys

COLS = ["memory_model", "max_server_memory_mb", "physical_memory_mb", "note"]
DEFAULT = "2147483647"
LOCKED = ("LOCK_PAGES", "LARGE_PAGES")
# ASCII only, bounded: model name or NULL, 1-10 digit cap or NULL, 1-12 digit RAM MB, L or W.
SEEN_RE = re.compile(r"([A-Z_]{1,60})\|([0-9]{1,10}|NULL)\|([0-9]{1,12})\|(L|W)", re.ASCII)
OFFLINE = "the other S39 branches are proven offline only in this run"


def _reject_constant(name):
    raise ValueError(name)


def expected(model, maxmem, phys, osk):
    """The S39 row sa's reading predicts, or None for no row."""
    model_col = "unknown" if model == "NULL" else model
    max_col = "unknown" if maxmem == "NULL" else str(int(maxmem))
    phys_col = str(int(phys))
    if model in LOCKED:
        if maxmem == "NULL":
            return [model_col, max_col, phys_col, "locked pages in use; max server memory could not be read"]
        if max_col == DEFAULT:
            return [model_col, max_col, phys_col, "locked pages in use with max server memory at the default"]
        return None
    if model == "CONVENTIONAL":
        if osk == "L":
            return None
        return [model_col, max_col, phys_col,
                "lock pages in memory not granted (info: consider only if the error log shows error 17890)"]
    return [model_col, max_col, phys_col, "unknown memory model"]


def main(path, sa_seen):
    m = SEEN_RE.fullmatch(sa_seen) if isinstance(sa_seen, str) else None
    if not m:
        print("FAIL: SA_SEEN must be '<model>|<max server memory MB>|<physical MB>|<L|W>' as read by sa")
        return 1
    want = expected(*m.groups())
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
    check = server.get("S39")
    if not isinstance(check, dict):
        print("FAIL: S39 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S39 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(COLS)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S39 expected rows of {len(COLS)} strings")
        return 1
    if want is None:
        if rows:
            print("FAIL: S39 listed a row although sa's read predicts none")
            return 1
        print(f"proof: hc_reader ran S39: no row, as sa's own read ({m.group(1)}, "
              f"{'Linux' if m.group(4) == 'L' else 'Windows'}) predicts. NOTE: {OFFLINE}")
        return 0
    if len(rows) != 1:
        print(f"FAIL: S39 expected exactly one row, got {len(rows)}")
        return 1
    diff = [c for c, got, exp in zip(COLS, rows[0], want) if got != exp]
    if diff:
        print(f"FAIL: S39 row differs from sa's read in: {', '.join(diff)}")
        return 1
    print(f"proof: hc_reader ran S39: one row ({want[0]}, {want[3]}), as sa's own read predicts. "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_SEEN ('<model>|<max MB>|<physical MB>|<L|W>')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
