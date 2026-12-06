"""LAB ONLY: check that S56 ran as hc_reader and judged the lab server's own legacy engine options.

lab/seed-workers.sql configured 'max worker threads' to 512 and left priority boost, lightweight
pooling and the affinity masks at 0 (negative controls). lab/run-lab.sh then reads, as sa and
independent of S56, every S56 option present in sys.configurations as
'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S56 rows are exactly the rows S56's rule predicts from sa's
read, every column compared (option, value_in_use, configured, default_value, concern, pending,
note), and the planted 'max worker threads' row is among them. The medium-concern branches
(priority boost, lightweight pooling), the affinity branches and the not-judged branch have
offline tests only; the proof line says so.

Usage: python3 lab/assert-legacyopts.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S56 errored, or S56 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 7
COLS = ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"]
CORE = ("priority boost", "lightweight pooling", "max worker threads", "affinity mask", "affinity I/O mask")
OPTIONAL = ("affinity64 mask", "affinity64 I/O mask")
MEDIUM = ("priority boost", "lightweight pooling")
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_DEFAULT_IN_USE = "default 0 in use; the configured value is not in use yet"
NOTE_PRIORITY = "on: Microsoft says it can interfere with smooth server functioning and is deprecated"
NOTE_FIBER = ("on (fiber mode): Microsoft recommends avoiding it in any version "
              "(stability and compatibility issues)")
NOTE_WORKERS = "fixed worker thread limit; the default 0 lets SQL Server size it at startup"
NOTE_CPU = "CPU affinity set; Microsoft says the default affinity is best in most cases"
NOTE_IO = "I/O affinity set; Microsoft says the default affinity is best in most cases"
SEEDED = ("max worker threads", 512)
OFFLINE = ("the priority boost, lightweight pooling, affinity and not-judged branches are proven "
           "offline only in this run")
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
        return NOTE_DEFAULT_IN_USE
    if name == "priority boost":
        return NOTE_PRIORITY
    if name == "lightweight pooling":
        return NOTE_FIBER
    if name == "max worker threads":
        return NOTE_WORKERS
    if name in ("affinity mask", "affinity64 mask"):
        return NOTE_CPU
    return NOTE_IO


def predict(opts):
    """S56's rule applied to sa's read: the expected rows, in option-name order."""
    rows = []
    for name, (in_use, cfg, dyn) in opts.items():
        if in_use == 0 and cfg == in_use:
            continue
        pending = PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)
        rows.append([name, str(in_use), str(cfg), "0", "medium" if name in MEDIUM else "low", pending,
                     note(name, in_use)])
    if any(name not in opts for name in CORE):
        rows.append(["(sys.configurations)", "unknown", "unknown", "0", "unknown", "unknown",
                     "unknown: priority boost, lightweight pooling, max worker threads, affinity mask or "
                     "affinity I/O mask has no sys.configurations row"])
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' items for S56 options")
        return 1
    if any(name not in opts for name in CORE):
        print("FAIL: sa's read lacks a core S56 option; the lab expects all five")
        return 1
    if opts[SEEDED[0]][1] != SEEDED[1]:
        print("FAIL: sa's read does not show max worker threads configured 512 (seed-workers.sql)")
        return 1
    drift = [n for n, (in_use, cfg, _) in opts.items() if n != SEEDED[0] and (in_use != 0 or cfg != 0)]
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
    check = server.get("S56")
    if not isinstance(check, dict):
        print("FAIL: S56 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S56 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S56 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S56 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S56 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if SEEDED[0] not in [r[0] for r in want]:
        print("FAIL: the planted max worker threads row is not predicted")
        return 1
    in_use, cfg, _ = opts[SEEDED[0]]
    print(f"proof: hc_reader ran S56 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(max worker threads {in_use} in use, {cfg} configured; the other options are controls at 0). "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|<option>|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
