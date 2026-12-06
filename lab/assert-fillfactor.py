"""LAB ONLY: check that S58 ran as hc_reader and judged the lab server's own default fill factor.

lab/seed-fillfactor.sql configured 'fill factor (%)' to 90. The option is static and the lab never
restarts, so the default 0 stays in use. lab/run-lab.sh then reads, as sa and independent of S58,
the option as 'FF|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S58 rows are exactly the rows S58's rule predicts from sa's
read, every column compared (ff_in_use, ff_configured, default_value, pending, note), and sa's
read shows the planted fixture (90 configured, 0 in use, static). The 'below 100 in use' branches
need a restart and, with the not-judged branch, have offline tests only; the proof line says so.

Usage: python3 lab/assert-fillfactor.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S58 errored, or S58 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 5
COLS = ["ff_in_use", "ff_configured", "default_value", "pending", "note"]
FULL = (0, 100)
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_FULL_IN_USE = "full pages (0 or 100) in use; the configured lower default is not in use yet"
NOTE_BACK_TO_FULL = "below 100 in use; configured back to full pages (0 or 100), not in use yet"
NOTE_LOW = ("below 100 in use: an index created or rebuilt without its own FILLFACTOR leaves free "
            "space on each leaf page, so it can need more pages, reads and memory")
SEEDED = (0, 90, 0)  # in use, configured, is_dynamic
OFFLINE = "the below-100-in-use and not-judged branches are proven offline only in this run"
_INT = re.compile(r"[0-9]{1,3}\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _pct(s):
    """Only 1-3 ASCII digits in 0..100 (the documented fill factor range)."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if 0 <= v <= 100 else None


def parse_sa(text):
    """Return (in_use, configured, is_dynamic) or None if malformed."""
    if not isinstance(text, str) or not text.startswith("FF|") or not text.endswith(";") \
            or text.count(";") != 1:
        return None
    parts = text[:-1].split("|")
    if len(parts) != 4:
        return None
    in_use, cfg = _pct(parts[1]), _pct(parts[2])
    if in_use is None or cfg is None or parts[3] not in ("0", "1"):
        return None
    return in_use, cfg, int(parts[3])


def predict(in_use, cfg, dyn):
    """S58's rule applied to sa's read: the expected rows."""
    if in_use in FULL and cfg in FULL:
        return []
    pending = PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)
    if in_use in FULL:
        note = NOTE_FULL_IN_USE
    elif cfg in FULL:
        note = NOTE_BACK_TO_FULL
    else:
        note = NOTE_LOW
    return [[str(in_use), str(cfg), "0", pending, note]]


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'FF|<in use>|<configured>|<is_dynamic>;' with values 0-100")
        return 1
    if parsed != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (0 in use, 90 configured, static; "
              "seed-fillfactor.sql)")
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
    check = server.get("S58")
    if not isinstance(check, dict):
        print("FAIL: S58 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S58 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S58 expected rows of {WIDTH} strings")
        return 1
    want = predict(*parsed)
    if len(rows) != len(want):
        print(f"FAIL: S58 listed {len(rows)} row(s); sa's read predicts {len(want)}")
        return 1
    if want:
        diff = [COLS[i] for i in range(WIDTH) if rows[0][i] != want[0][i]]
        if diff:
            print(f"FAIL: S58 row differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S58 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(fill factor {parsed[0]} in use, {parsed[1]} configured, waiting for a restart). "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('FF|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
