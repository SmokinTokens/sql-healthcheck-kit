"""LAB ONLY: check that S55 ran as hc_reader and judged the lab server's own backup checksum default.

lab/run-lab.sh reads, as sa and independent of S55, the option as
'BC|<value_in_use>|<value>;' and passes it here. S55 needs no seed: the option belongs to the
server and the lab never changes it, so a fresh container keeps the default 0 (off) and the
reader must list the one 'off' row. A seed that changed it would change server state.

The proof holds only if the reader's S55 rows are exactly the rows S55's rule predicts from sa's
read, every column compared (bc_in_use, bc_configured, note). The pending-RECONFIGURE branches
and the not-judged branch have offline tests only; the proof line says so.

Usage: python3 lab/assert-bcdefault.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S55 errored, or S55 did not match the prediction.
"""
import json
import math
import sys

WIDTH = 3
COLS = ["bc_in_use", "bc_configured", "note"]
NOTE_OFF = ("off: a backup that does not say WITH CHECKSUM may skip page-checksum verification "
            "(compressed backups use CHECKSUM by default; trace flag 3023 is not checked)")
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_ON_PENDING_OFF = "on now; configured off, the default turns off at the next RECONFIGURE"
OFFLINE = "the pending-RECONFIGURE and not-judged branches are proven offline only in this run"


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
    """Return (in_use, configured) or None if malformed. Only ASCII '0' or '1' values."""
    if not isinstance(text, str) or not text.startswith("BC|") or not text.endswith(";") \
            or text.count(";") != 1:
        return None
    parts = text[:-1].split("|")
    if len(parts) != 3:
        return None
    in_use, cfg = _bit(parts[1]), _bit(parts[2])
    if in_use is None or cfg is None:
        return None
    return in_use, cfg


def predict(in_use, cfg):
    """S55's rule applied to sa's read: the expected rows."""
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
        print("FAIL: SA_READ is not 'BC|<in use>|<configured>;' with 0 or 1 values")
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
    check = server.get("S55")
    if not isinstance(check, dict):
        print("FAIL: S55 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S55 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S55 expected rows of {WIDTH} strings")
        return 1
    want = predict(*parsed)
    if len(rows) != len(want):
        print(f"FAIL: S55 listed {len(rows)} row(s); sa's read predicts {len(want)}")
        return 1
    if want:
        diff = [COLS[i] for i in range(WIDTH) if rows[0][i] != want[0][i]]
        if diff:
            print(f"FAIL: S55 row differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S55 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(backup checksum default {parsed[0]} in use, {parsed[1]} configured). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('BC|<in use>|<configured>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
