"""LAB ONLY: check that S72 ran as hc_reader and judged the lab server's own ADR Cleaner Thread Count and
ADR Preallocation Factor options.

lab/seed-adr.sql configured 'ADR Cleaner Thread Count' 2 and 'ADR Preallocation Factor' 8 and ran
RECONFIGURE (a dynamic option is then in use; a static one keeps its default in use, pending a restart).
lab/run-lab.sh then reads, as sa and independent of S72, the two options in sys.configurations as
'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' items followed by one
'A|<count of databases with is_accelerated_database_recovery_on = 1>;' item, and passes the string here.
The valid range of each option is that row's own minimum and maximum, never a hard-coded number.

The proof holds only if the reader's S72 rows are exactly the rows S72's rule predicts from sa's read,
every column compared (option, value_in_use, configured, default_value, pending, adr_databases, note), and
sa's read shows the planted fixture. The not-judged branch, values at or below the defaults, a pending
value and a nonzero ADR database count have offline tests only; the proof line says so.

Usage: python3 lab/assert-adr.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S72 errored, or S72 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 7
COLS = ["option", "value_in_use", "configured", "default_value", "pending", "adr_databases", "note"]
CLEANER = "ADR Cleaner Thread Count"
PREALLOC = "ADR Preallocation Factor"
NAMES = (CLEANER, PREALLOC)
DEFAULTS = {CLEANER: 1, PREALLOC: 4}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_CLEANER_DEFAULT = "default 1 in use; the configured value is not in use yet"
NOTE_CLEANER_HEAD = "the ADR cleaner may use up to "
NOTE_CLEANER_TAIL = (" threads (default 1; never more than the logical CPUs) to remove page versions that are no "
                     "longer needed from the persistent version store; more threads can clean faster but use more "
                     "CPU; the setting is used from SQL Server 2022 and in Azure SQL Managed Instance, so on SQL "
                     "Server 2019 cleanup stays single-threaded whatever the value; Microsoft advises small steps, "
                     "and only after checking that cleanup is not slowed or blocked by the workload; matters only "
                     "for databases with accelerated database recovery on (adr_databases); may be deliberate")
NOTE_PREALLOC_DEFAULT = "default 4 in use; the configured value is not in use yet"
NOTE_PREALLOC_ZERO = ("ADR preallocation factor 0 in use; Microsoft documents 0 as a known issue on SQL Server 2019 "
                      "CU12 and earlier and recommends the designed default 4; matters only for databases with "
                      "accelerated database recovery on (adr_databases); may be deliberate")
NOTE_PREALLOC_HEAD = "ADR preallocation factor "
NOTE_PREALLOC_LOW_MID = (" in use, below the default 4: the background thread preallocates fewer persistent version "
                         "store pages at a time (commonly ")
NOTE_PREALLOC_LOW_TAIL = (" chunks of 512 pages), so user DML may allocate more of those pages itself, which can "
                          "slow it; matters only for databases with accelerated database recovery on "
                          "(adr_databases); may be deliberate")
NOTE_PREALLOC_HIGH_MID = (" in use, above the default 4: the background thread preallocates more persistent version "
                          "store pages at a time (commonly ")
NOTE_PREALLOC_HIGH_TAIL = (" chunks of 512 pages); Microsoft warns that a value set too high can contend with other "
                           "allocations and reduce overall performance; matters only for databases with accelerated "
                           "database recovery on (adr_databases); may be deliberate")
NOTE_UNKNOWN = ("unknown: ADR Cleaner Thread Count or ADR Preallocation Factor has no single sys.configurations row, "
                "or a value outside the minimum and maximum on its own row, or no is_dynamic 0 or 1")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", NOTE_UNKNOWN]
# Configured value per option, as seed-adr.sql leaves it. In use follows is_dynamic: the planted value when
# dynamic (RECONFIGURE applied it), the default when static (pending a restart).
SEEDED = {CLEANER: 2, PREALLOC: 8}
OFFLINE = ("the not-judged branch, values at or below the defaults, a pending value and a nonzero adr_databases "
           "count are proven offline only in this run")
# Both options, their minimum and maximum, and the count are nonnegative, and sqlcmd prints a canonical
# integer: no sign, no leading zero.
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
    # json.load keeps the last of repeated keys, so a duplicate "S72" or "rows" could hide an error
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
    """Return ({name: (in_use, cfg, dyn, minimum, maximum)}, adr_count) or None if malformed, a name
    repeats or is unknown, or the single trailing 'A|<count>;' item is missing."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    items = text[:-1].split(";")
    if not items or not items[-1].startswith("A|"):
        return None
    count_parts = items[-1].split("|")
    if len(count_parts) != 2:
        return None
    count = _int(count_parts[1])
    if count is None:
        return None
    opts = {}
    for item in items[:-1]:
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "O" or parts[1] not in NAMES or parts[1] in opts:
            return None
        in_use, cfg, lo, hi = _int(parts[2]), _int(parts[3]), _int(parts[5]), _int(parts[6])
        if in_use is None or cfg is None or lo is None or hi is None or parts[4] not in ("0", "1"):
            return None
        opts[parts[1]] = (in_use, cfg, int(parts[4]), lo, hi)
    return opts, count


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def _note(name, iu):
    if name == CLEANER:
        return NOTE_CLEANER_DEFAULT if iu == 1 else NOTE_CLEANER_HEAD + str(iu) + NOTE_CLEANER_TAIL
    if iu == 4:
        return NOTE_PREALLOC_DEFAULT
    if iu == 0:
        return NOTE_PREALLOC_ZERO
    if iu < 4:
        return NOTE_PREALLOC_HEAD + str(iu) + NOTE_PREALLOC_LOW_MID + str(iu) + NOTE_PREALLOC_LOW_TAIL
    return NOTE_PREALLOC_HEAD + str(iu) + NOTE_PREALLOC_HIGH_MID + str(iu) + NOTE_PREALLOC_HIGH_TAIL


def predict(opts, count):
    """S72's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    ok = True
    for name in NAMES:
        got = opts.get(name)
        if got is None or got[2] not in (0, 1) or not (got[3] <= got[0] <= got[4] and got[3] <= got[1] <= got[4]):
            ok = False
            continue
        iu, cfg, dyn = got[:3]
        default = DEFAULTS[name]
        if iu == default and cfg == default:
            continue
        rows.append([name, str(iu), str(cfg), str(default), _pending(iu, cfg, dyn), str(count), _note(name, iu)])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def seeded_ok(opts):
    """sa's read shows the planted fixture: each option configured to its planted value, in use too when
    dynamic, the default still in use when static."""
    if set(opts) != set(NAMES):
        return False
    for name in NAMES:
        iu, cfg, dyn = opts[name][:3]
        if cfg != SEEDED[name]:
            return False
        if iu != (SEEDED[name] if dyn == 1 else DEFAULTS[name]):
            return False
    return True


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>|<minimum>|<maximum>;' "
              "items for S72 followed by 'A|<ADR database count>;'")
        return 1
    opts, count = parsed
    if not seeded_ok(opts):
        print("FAIL: sa's read does not show the seeded fixture (ADR Cleaner Thread Count 2 and ADR "
              "Preallocation Factor 8 configured, in use when dynamic; seed-adr.sql)")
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
    check = server.get("S72")
    if not isinstance(check, dict):
        print("FAIL: S72 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S72 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S72 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts, count)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S72 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S72 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted(NAMES):
        print("FAIL: the planted ADR Cleaner Thread Count and ADR Preallocation Factor rows are not exactly "
              "predicted")
        return 1
    print(f"proof: hc_reader ran S72 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(ADR Cleaner Thread Count {opts[CLEANER][1]} configured with {opts[CLEANER][0]} in use; ADR "
          f"Preallocation Factor {opts[PREALLOC][1]} configured with {opts[PREALLOC][0]} in use; "
          f"adr_databases {count}). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option items then 'A|<count>;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
