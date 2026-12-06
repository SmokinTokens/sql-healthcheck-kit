"""LAB ONLY: check that S51 ran as hc_reader and judged the planted default trace setting.

lab/seed-dtrace.sql turns 'default trace enabled' off (0 in use and configured).
lab/run-lab.sh reads, as sa and after the reader's run, the option as
'DT|<value_in_use>|<value>;' and passes it here.

The proof holds only if:
  * sa's read shows the fixture exactly as planted (0 in use, 0 configured), and
  * the reader's S51 rows are exactly the rows S51's rule predicts from sa's read, every
    column compared (dt_in_use, dt_configured, note): one row, off.

Usage: python3 lab/assert-dtrace.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S51 errored, or the planted setting was misjudged.
"""
import json
import math
import sys

WIDTH = 3
COLS = ["dt_in_use", "dt_configured", "note"]
NOTE_OFF = "off: the default trace is not recording; the built-in default is 1 (on)"
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_ON_PENDING_OFF = "on now; configured off, the default trace stops at the next RECONFIGURE"


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _bit(s):
    return int(s) if s in ("0", "1") else None


def parse_sa(text):
    """Return (in_use, configured) or None if malformed."""
    if not text or not text.startswith("DT|") or not text.endswith(";") or text.count(";") != 1:
        return None
    parts = text[:-1].split("|")
    if len(parts) != 3:
        return None
    in_use, cfg = _bit(parts[1]), _bit(parts[2])
    if in_use is None or cfg is None:
        return None
    return in_use, cfg


def predict(in_use, cfg):
    """S51's rule applied to sa's read: the expected rows."""
    if in_use == 0 and cfg == 0:
        return [["0", "0", NOTE_OFF]]
    if in_use == 0:
        return [["0", str(cfg), NOTE_OFF_PENDING_ON]]
    if cfg != in_use:
        return [[str(in_use), str(cfg), NOTE_ON_PENDING_OFF]]
    return []


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'DT|<in use>|<configured>;' with 0 or 1 values")
        return 1
    if parsed != (0, 0):
        print("FAIL: sa's read of default trace enabled is not 0 in use and 0 configured as planted")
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
    check = server.get("S51")
    if not isinstance(check, dict):
        print("FAIL: S51 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S51 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S51 expected rows of {WIDTH} strings")
        return 1
    want = predict(*parsed)
    if len(rows) != len(want):
        print(f"FAIL: S51 listed {len(rows)} row(s); sa's read predicts {len(want)}")
        return 1
    diff = [COLS[i] for i in range(WIDTH) if rows[0][i] != want[0][i]]
    if diff:
        print(f"FAIL: S51 row differs from sa's read in: {', '.join(diff)}")
        return 1
    print("proof: hc_reader ran S51 and listed exactly the 1 row sa's read predicts "
          "(default trace enabled 0 in use and configured)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
