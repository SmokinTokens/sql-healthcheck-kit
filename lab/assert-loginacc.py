"""LAB ONLY: check that S69 ran as hc_reader and judged the lab server's own remote login timeout and
access check cache options.

lab/seed-loginacc.sql set 'remote login timeout (s)' to 0, 'access check cache bucket count' to 256 and
'access check cache quota' to 1024 (all dynamic: in use after RECONFIGURE). lab/run-lab.sh then reads,
as sa and independent of S69, the three options in sys.configurations as
'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' and passes the string here. The valid
range of each option is that row's own minimum and maximum, never a hard-coded number.

The proof holds only if the reader's S69 rows are exactly the rows S69's rule predicts from sa's read,
every column compared (option, value_in_use, configured, default_value, pending, note), and sa's read
shows the planted fixture. The pending and not-judged branches have offline tests only; the proof line
says so.

Usage: python3 lab/assert-loginacc.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S69 errored, or S69 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 6
COLS = ["option", "value_in_use", "configured", "default_value", "pending", "note"]
TIMEOUT = "remote login timeout (s)"
BUCKETS = "access check cache bucket count"
QUOTA = "access check cache quota"
NAMES = (TIMEOUT, BUCKETS, QUOTA)
DEFAULTS = {TIMEOUT: 10, BUCKETS: 0, QUOTA: 0}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_CACHE_DEFAULT = "0 (SQL Server manages it) in use; the configured value is not in use yet"
NOTE_BUCKETS_SET = ("number of hash buckets of the access check result cache set by hand (0 lets SQL Server "
                    "manage it; on SQL Server 2016 and later that means 256); Microsoft recommends changing it "
                    "only when Microsoft support directs, with bucket count to quota at 1:4; may be deliberate")
NOTE_QUOTA_SET = ("number of entries the access check result cache holds set by hand (0 lets SQL Server manage "
                  "it; on SQL Server 2016 and later that means 1,024); Microsoft recommends changing it only when "
                  "Microsoft support directs, with bucket count to quota at 1:4; may be deliberate")
NOTE_TIMEOUT_ZERO = ("remote login timeout 0: logins this server makes to linked servers wait without a time-out, "
                     "unless a linked server sets its own connect timeout, so an unreachable remote server can "
                     "hold the session; the default is 10 seconds; may be deliberate")
NOTE_TIMEOUT_PENDING = "time-out in use; the configured 0 (no time-out) is not in use yet"
NOTE_UNKNOWN = ("unknown: remote login timeout (s), access check cache bucket count or access check cache quota "
                "has no single sys.configurations row, or a value outside the minimum and maximum on its own row")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", NOTE_UNKNOWN]
# (in use, configured, is_dynamic) per option, as seed-loginacc.sql leaves them. The row's minimum and
# maximum are not part of the fixture: they are whatever this SQL Server version reports.
SEEDED = {TIMEOUT: (0, 0, 1), BUCKETS: (256, 256, 1), QUOTA: (1024, 1024, 1)}
OFFLINE = "the pending and not-judged branches are proven offline only in this run"
# All three options and their minimum and maximum are nonnegative, and sqlcmd prints a canonical
# integer: no sign, no leading zero.
_INT = re.compile(r"(0|[1-9][0-9]{0,9})\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S69" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _int(s):
    """Only 1-10 ASCII digits, no sign and no leading zero, in 0..2,147,483,647."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if 0 <= v < 2**31 else None


def parse_sa(text):
    """Return {name: (in_use, cfg, dyn, minimum, maximum)} or None if malformed or a name repeats or is
    unknown."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    opts = {}
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "O" or parts[1] not in NAMES or parts[1] in opts:
            return None
        in_use, cfg, lo, hi = _int(parts[2]), _int(parts[3]), _int(parts[5]), _int(parts[6])
        if in_use is None or cfg is None or lo is None or hi is None or parts[4] not in ("0", "1"):
            return None
        opts[parts[1]] = (in_use, cfg, int(parts[4]), lo, hi)
    return opts


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def predict(opts):
    """S69's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    ok = True
    for name in NAMES:
        got = opts.get(name)
        if got is None or not (got[3] <= got[0] <= got[4] and got[3] <= got[1] <= got[4]):
            ok = False
            continue
        iu, cfg, dyn = got[:3]
        if name == TIMEOUT:
            if iu == 0 or cfg == 0:
                note = NOTE_TIMEOUT_ZERO if iu == 0 else NOTE_TIMEOUT_PENDING
                rows.append([name, str(iu), str(cfg), "10", _pending(iu, cfg, dyn), note])
        elif iu != 0 or cfg != 0:
            note = NOTE_CACHE_DEFAULT if iu == 0 else (NOTE_BUCKETS_SET if name == BUCKETS else NOTE_QUOTA_SET)
            rows.append([name, str(iu), str(cfg), "0", _pending(iu, cfg, dyn), note])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>|<minimum>|<maximum>;' "
              "items for S69")
        return 1
    if {name: got[:3] for name, got in opts.items()} != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (remote login timeout 0, access check cache "
              "bucket count 256 and quota 1024, in use and configured; seed-loginacc.sql)")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, parse_constant=_reject_constant, parse_float=_finite_float,
                             object_pairs_hook=_no_duplicate_keys)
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
    check = server.get("S69")
    if not isinstance(check, dict):
        print("FAIL: S69 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S69 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S69 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S69 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S69 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted(NAMES):
        print("FAIL: the planted remote login timeout and access check cache rows are not exactly predicted")
        return 1
    print(f"proof: hc_reader ran S69 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(remote login timeout {opts[TIMEOUT][0]}, access check cache bucket count {opts[BUCKETS][0]} and "
          f"quota {opts[QUOTA][0]}, in use and configured). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option items)")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
