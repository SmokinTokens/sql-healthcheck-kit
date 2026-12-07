"""LAB ONLY: check that S70 ran as hc_reader and judged the lab server's own max text repl size and media
retention options.

lab/seed-mediarepl.sql set 'max text repl size (B)' to -1 and 'media retention' to 7 (both dynamic: in use
after RECONFIGURE). lab/run-lab.sh then reads, as sa and independent of S70, the two options in
sys.configurations as 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and passes the string here.

The proof holds only if the reader's S70 rows are exactly the rows S70's rule predicts from sa's read,
every column compared (option, value_in_use, configured, default_value, pending, note), and sa's read
shows the planted fixture. The pending and not-judged branches have offline tests only; the proof line
says so.

Usage: python3 lab/assert-mediarepl.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S70 errored, or S70 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 6
COLS = ["option", "value_in_use", "configured", "default_value", "pending", "note"]
REPL = "max text repl size (B)"
MEDIA = "media retention"
NAMES = (REPL, MEDIA)
# (default, lowest, highest) per option, from the Learn server configuration options table.
RANGES = {REPL: (65536, -1, 2147483647), MEDIA: (0, 0, 365)}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_REPL_DEFAULT = "default 65536 in use; the configured value is not in use yet"
NOTE_REPL_UNLIMITED = ("no size limit (-1) other than the data type's for LOB data one INSERT, UPDATE, WRITETEXT "
                       "or UPDATETEXT adds to a replicated or captured column; applies to transactional "
                       "replication and change data capture only; may be deliberate")
NOTE_REPL_LOW = ("below the default 65536 bytes: one INSERT, UPDATE, WRITETEXT or UPDATETEXT that adds more LOB "
                 "data than this to a replicated or captured column fails (Msg 7139); applies to transactional "
                 "replication and change data capture only; may be deliberate")
NOTE_REPL_HIGH = ("above the default 65536 bytes: one INSERT, UPDATE, WRITETEXT or UPDATETEXT can add up to this "
                  "much LOB data to a replicated or captured column; applies to transactional replication and "
                  "change data capture only; may be deliberate")
NOTE_MEDIA_DEFAULT = "default 0 (no retention) in use; the configured value is not in use yet"
NOTE_MEDIA_HEAD = "backup sets written without RETAINDAYS or EXPIREDATE expire "
NOTE_MEDIA_TAIL = (" day(s) after the backup; until then a BACKUP WITH INIT onto the same media stops instead of "
                   "overwriting them unless it uses SKIP or FORMAT, so a scheduled job that reuses a backup file "
                   "can fail; appending (NOINIT) is not stopped; may be deliberate")
NOTE_UNKNOWN = ("unknown: max text repl size (B) or media retention has no single sys.configurations row, or a "
                "value outside its documented range")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", NOTE_UNKNOWN]
# (in use, configured, is_dynamic) per option, as seed-mediarepl.sql leaves them.
SEEDED = {REPL: (-1, -1, 1), MEDIA: (7, 7, 1)}
OFFLINE = "the pending and not-judged branches are proven offline only in this run"
# sqlhc prints a canonical integer: no plus sign, no leading zero, and only -1 may be negative
# (-0, -00 and -01 are refused).
_INT = re.compile(r"(-1|0|[1-9][0-9]{0,9})\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S70" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _int(s):
    """Only -1, 0 or 1-10 ASCII digits with no leading zero, in -1..2,147,483,647."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if -1 <= v < 2**31 else None


def parse_sa(text):
    """Return {name: (in_use, cfg, dyn)} or None if malformed or a name repeats or is unknown."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    opts = {}
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 5 or parts[0] != "O" or parts[1] not in NAMES or parts[1] in opts:
            return None
        in_use, cfg = _int(parts[2]), _int(parts[3])
        if in_use is None or cfg is None or parts[4] not in ("0", "1"):
            return None
        opts[parts[1]] = (in_use, cfg, int(parts[4]))
    return opts


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def _repl_note(iu):
    if iu == 65536:
        return NOTE_REPL_DEFAULT
    if iu == -1:
        return NOTE_REPL_UNLIMITED
    return NOTE_REPL_LOW if iu < 65536 else NOTE_REPL_HIGH


def predict(opts):
    """S70's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    ok = True
    for name in NAMES:
        default, lo, hi = RANGES[name]
        got = opts.get(name)
        if got is None or not (lo <= got[0] <= hi and lo <= got[1] <= hi):
            ok = False
            continue
        iu, cfg, dyn = got
        if iu == default and cfg == default:
            continue
        if name == REPL:
            note = _repl_note(iu)
        else:
            note = NOTE_MEDIA_DEFAULT if iu == 0 else NOTE_MEDIA_HEAD + str(iu) + NOTE_MEDIA_TAIL
        rows.append([name, str(iu), str(cfg), str(default), _pending(iu, cfg, dyn), note])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' items for S70")
        return 1
    if opts != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (max text repl size -1 and media retention 7, "
              "in use and configured; seed-mediarepl.sql)")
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
    check = server.get("S70")
    if not isinstance(check, dict):
        print("FAIL: S70 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S70 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S70 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S70 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S70 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted(NAMES):
        print("FAIL: the planted max text repl size and media retention rows are not exactly predicted")
        return 1
    print(f"proof: hc_reader ran S70 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(max text repl size {opts[REPL][0]}, media retention {opts[MEDIA][0]}, in use and configured). "
          f"NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option items)")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
