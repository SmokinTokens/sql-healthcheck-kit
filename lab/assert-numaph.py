"""LAB ONLY: check that S71 ran as hc_reader and judged the lab server's own automatic soft-NUMA disabled
and PH timeout options.

lab/seed-numaph.sql set 'PH timeout (s)' to 120 (dynamic: in use after RECONFIGURE) and then configured
'automatic soft-NUMA disabled' 1 (static: the lab never restarts, so the default 0 stays in use and the
row waits for a service restart). lab/run-lab.sh then reads, as sa and independent of S71, the two options
in sys.configurations as 'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' and passes the
string here. The valid range of each option is that row's own minimum and maximum, never a hard-coded
number.

The proof holds only if the reader's S71 rows are exactly the rows S71's rule predicts from sa's read,
every column compared (option, value_in_use, configured, default_value, pending, note), and sa's read
shows the planted fixture. The not-judged branch, soft-NUMA off in use, PH timeout below the default and
pending PH timeout have offline tests only; the proof line says so.

Usage: python3 lab/assert-numaph.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S71 errored, or S71 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 6
COLS = ["option", "value_in_use", "configured", "default_value", "pending", "note"]
SOFTNUMA = "automatic soft-NUMA disabled"
PH = "PH timeout (s)"
NAMES = (SOFTNUMA, PH)
DEFAULTS = {SOFTNUMA: 0, PH: 60}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_NUMA_DEFAULT = "automatic soft-NUMA in use (0); the configured value is not in use yet"
NOTE_NUMA_OFF = ("automatic soft-NUMA is off (1 in use): if a hardware NUMA node or socket has more than eight "
                 "physical cores, SQL Server does not split it into smaller soft-NUMA nodes at startup, which can "
                 "concentrate scheduler and memory contention on that node; no effect with eight or fewer cores "
                 "per node; manual soft-NUMA (registry) needs it off; may be deliberate")
NOTE_PH_DEFAULT = "default 60 in use; the configured value is not in use yet"
NOTE_PH_HEAD = "the full-text protocol handler waits "
NOTE_PH_LOW_TAIL = (" second(s), less than the default 60, to connect to a database before it reports a time-out "
                    "for the row (the full-text gatherer retries it later), so slow connections can cause more "
                    "time-outs during full-text population; only matters where full-text indexes are populated; "
                    "may be deliberate")
NOTE_PH_HIGH_TAIL = (" second(s), more than the default 60, to connect to a database before it reports a time-out "
                     "for the row; Microsoft suggests a higher value when connections time out because of "
                     "temporary network issues; only matters where full-text indexes are populated; may be "
                     "deliberate")
NOTE_UNKNOWN = ("unknown: automatic soft-NUMA disabled or PH timeout (s) has no single sys.configurations row, or "
                "a value outside the minimum and maximum on its own row, or no is_dynamic 0 or 1")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", NOTE_UNKNOWN]
# (in use, configured, is_dynamic) per option, as seed-numaph.sql leaves them. The row's minimum and
# maximum are not part of the fixture: they are whatever this SQL Server version reports.
SEEDED = {SOFTNUMA: (0, 1, 0), PH: (120, 120, 1)}
OFFLINE = ("the not-judged branch, soft-NUMA off in use, PH timeout below the default and a pending PH timeout "
           "are proven offline only in this run")
# Both options and their minimum and maximum are nonnegative, and sqlcmd prints a canonical integer: no
# sign, no leading zero.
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
    # json.load keeps the last of repeated keys, so a duplicate "S71" or "rows" could hide an error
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
    """S71's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    ok = True
    for name in NAMES:
        got = opts.get(name)
        if got is None or got[2] not in (0, 1) or not (got[3] <= got[0] <= got[4] and got[3] <= got[1] <= got[4]):
            ok = False
            continue
        iu, cfg, dyn = got[:3]
        default = DEFAULTS[name]
        if iu == default and cfg == default:
            continue
        if name == SOFTNUMA:
            note = NOTE_NUMA_DEFAULT if iu == 0 else NOTE_NUMA_OFF
        elif iu == 60:
            note = NOTE_PH_DEFAULT
        else:
            note = NOTE_PH_HEAD + str(iu) + (NOTE_PH_LOW_TAIL if iu < 60 else NOTE_PH_HIGH_TAIL)
        rows.append([name, str(iu), str(cfg), str(default), _pending(iu, cfg, dyn), note])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>|<minimum>|<maximum>;' "
              "items for S71")
        return 1
    if {name: got[:3] for name, got in opts.items()} != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (automatic soft-NUMA disabled 1 configured with "
              "0 in use and static, PH timeout 120 in use and configured; seed-numaph.sql)")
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
    check = server.get("S71")
    if not isinstance(check, dict):
        print("FAIL: S71 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S71 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S71 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S71 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S71 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted(NAMES):
        print("FAIL: the planted automatic soft-NUMA disabled and PH timeout rows are not exactly predicted")
        return 1
    print(f"proof: hc_reader ran S71 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(automatic soft-NUMA disabled {opts[SOFTNUMA][1]} configured with {opts[SOFTNUMA][0]} in use, waiting "
          f"for a service restart; PH timeout {opts[PH][0]} in use and configured). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option items)")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
