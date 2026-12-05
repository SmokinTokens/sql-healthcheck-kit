"""LAB ONLY: check that S40 ran as hc_reader and judged the lab server's own cost threshold.

Usage: python3 lab/assert-ctfp.py OUT_DIR/results.json SA_SEEN
SA_SEEN is what sa read on its own (lab/run-lab.sh), independent of S40, as
'<ctfp in use>|<ctfp configured>|<maxdop in use>|<visible online schedulers>|<engine edition>':
sys.configurations 'cost threshold for parallelism' value_in_use and value ('NULL' if no
row), 'max degree of parallelism' value_in_use ('NULL' if no row), the count of
sys.dm_os_schedulers rows with status 'VISIBLE ONLINE', and SERVERPROPERTY('EngineEdition')
('NULL' if NULL). Example: '5|5|0|4|3'.
S40 needs no seed: the cost threshold belongs to the server, and a seed that changed it would
change server state. The proof is that every column of the reader's S40 result is exactly what
this script predicts from sa's read. A fresh lab container keeps the default 5 with MAXDOP 0
on more than one scheduler, so it normally proves the 'default 5 in use' row; the proof line
says the other branches stay proven offline only.
Exit 0 = proof holds; 1 = invalid input, S40 errored, or S40 did not match the prediction.
"""
import json
import re
import sys

COLS = ["ctfp_in_use", "ctfp_configured", "maxdop_in_use", "visible_online_schedulers", "note"]
JUDGED = ("2", "3", "4", "8")
# ASCII only, bounded: 1-5 digit values or NULL, 1-5 digit scheduler count, 1-3 digit edition
# or NULL. CTFP is 0-32767 and MAXDOP 0-32767, so five digits cover both.
SEEN_RE = re.compile(r"([0-9]{1,5}|NULL)\|([0-9]{1,5}|NULL)\|([0-9]{1,5}|NULL)\|([0-9]{1,5})\|([0-9]{1,3}|NULL)",
                     re.ASCII)
OFFLINE = "the other S40 branches are proven offline only in this run"
NOTE_UNKNOWN_CT = "unknown: no cost threshold for parallelism value in sys.configurations"
NOTE_UNKNOWN_SCHED = "unknown: sys.dm_os_schedulers shows no visible online scheduler"
NOTE_PENDING_IN_USE = "default 5 in use; the configured value waits for RECONFIGURE"
NOTE_DEFAULT = "default 5 in use"
NOTE_PENDING_CFG = "configured back to the default 5; waits for RECONFIGURE"


def _reject_constant(name):
    raise ValueError(name)


def expected(ct, ct_cfg, md, sched, edition):
    """The S40 row sa's reading predicts (all columns as text), or None for no row."""
    if edition not in JUDGED:
        return None
    sched_n = int(sched)
    cols = ["unknown" if ct == "NULL" else str(int(ct)),
            "unknown" if ct_cfg == "NULL" else str(int(ct_cfg)),
            "unknown" if md == "NULL" else str(int(md)),
            str(sched_n)]
    if ct == "NULL":
        return cols + [NOTE_UNKNOWN_CT]
    ct_n = int(ct)
    cfg_n = None if ct_cfg == "NULL" else int(ct_cfg)
    md_n = 0 if md == "NULL" else int(md)
    if not (ct_n == 5 or cfg_n == 5):
        return None
    if sched_n < 1:
        return cols + [NOTE_UNKNOWN_SCHED]
    if sched_n == 1 or md_n == 1:
        return None  # SQL Server ignores the cost threshold here
    if ct_n == 5 and cfg_n is not None and cfg_n != 5:
        return cols + [NOTE_PENDING_IN_USE]
    if ct_n == 5:  # a NULL configured value: T-SQL 5 <> NULL is not true, so the plain note
        return cols + [NOTE_DEFAULT]
    return cols + [NOTE_PENDING_CFG]


def main(path, sa_seen):
    m = SEEN_RE.fullmatch(sa_seen) if isinstance(sa_seen, str) else None
    if not m:
        print("FAIL: SA_SEEN must be '<ctfp in use>|<ctfp configured>|<maxdop in use>|<schedulers>|<edition>' as read by sa")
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
    check = server.get("S40")
    if not isinstance(check, dict):
        print("FAIL: S40 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S40 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(COLS)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S40 expected rows of {len(COLS)} strings")
        return 1
    if want is None:
        if rows:
            print("FAIL: S40 listed a row although sa's read predicts none")
            return 1
        print(f"proof: hc_reader ran S40: no row, as sa's own read (cost threshold {m.group(1)}, "
              f"MAXDOP {m.group(3)}, {m.group(4)} schedulers, edition {m.group(5)}) predicts. NOTE: {OFFLINE}")
        return 0
    if len(rows) != 1:
        print(f"FAIL: S40 expected exactly one row, got {len(rows)}")
        return 1
    diff = [c for c, got, exp in zip(COLS, rows[0], want) if got != exp]
    if diff:
        print(f"FAIL: S40 row differs from sa's read in: {', '.join(diff)}")
        return 1
    print(f"proof: hc_reader ran S40: one row (cost threshold {want[0]}, {want[4]}), as sa's own read "
          f"predicts. NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_SEEN ('<ctfp>|<ctfp cfg>|<maxdop>|<schedulers>|<edition>')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
