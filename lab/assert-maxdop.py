"""LAB ONLY: check that S37 ran as hc_reader and judged the lab server's own MAXDOP and layout.

Usage: python3 lab/assert-maxdop.py OUT_DIR/results.json SA_SEEN
SA_SEEN is what sa read on its own (lab/run-lab.sh), independent of S37, as
'<major>|<maxdop in use>|<schedulers per node, comma separated>': ProductMajorVersion,
sys.configurations 'max degree of parallelism' value_in_use, then online_scheduler_count
of each sys.dm_os_nodes row that is not the DAC node, not offline and has schedulers,
e.g. '16|0|4'. S37 needs no seed: MAXDOP and the CPU layout belong to the server, and a
seed that changed MAXDOP would change server state, so the proof is that the reader's S37
result is exactly what this script predicts from sa's read, using its own copy of
Microsoft's table. sa's node filter mirrors S37's (DAC, offline and zero-scheduler nodes
left out), so this proves the reader ran the query and its arithmetic on this layout, not
that the filter is right. A small lab container usually gives no row; only the branch the
lab server is on is proven live; the proof line says the other branches stay offline only.
Exit 0 = proof holds; 1 = invalid input, S37 errored, or S37 did not match the prediction.
"""
import json
import re
import sys

WIDTH = 8
# ASCII only, bounded: 1-3 digit major, 1-5 digit MAXDOP, 1-64 nodes of 1-4 digits each.
SEEN_RE = re.compile(r"([0-9]{1,3})\|([0-9]{1,5})\|([0-9]{1,4}(?:,[0-9]{1,4}){0,63})", re.ASCII)
OFFLINE = "the other S37 branches are proven offline only in this run"


def node_guidance(major, nodes, lp):
    """Microsoft's recommended MAXDOP for one node with lp schedulers."""
    if nodes == 1:
        return min(lp, 8)
    if major >= 13:
        return lp if lp <= 16 else min(lp // 2, 16)
    return min(lp, 8)


def expected(major, maxdop, per_node):
    """The S37 row this sa reading predicts: None (no row) or the numeric columns."""
    nodes = len(per_node)
    total = sum(per_node)
    rec = min(node_guidance(major, nodes, lp) for lp in per_node)
    if maxdop == 0:
        effective = min(total, 64)
    else:
        effective = min(maxdop, total)
    if effective <= rec:
        return None
    return [str(maxdop), str(nodes), str(min(per_node)), str(max(per_node)), str(total), str(rec)]


def main(path, sa_seen):
    m = SEEN_RE.fullmatch(sa_seen) if isinstance(sa_seen, str) else None
    if not m:
        print("FAIL: SA_SEEN must be '<major>|<maxdop>|<schedulers per node,...>' as read by sa")
        return 1
    major, maxdop = int(m.group(1)), int(m.group(2))
    per_node = [int(x) for x in m.group(3).split(",")]
    if any(lp == 0 for lp in per_node):
        print("FAIL: SA_SEEN lists a node with no schedulers; sa's read must leave those out")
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
    check = server.get("S37")
    if not isinstance(check, dict):
        print("FAIL: S37 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S37 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S37 expected rows of {WIDTH} strings")
        return 1
    layout = f"{len(per_node)} node(s), {sum(per_node)} schedulers, MAXDOP {maxdop}"
    want = expected(major, maxdop, per_node)
    if want is None:
        if rows:
            print(f"FAIL: S37 listed a finding although sa's read ({layout}) is within guidance")
            return 1
        print(f"proof: hc_reader ran S37: no row, as sa's own read ({layout}) predicts. NOTE: {OFFLINE}")
        return 0
    if len(rows) != 1:
        print(f"FAIL: S37 expected exactly one row, got {len(rows)}")
        return 1
    row = rows[0]
    got = [row[0], row[2], row[3], row[4], row[5], row[6]]
    if got != want:
        print(f"FAIL: S37 row does not match sa's read ({layout}, recommended {want[5]})")
        return 1
    print(f"proof: hc_reader ran S37: one row ({layout}, recommended {want[5]}), as sa's own read "
          f"predicts. NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_SEEN ('<major>|<maxdop>|<schedulers per node,...>')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
