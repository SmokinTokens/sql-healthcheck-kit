"""LAB ONLY: check that S73 ran as hc_reader and judged the lab server's own allow polybase export and
hadoop connectivity options.

lab/seed-polyexport.sql configured 'allow polybase export' 1 and ran RECONFIGURE (a dynamic option is
then in use; a static one keeps the default 0 in use, pending a restart). 'hadoop connectivity' is a
control: absent on this build, or 0 in use and configured. lab/run-lab.sh then reads, as sa and
independent of S73, the two options in sys.configurations as
'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' items (ordered by name) followed by
one 'E;' end marker, and passes the string here. The valid range of each option is that row's own
minimum and maximum, never a hard-coded number.

The proof holds only if the reader's S73 rows are exactly the rows S73's rule predicts from sa's read,
every column compared (option, value_in_use, configured, default_value, concern, pending, note), and sa's
read shows the planted fixture. The not-judged branch, a listed hadoop connectivity row and a pending
value have offline tests only; the proof line says so.

Usage: python3 lab/assert-polyexport.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S73 errored, or S73 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 7
COLS = ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"]
EXPORT = "allow polybase export"
HADOOP = "hadoop connectivity"
NAMES = (EXPORT, HADOOP)
CONCERN = {EXPORT: "medium", HADOOP: "low"}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_EXPORT_OFF = "off (0) in use; configured on, not in use yet"
NOTE_EXPORT_ON = ("on: PolyBase export is allowed, a path for data to leave this server; on SQL Server 2022 and "
                  "later, CREATE EXTERNAL TABLE AS SELECT (CETAS) can write query results to CSV or Parquet files "
                  "at an external data source, and on SQL Server 2019 and earlier, data can be exported to Hadoop "
                  "or Azure Blob Storage through external tables; callers also need the documented CETAS "
                  "permissions; may be deliberate")
NOTE_HADOOP_OFF = "off (0) in use; a configured value is not in use yet"
NOTE_HADOOP_HEAD = "hadoop connectivity "
NOTE_HADOOP_TAIL = (" in use (default 0): the value selects which Hadoop or Azure Blob Storage data source types "
                    "PolyBase may connect to, so a Hadoop-type external data source was likely set up; Microsoft "
                    "says Hadoop is no longer supported in PolyBase from SQL Server 2022, and that a change needs "
                    "RECONFIGURE and then a SQL Server service restart before the run value is accurate; may be "
                    "deliberate")
NOTE_UNKNOWN = ("unknown: allow polybase export has no single sys.configurations row, or hadoop connectivity has "
                "more than one, or a value is outside the minimum and maximum on its own row, or no is_dynamic "
                "0 or 1")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", NOTE_UNKNOWN]
OFFLINE = ("the not-judged branch, a listed hadoop connectivity row and a pending value are proven offline only "
           "in this run")
# Both options, their minimum and maximum are nonnegative, and sqlcmd prints a canonical integer: no sign,
# no leading zero.
_INT = re.compile(r"(0|[1-9][0-9]{0,9})\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S73" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _int(s):
    """Only 1-10 ASCII digits, no sign and no leading zero, in 0..2,147,483,647."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if 0 <= v < 2**31 else None


def parse_sa(text):
    """Return {name: (in_use, cfg, dyn, minimum, maximum)} or None if malformed, a name repeats or is
    unknown, or the single trailing 'E' end marker is missing."""
    if not isinstance(text, str) or not text.endswith("E;"):
        return None
    body = text[:-2]
    if body and not body.endswith(";"):
        return None
    opts = {}
    for item in (body[:-1].split(";") if body else []):
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "O" or parts[1] not in NAMES or parts[1] in opts:
            return None
        in_use, cfg, lo, hi = _int(parts[2]), _int(parts[3]), _int(parts[5]), _int(parts[6])
        if in_use is None or cfg is None or lo is None or hi is None or parts[4] not in ("0", "1"):
            return None
        opts[parts[1]] = (in_use, cfg, int(parts[4]), lo, hi)
    return opts


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def _note(name, iu):
    if name == EXPORT:
        return NOTE_EXPORT_OFF if iu == 0 else NOTE_EXPORT_ON
    return NOTE_HADOOP_OFF if iu == 0 else NOTE_HADOOP_HEAD + str(iu) + NOTE_HADOOP_TAIL


def predict(opts):
    """S73's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1).
    allow polybase export is required; hadoop connectivity is optional (no row lists nothing)."""
    rows = []
    ok = EXPORT in opts
    for name in NAMES:
        got = opts.get(name)
        if got is None:
            continue
        if got[2] not in (0, 1) or not (got[3] <= got[0] <= got[4] and got[3] <= got[1] <= got[4]):
            ok = False
            continue
        iu, cfg, dyn = got[:3]
        if iu == 0 and cfg == 0:
            continue
        rows.append([name, str(iu), str(cfg), "0", CONCERN[name], _pending(iu, cfg, dyn), _note(name, iu)])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def seeded_ok(opts):
    """sa's read shows the planted fixture: allow polybase export configured 1, in use too when dynamic,
    the default 0 still in use when static; hadoop connectivity absent or 0 in use and configured."""
    if EXPORT not in opts:
        return False
    iu, cfg, dyn = opts[EXPORT][:3]
    if cfg != 1 or iu != (1 if dyn == 1 else 0):
        return False
    if HADOOP in opts and opts[HADOOP][:2] != (0, 0):
        return False
    return True


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>|<minimum>|<maximum>;' "
              "items for S73 followed by 'E;'")
        return 1
    if not seeded_ok(opts):
        print("FAIL: sa's read does not show the seeded fixture (allow polybase export 1 configured, in use "
              "when dynamic; hadoop connectivity absent or 0; seed-polyexport.sql)")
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
    check = server.get("S73")
    if not isinstance(check, dict):
        print("FAIL: S73 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S73 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S73 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S73 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S73 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if [r[0] for r in want] != [EXPORT]:
        print("FAIL: the planted allow polybase export row is not exactly predicted")
        return 1
    hadoop = ("absent" if HADOOP not in opts
              else f"{opts[HADOOP][1]} configured with {opts[HADOOP][0]} in use, not listed")
    print(f"proof: hc_reader ran S73 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(allow polybase export {opts[EXPORT][1]} configured with {opts[EXPORT][0]} in use; hadoop "
          f"connectivity {hadoop}). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option items then 'E;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
