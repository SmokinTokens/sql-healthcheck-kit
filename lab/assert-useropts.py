"""LAB ONLY: check that S67 ran as hc_reader and judged the lab server's own user options and remote
query timeout.

lab/seed-useropts.sql set 'remote query timeout (s)' to 0 (dynamic: in use after RECONFIGURE) and
left 'user options' at the default 0 as a control. The lab cannot plant a user options row: SQL
Server refuses any 'user options' value other than 0 while contained databases exist (Msg 12830),
and seed-contained.sql plants ContainPartial. lab/run-lab.sh then reads, as sa and independent of
S67, both options in sys.configurations as 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and
passes the string here.

The proof holds only if the reader's S67 rows are exactly the rows S67's rule predicts from sa's
read, every column compared (option, value_in_use, configured, default_value, concern, pending,
options_in_use, options_configured, note), sa's read shows the planted fixture, and the prediction
is exactly the remote query timeout row (no user options row). The whole user options branch (every
bit, pending), the remote query timeout pending branch and the not-judged branch have offline tests
only; the proof line says so.

Usage: python3 lab/assert-useropts.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S67 errored, or S67 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 9
COLS = ["option", "value_in_use", "configured", "default_value", "concern", "pending",
        "options_in_use", "options_configured", "note"]
UO, RQT = "user options", "remote query timeout (s)"
NAMES = (RQT, UO)
BIG = 2147483647
UO_MAX = 32767
# Microsoft Learn, 'Server configuration: user options': every documented bit, in bit order.
BITS = ((1, "DISABLE_DEF_CNST_CHK"), (2, "IMPLICIT_TRANSACTIONS"), (4, "CURSOR_CLOSE_ON_COMMIT"),
        (8, "ANSI_WARNINGS"), (16, "ANSI_PADDING"), (32, "ANSI_NULLS"), (64, "ARITHABORT"),
        (128, "ARITHIGNORE"), (256, "QUOTED_IDENTIFIER"), (512, "NOCOUNT"), (1024, "ANSI_NULL_DFLT_ON"),
        (2048, "ANSI_NULL_DFLT_OFF"), (4096, "CONCAT_NULL_YIELDS_NULL"), (8192, "NUMERIC_ROUNDABORT"),
        (16384, "XACT_ABORT"))
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_UO_SET = ("default SET options changed for new connections; a client driver or a SET statement can "
               "override them, so query results, plan reuse and use of indexed views or filtered indexes can "
               "differ from what applications expect; may be deliberate")
NOTE_UO_PENDING = "0 in use; the configured value is not in use yet"
NOTE_RQT_ZERO = ("remote query timeout 0: remote queries and remote procedure calls this server sends never time "
                 "out, unless a linked server sets its own query timeout; the default is 600 seconds; may be "
                 "deliberate for long remote work")
NOTE_RQT_PENDING = "time-out in use; the configured 0 (no time-out) is not in use yet"
NOTE_UNKNOWN = ("unknown: user options or remote query timeout (s) has no sys.configurations row, more than one "
                "row, or a value outside its documented range")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown",
               "unknown", NOTE_UNKNOWN]
# (in use, configured, is_dynamic) per option, as seed-useropts.sql leaves them.
# user options stays 0: SQL Server refuses another value while contained databases exist (Msg 12830).
SEEDED = {UO: (0, 0, 1), RQT: (0, 0, 1)}
OFFLINE = ("the user options branch (SQL Server requires user options 0 while contained databases exist, "
           "so the lab cannot set it), the pending and the not-judged branches are proven offline only in "
           "this run")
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
    # json.load keeps the last of repeated keys, so a duplicate "S67" or "rows" could hide an error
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


def decode(v):
    """The options_* column: documented bit names in bit order, '; '-separated, 'none' for 0."""
    if v == 0:
        return "none"
    return "; ".join(name for bit, name in BITS if v & bit)


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def predict(opts):
    """S67's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    uo, rqt = opts.get(UO), opts.get(RQT)
    uo_ok = uo is not None and 0 <= uo[0] <= UO_MAX and 0 <= uo[1] <= UO_MAX
    rqt_ok = rqt is not None and 0 <= rqt[0] <= BIG and 0 <= rqt[1] <= BIG
    if rqt_ok:
        iu, cfg, dyn = rqt
        if iu == 0 or cfg == 0:
            rows.append([RQT, str(iu), str(cfg), "600", "low", _pending(iu, cfg, dyn), "n/a", "n/a",
                         NOTE_RQT_ZERO if iu == 0 else NOTE_RQT_PENDING])
    if uo_ok:
        iu, cfg, dyn = uo
        if iu != 0 or cfg != 0:
            rows.append([UO, str(iu), str(cfg), "0", "medium", _pending(iu, cfg, dyn), decode(iu), decode(cfg),
                         NOTE_UO_SET if iu != 0 else NOTE_UO_PENDING])
    if not (uo_ok and rqt_ok):
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' items for S67 options")
        return 1
    if opts != SEEDED:
        print("FAIL: sa's read does not show the seeded fixture (remote query timeout 0 and user options 0 "
              "in use and configured; seed-useropts.sql)")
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
    check = server.get("S67")
    if not isinstance(check, dict):
        print("FAIL: S67 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S67 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S67 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S67 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S67 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if [r[0] for r in want] != [RQT]:
        print("FAIL: the prediction is not exactly the planted remote query timeout row")
        return 1
    print(f"proof: hc_reader ran S67 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(remote query timeout {opts[RQT][0]} in use and configured, concern low; no user options row, "
          f"user options {opts[UO][0]} in use and configured). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|<option>|<in use>|<configured>|<is_dynamic>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
