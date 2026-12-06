"""LAB ONLY: check that S53 ran as hc_reader and listed exactly the planted startup procedure.

lab/seed-startup.sql creates master.dbo.lab_s53_startup (marked with sp_procoption 'startup',
S53 must list it) and master.dbo.lab_s53_plain (not marked, a control S53 must not list), and
fails unless lab_s53_startup is the only startup procedure in master. lab/run-lab.sh reads, as
sa and after the reader's run, the 'scan for startup procs' option and every startup procedure
in master, and passes it here as 'SS|<value_in_use>|<value>;' followed by
'P|<schema>|<name>|<object_id>|<type_desc>|<create_date>|<modify_date>;' per procedure (dates
in style 120).

The proof holds only if:
  * sa's read shows the fixture as planted (lab_s53_startup the one startup procedure, in dbo),
  * the reader's S53 rows are exactly the rows S53's rule predicts from sa's read, every column
    compared (schema, procedure, object_id, type, created, modified, scan_in_use,
    scan_configured, note), and
  * lab_s53_plain is not among them.

Usage: python3 lab/assert-startup.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S53 errored, or a planted procedure was misjudged.
"""
import json
import math
import re
import sys

WIDTH = 9
COLS = ["schema", "procedure", "object_id", "type", "created", "modified",
        "scan_in_use", "scan_configured", "note"]
PLANTED = "lab_s53_startup"
CONTROL = "lab_s53_plain"
NOTE_ON = ("marked startup: runs with sysadmin permissions at each service start while scan for "
           "startup procs is configured 1")
NOTE_OFF = ("marked startup, but scan for startup procs is configured 0: it does not run at service "
            "start while the option stays 0; turning the option on re-arms it")
_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}"
_NAME = r"[A-Za-z0-9_]{1,128}"
PROC_RE = re.compile(rf"P\|({_NAME})\|({_NAME})\|([1-9][0-9]{{0,9}})\|([A-Z_]{{1,60}})\|({_DATE})\|({_DATE})",
                     re.ASCII)
HEAD_RE = re.compile(r"SS\|([01])\|([01])", re.ASCII)


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def parse_sa(text):
    """Return (in_use, configured, [(schema, name, object_id, type, created, modified)]) or None."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    items = text[:-1].split(";")
    head = HEAD_RE.fullmatch(items[0])
    if not head:
        return None
    procs, seen = [], set()
    for item in items[1:]:
        m = PROC_RE.fullmatch(item)
        if not m or int(m.group(3)) > 2147483647:
            return None
        key = (m.group(1), m.group(2))
        if key in seen:
            return None
        seen.add(key)
        procs.append(m.groups())
    return int(head.group(1)), int(head.group(2)), procs


def predict(in_use, cfg, procs):
    """S53's rule applied to sa's read: {(schema, procedure): expected row}."""
    note = NOTE_ON if cfg == 1 else NOTE_OFF
    return {(s, n): [s, n, oid, t, c, m, str(in_use), str(cfg), note] for s, n, oid, t, c, m in procs}


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'SS|<in use>|<configured>;' then "
              "'P|<schema>|<name>|<object_id>|<type>|<created>|<modified>;' per startup procedure")
        return 1
    in_use, cfg, procs = parsed
    if [(p[0], p[1]) for p in procs] != [("dbo", PLANTED)]:
        print(f"FAIL: sa's read does not show dbo.{PLANTED} as the only startup procedure in master")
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
    check = server.get("S53")
    if not isinstance(check, dict):
        print("FAIL: S53 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S53 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S53 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S53 listed an item more than once")
            return 1
        got[key] = row
    if any(k[1] == CONTROL for k in got):
        print(f"FAIL: S53 listed the {CONTROL} control, which is not marked startup")
        return 1
    want = predict(in_use, cfg, procs)
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name shows as that column.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S53 row for {key[1]} differs from sa's read in: {', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S53 did not list {key[1]}, which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S53 listed {len(extra)} item(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S53 row for {key[1]} differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S53 and listed exactly dbo.{PLANTED} as sa's read predicts, every "
          f"column compared (scan for startup procs {in_use} in use, {cfg} configured); the unmarked "
          f"{CONTROL} control is not listed")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
