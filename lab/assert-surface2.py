"""LAB ONLY: check that S57 ran as hc_reader and judged the lab server's own surface-area options.

lab/seed-dbmailxps.sql turned 'Database Mail XPs' on and left 'external scripts enabled' and
'polybase enabled' off (negative controls); 'remote access' stays as the container has it
(default 1). lab/run-lab.sh then reads, as sa and independent of S57, every S57 option present in
sys.configurations as 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S57 rows are exactly the rows S57's rule predicts from sa's
read, every column compared (option, value_in_use, configured, default_value, concern, pending,
note), and the planted 'Database Mail XPs' row is among them. The external scripts, PolyBase,
pending and not-judged branches have offline tests only; the proof line says so.

Usage: python3 lab/assert-surface2.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S57 errored, or S57 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 7
COLS = ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"]
CORE = ("Database Mail XPs", "remote access")
OPTIONAL = ("external scripts enabled", "polybase enabled")
CONTROLS = OPTIONAL
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_OFF_IN_USE = "off in use; configured on, not in use yet"
NOTE_EXT = ("on: callers with permission can run R, Python or other language scripts from T-SQL "
            "(sp_execute_external_script) when Machine Learning Services or Language Extensions is installed")
NOTE_MAIL = "on: Database Mail can send mail from this server; Agent alerts and job notifications often use it"
NOTE_REMOTE = ("on (the default 1): deprecated remote stored procedure calls between SQL Server instances "
               "are allowed; linked servers and log shipping status reports can need it")
NOTE_POLYBASE = "on: PolyBase can query external data sources from T-SQL"
UNKNOWN_NOTE = "unknown: Database Mail XPs or remote access has no sys.configurations row"
SEEDED = "Database Mail XPs"
OFFLINE = ("the external scripts, PolyBase, pending and not-judged branches are proven offline only "
           "in this run")
_INT = re.compile(r"-?[0-9]{1,10}\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _int(s):
    """Only ASCII digits with an optional '-', 1-10 digits, in the int range."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if -2**31 <= v < 2**31 else None


def parse_sa(text):
    """Return {name: (in_use, cfg, dyn)} or None if malformed or a name repeats/is unknown."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    out = {}
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 5 or parts[0] != "O" or parts[1] not in CORE + OPTIONAL or parts[1] in out:
            return None
        in_use, cfg = _int(parts[2]), _int(parts[3])
        if in_use is None or cfg is None or parts[4] not in ("0", "1"):
            return None
        out[parts[1]] = (in_use, cfg, int(parts[4]))
    return out


def note(name, in_use):
    if in_use == 0:
        return NOTE_OFF_IN_USE
    if name == "external scripts enabled":
        return NOTE_EXT
    if name == "Database Mail XPs":
        return NOTE_MAIL
    if name == "remote access":
        return NOTE_REMOTE
    return NOTE_POLYBASE


def predict(opts):
    """S57's rule applied to sa's read: the expected rows, in option-name order."""
    rows = []
    for name, (in_use, cfg, dyn) in opts.items():
        if in_use == 0 and cfg == 0:
            continue
        pending = PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)
        rows.append([name, str(in_use), str(cfg), "1" if name == "remote access" else "0",
                     "medium" if name == "external scripts enabled" else "low", pending, note(name, in_use)])
    if any(name not in opts for name in CORE):
        rows.append(["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown",
                     UNKNOWN_NOTE])
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' items for S57 options")
        return 1
    if any(name not in opts for name in CORE):
        print("FAIL: sa's read lacks Database Mail XPs or remote access; the lab expects both")
        return 1
    if opts[SEEDED][:2] != (1, 1):
        print("FAIL: sa's read does not show Database Mail XPs 1 in use and configured (seed-dbmailxps.sql)")
        return 1
    drift = [n for n in CONTROLS if n in opts and opts[n][:2] != (0, 0)]
    if drift:
        print(f"FAIL: control option(s) not 0 in use and configured in sa's read: {', '.join(drift)}")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, parse_constant=_reject_constant, parse_float=_finite_float)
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
    check = server.get("S57")
    if not isinstance(check, dict):
        print("FAIL: S57 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S57 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S57 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S57 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S57 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if SEEDED not in [r[0] for r in want]:
        print("FAIL: the planted Database Mail XPs row is not predicted")
        return 1
    ra_in_use, ra_cfg, _ = opts["remote access"]
    print(f"proof: hc_reader ran S57 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(Database Mail XPs on; remote access {ra_in_use} in use, {ra_cfg} configured, as the container has it; "
          f"external scripts enabled and polybase enabled are controls at 0 where present). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|<option>|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
