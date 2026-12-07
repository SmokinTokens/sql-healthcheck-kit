"""LAB ONLY: check that S66 ran as hc_reader and judged the lab server's own min server memory and
cursor threshold.

lab/seed-minmem.sql set 'min server memory (MB)' to 512 and 'cursor threshold' to 1000 (both
dynamic: in use after RECONFIGURE) and left 'max server memory (MB)' at the default 2147483647.
lab/run-lab.sh then reads, as sa and independent of S66, the three options in sys.configurations
as 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S66 rows are exactly the rows S66's rule predicts from sa's
read, every column compared (option, value_in_use, configured, default_value, max_memory_in_use,
max_memory_configured, concern, pending, note), and sa's read shows the planted fixture. The
near-max (medium), pending, cursor threshold 0 and not-judged branches have offline tests only;
the proof line says so.

Usage: python3 lab/assert-minmem.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S66 errored, or S66 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 9
COLS = ["option", "value_in_use", "configured", "default_value", "max_memory_in_use",
        "max_memory_configured", "concern", "pending", "note"]
MIN, MAX, CT = "min server memory (MB)", "max server memory (MB)", "cursor threshold"
NAMES = (CT, MAX, MIN)
BIG = 2147483647
MIN_DEFAULT_IN_USE = (0, 8, 16)  # Learn: the default configured 0 may show as 8 or 16 in value_in_use
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_NEAR = ("minimum equal to or within 10% of max server memory (in use or configured): if applied and "
             "reached, SQL Server does not free memory below the minimum, so it can give back little memory; "
             "Microsoft does not recommend setting them the same or near the same; actual memory pressure is "
             "not checked")
NOTE_MIN_DEFAULT = ("configured value not in use yet; the value in use (0, 8 or 16) is the default or "
                    "a very small minimum")
NOTE_MIN_SET = ("minimum set: SQL Server is not guaranteed to reach it, but once reached it does not free memory "
                "below it unless the value is lowered; often set on purpose, for example on a virtual machine or "
                "with several instances")
NOTE_CT_DEFAULT = "default -1 in use; the configured value is not in use yet"
NOTE_CT_ZERO = ("cursor threshold 0: every API server cursor keyset is built asynchronously; Microsoft says small "
                "result sets are better built synchronously")
NOTE_CT_SET = ("API server cursor keysets estimated above this many rows are built asynchronously; Microsoft says "
               "not to set it too low, as small result sets are better built synchronously; may be deliberate")
NOTE_UNKNOWN = ("unknown: min server memory (MB), max server memory (MB) or cursor threshold has no "
                "sys.configurations row, or a value outside its documented range")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown",
               "unknown", NOTE_UNKNOWN]
# (in use, configured, is_dynamic) per option, as seed-minmem.sql leaves them.
SEEDED = {MIN: (512, 512, 1), CT: (1000, 1000, 1), MAX: (BIG, BIG, 1)}
OFFLINE = ("the near-max (medium), pending, cursor threshold 0 and not-judged branches are proven offline "
           "only in this run")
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
    # json.load keeps the last of repeated keys, so a duplicate "S66" or "rows" could hide an error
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
        if len(parts) != 5 or parts[0] != "O" or parts[1] not in NAMES or parts[1] in out:
            return None
        in_use, cfg = _int(parts[2]), _int(parts[3])
        if in_use is None or cfg is None or parts[4] not in ("0", "1"):
            return None
        out[parts[1]] = (in_use, cfg, int(parts[4]))
    return out


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def predict(opts):
    """S66's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    mn, mx, ct = opts.get(MIN), opts.get(MAX), opts.get(CT)
    mn_ok = mn is not None and 0 <= mn[0] <= BIG and 0 <= mn[1] <= BIG
    mx_ok = mx is not None and 16 <= mx[0] <= BIG and (mx[1] == 0 or 16 <= mx[1] <= BIG)
    ct_ok = ct is not None and -1 <= ct[0] <= BIG and -1 <= ct[1] <= BIG
    if mn_ok and mx_ok:
        iu, cfg, dyn = mn
        if cfg != 0 or iu not in MIN_DEFAULT_IN_USE:
            mx_cfg_eff = BIG if mx[1] == 0 else mx[1]
            default = cfg == 0 and iu in MIN_DEFAULT_IN_USE
            near = (not default and iu * 10 >= mx[0] * 9) or \
                   (cfg != 0 and cfg * 10 >= mx_cfg_eff * 9)
            if cfg == iu or (cfg == 0 and iu in MIN_DEFAULT_IN_USE):
                pending = PENDING_NONE
            else:
                pending = _pending(iu, cfg, dyn)
            if near:
                note = NOTE_NEAR
            elif iu in MIN_DEFAULT_IN_USE and cfg != iu:
                note = NOTE_MIN_DEFAULT
            else:
                note = NOTE_MIN_SET
            rows.append([MIN, str(iu), str(cfg), "0", str(mx[0]), str(mx[1]), "medium" if near else "low",
                         pending, note])
    if ct_ok:
        iu, cfg, dyn = ct
        if iu != -1 or cfg != -1:
            note = NOTE_CT_DEFAULT if iu == -1 else (NOTE_CT_ZERO if iu == 0 else NOTE_CT_SET)
            rows.append([CT, str(iu), str(cfg), "-1", "n/a", "n/a", "low", _pending(iu, cfg, dyn), note])
    if not (mn_ok and mx_ok and ct_ok):
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' items for S66 options")
        return 1
    if opts != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (min server memory 512 and cursor threshold "
              "1000 in use and configured, max server memory at the default; seed-minmem.sql)")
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
    check = server.get("S66")
    if not isinstance(check, dict):
        print("FAIL: S66 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S66 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S66 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S66 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S66 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted([MIN, CT]):
        print("FAIL: the planted min server memory and cursor threshold rows are not exactly predicted")
        return 1
    print(f"proof: hc_reader ran S66 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(min server memory {opts[MIN][0]} MB in use and configured, concern low, max server memory "
          f"{opts[MAX][0]}; cursor threshold {opts[CT][0]} in use and configured, concern low). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|<option>|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
