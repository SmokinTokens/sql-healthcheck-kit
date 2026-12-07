"""LAB ONLY: check that S65 ran as hc_reader and judged the lab server's own blocked process threshold.

lab/seed-bpt.sql set 'blocked process threshold (s)' to 3 (dynamic: in use after RECONFIGURE).
lab/run-lab.sh then reads, as sa and independent of S65, the option as
'BPT|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S65 rows are exactly the rows S65's rule predicts from sa's
read, every column compared (bpt_in_use, bpt_configured, default_value, concern, pending, note),
and sa's read shows the planted fixture (3 in use and configured, dynamic). The 5-or-more (low),
pending and not-judged branches have offline tests only; the proof line says so.

Usage: python3 lab/assert-bpt.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S65 errored, or S65 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 6
COLS = ["bpt_in_use", "bpt_configured", "default_value", "concern", "pending", "note"]
MAX = 86400
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_OFF_IN_USE = "off (0) in use; the configured value is not in use yet"
NOTE_LOW_VALUE = ("on below 5 seconds: blocked process reports for tasks blocked this long; Microsoft "
                  "recommends 0 (off) or 5 seconds or more, as low values can greatly increase the number "
                  "of reports")
NOTE_ON = ("on: blocked process reports for tasks blocked at least this long; often set on purpose so an "
           "Extended Events session, trace or alert can collect them")
NOTE_UNKNOWN = ("unknown: no blocked process threshold (s) value in sys.configurations, or a value "
                "outside 0-86400")
UNKNOWN_ROW = ["unknown", "unknown", "0", "unknown", "unknown", NOTE_UNKNOWN]
SEEDED = (3, 3, 1)  # in use, configured, is_dynamic
OFFLINE = "the 5-or-more, pending and not-judged branches are proven offline only in this run"
_INT = re.compile(r"[0-9]{1,5}\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S65" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _secs(s):
    """Only 1-5 ASCII digits in 0..86400 (the documented range)."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if 0 <= v <= MAX else None


def parse_sa(text):
    """Return (in_use, configured, is_dynamic) or None if malformed."""
    if not isinstance(text, str) or not text.startswith("BPT|") or not text.endswith(";") \
            or text.count(";") != 1:
        return None
    parts = text[:-1].split("|")
    if len(parts) != 4:
        return None
    in_use, cfg = _secs(parts[1]), _secs(parts[2])
    if in_use is None or cfg is None or parts[3] not in ("0", "1"):
        return None
    return in_use, cfg, int(parts[3])


def predict(in_use, cfg, dyn):
    """S65's rule applied to sa's read: the expected rows."""
    if not (0 <= in_use <= MAX and 0 <= cfg <= MAX):
        return [list(UNKNOWN_ROW)]
    if in_use == 0 and cfg == 0:
        return []
    concern = "medium" if 1 <= in_use <= 4 or 1 <= cfg <= 4 else "low"
    pending = PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)
    if in_use == 0:
        note = NOTE_OFF_IN_USE
    elif in_use < 5:
        note = NOTE_LOW_VALUE
    else:
        note = NOTE_ON
    return [[str(in_use), str(cfg), "0", concern, pending, note]]


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'BPT|<in use>|<configured>|<is_dynamic>;' with values 0-86400")
        return 1
    if parsed != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (3 in use and configured, dynamic; "
              "seed-bpt.sql)")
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
    check = server.get("S65")
    if not isinstance(check, dict):
        print("FAIL: S65 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S65 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S65 expected rows of {WIDTH} strings")
        return 1
    want = predict(*parsed)
    if len(rows) != len(want):
        print(f"FAIL: S65 listed {len(rows)} row(s); sa's read predicts {len(want)}")
        return 1
    if want:
        diff = [COLS[i] for i in range(WIDTH) if rows[0][i] != want[0][i]]
        if diff:
            print(f"FAIL: S65 row differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S65 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(blocked process threshold {parsed[0]} s in use, {parsed[1]} s configured, concern medium). "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('BPT|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
