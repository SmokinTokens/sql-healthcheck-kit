"""LAB ONLY: check that S64 ran as hc_reader and judged the lab server's own tuning options.

lab/seed-tuning.sql set 'network packet size (B)' to 8192 (dynamic: in use) and configured
'user connections' 500 (static: the default 0 stays in use without a restart), and left query
governor cost limit, query wait, min memory per query and index create memory at their defaults
(negative controls). lab/run-lab.sh then reads, as sa and independent of S64, the six options in
sys.configurations as 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S64 rows are exactly the rows S64's rule predicts from sa's
read, every column compared (option, value_in_use, configured, default_value, concern, pending,
note), and the two planted rows are among them. The query governor, query wait, min memory per
query, index create memory, in-use user connections and not-judged branches have offline tests
only; the proof line says so.

Usage: python3 lab/assert-tuning.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S64 errored, or S64 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 7
COLS = ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"]
DEFAULTS = {
    "index create memory (KB)": 0,
    "min memory per query (KB)": 1024,
    "network packet size (B)": 4096,
    "query governor cost limit": 0,
    "query wait (s)": -1,
    "user connections": 0,
}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_DEFAULT_IN_USE = "default in use; the configured value is not in use yet"
NOTES = {
    "network packet size (B)": ("packet size differs from the default 4096 bytes; Microsoft says the default "
                                "is best for most applications, and clients can request their own size"),
    "query governor cost limit": ("query governor on: a query whose estimated cost is above this value is not "
                                  "allowed to run (SET QUERY_GOVERNOR_COST_LIMIT changes it for one connection)"),
    "query wait (s)": ("fixed wait in seconds for query memory instead of the default -1 (25 times the "
                       "estimated query cost); Microsoft does not recommend changing it"),
    "min memory per query (KB)": ("minimum memory grant differs from the default 1024 KB; Microsoft warns that "
                                  "too high a value, especially on a busy server, can make queries wait for memory"),
    "index create memory (KB)": ("fixed initial memory for index-creation sorts instead of the default 0 "
                                 "(self-configuring); Microsoft says the default usually works"),
    "user connections": ("connection cap: once this many user connections are open, new connections get an "
                         "error until one closes; the default 0 allows the maximum 32,767"),
}
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown",
               "unknown: network packet size, query governor cost limit, query wait, min memory per query, "
               "index create memory or user connections has no sys.configurations row"]
SEEDED = {"network packet size (B)": (8192, 8192), "user connections": (0, 500)}
OFFLINE = ("the query governor, query wait, min memory per query, index create memory, in-use user "
           "connections and not-judged branches are proven offline only in this run")
_INT = re.compile(r"-?[0-9]{1,10}\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S64" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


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
        if len(parts) != 5 or parts[0] != "O" or parts[1] not in DEFAULTS or parts[1] in out:
            return None
        in_use, cfg = _int(parts[2]), _int(parts[3])
        if in_use is None or cfg is None or parts[4] not in ("0", "1"):
            return None
        out[parts[1]] = (in_use, cfg, int(parts[4]))
    return out


def predict(opts):
    """S64's rule applied to sa's read: the expected rows, in option-name order."""
    rows = []
    for name, (in_use, cfg, dyn) in opts.items():
        default = DEFAULTS[name]
        if in_use == default and cfg == in_use:
            continue
        pending = PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)
        rows.append([name, str(in_use), str(cfg), str(default),
                     "medium" if name == "user connections" else "low", pending,
                     NOTE_DEFAULT_IN_USE if in_use == default else NOTES[name]])
    if any(name not in opts for name in DEFAULTS):
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' items for S64 options")
        return 1
    if any(name not in opts for name in DEFAULTS):
        print("FAIL: sa's read lacks an S64 option; the lab expects all six")
        return 1
    for name, (in_use, cfg) in SEEDED.items():
        if opts[name][:2] != (in_use, cfg):
            print(f"FAIL: sa's read does not show {name} {in_use} in use and {cfg} configured (seed-tuning.sql)")
            return 1
    drift = [n for n, (in_use, cfg, _) in opts.items()
             if n not in SEEDED and (in_use != DEFAULTS[n] or cfg != DEFAULTS[n])]
    if drift:
        print(f"FAIL: control option(s) not at the default in use and configured in sa's read: {', '.join(drift)}")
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
    check = server.get("S64")
    if not isinstance(check, dict):
        print("FAIL: S64 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S64 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S64 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S64 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S64 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted(SEEDED):
        print("FAIL: the planted network packet size and user connections rows are not exactly predicted")
        return 1
    pk, uc = opts["network packet size (B)"], opts["user connections"]
    print(f"proof: hc_reader ran S64 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(network packet size {pk[0]} in use, {pk[1]} configured; user connections {uc[0]} in use, "
          f"{uc[1]} configured, waiting for a restart; the other options are controls at their defaults). "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|<option>|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
