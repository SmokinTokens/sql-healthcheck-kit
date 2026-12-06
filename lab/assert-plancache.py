"""LAB ONLY: check that S54 ran as hc_reader and judged the plan cache as sa's numbers predict.

lab/seed-plancache.sql runs 5,000 distinct single-use ad hoc batches with 'optimize for ad hoc
workloads' at 0. The lab's single-use ad hoc plans stay far below S54's 512 MB threshold, so S54 itself should list
nothing here. To prove the numbers anyway, lab/run-lab.sh runs S54's own SQL with only the
threshold line changed to 0 (print it with --print-zero-sql), first as sa and then as hc_reader,
one output row each as '<optimize_in_use>|<optimize_configured>|<single_use_mb>|
<plan_cache_mb>|<single_use_pct>|<single_use_plans>|<note>'. S54 counts only ad hoc plans
(objtype Adhoc), so sa's read counts the same planted ad hoc batches.

The proof holds only if:
  * sa's read shows the fixture: option 0 in use and configured, at least 5,000 single-use ad hoc
    plans, and the ad hoc note;
  * sa's numbers are clearly on one side of the shipped thresholds (inconclusive otherwise);
  * hc_reader's zero-threshold read sees the same cache: the same option values and note, at least
    5,000 single-use plans, and plan count, MB and percent within a small drift of sa's read (the two reads are
    seconds apart and each adds its own plan; this is a drift bound, not an exact match); and
  * the reader's real S54 result in results.json is exactly what the shipped thresholds predict
    from sa's numbers (in this lab: no row) and is not an error; a listed row must parse like a
    read row, match the option values and note exactly and the numbers within the drift bounds.

Usage: python3 lab/assert-plancache.py OUT_DIR/results.json SA_READ READER_READ
       python3 lab/assert-plancache.py --print-zero-sql
Exit 0 = proof holds; 1 = invalid input, S54 errored, or the result differs from the prediction.
"""
import json
import math
import os
import re
import sys
from decimal import Decimal

WIDTH = 7
COLS = ["optimize_in_use", "optimize_configured", "single_use_mb",
        "plan_cache_mb", "single_use_pct", "single_use_plans", "note"]
THRESHOLD_LINE = " CROSS JOIN (SELECT CAST(536870912 AS bigint) AS min_bytes, CAST(25 AS bigint) AS min_pct) t"
ZERO_LINE = " CROSS JOIN (SELECT CAST(0 AS bigint) AS min_bytes, CAST(0 AS bigint) AS min_pct) t"
MIN_MB, MIN_PCT = 512.0, 25.0
PLANTED = 5000
NOTE_ADHOC = "single-use ad hoc batches fill the cache, the case the option is meant for"
# Drift bounds are exact: cells hold one decimal place and are compared as Decimal, so a
# difference of exactly the bound passes (binary floats would make 32.2 - 31.2 > 1.0).
DRIFT_PLANS, DRIFT_MB, DRIFT_PCT = 20, Decimal("5.0"), Decimal("1.0")
_MB = r"(0|[1-9][0-9]{0,11})\.[0-9]"
READ_RE = re.compile(rf"([01])\|([01])\|{_MB}\|{_MB}\|(100\.0|(?:0|[1-9][0-9]?)\.[0-9])\|"
                     r"(0|[1-9][0-9]{0,8})\|([A-Za-z0-9 ,;-]{1,200})", re.ASCII)


def zero_sql():
    here = os.path.dirname(os.path.realpath(__file__))
    sys.path.insert(0, os.path.dirname(here))
    from sqlhc.checks import SERVER_CHECKS
    sql = next(c for c in SERVER_CHECKS if c["id"] == "S54")["sql"]
    if sql.count(THRESHOLD_LINE) != 1:
        raise SystemExit("FAIL: S54 threshold line not found exactly once")
    return sql.replace(THRESHOLD_LINE, ZERO_LINE)


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def parse_read(text):
    """Return the 7 string cells of one zero-threshold row, or None."""
    if not isinstance(text, str):
        return None
    if not READ_RE.fullmatch(text):
        return None
    cells = text.split("|")
    if len(cells) != WIDTH:
        return None
    return cells


def numeric_diff(got, want):
    """Columns of two parsed rows whose numbers differ by more than the drift bounds."""
    bad = []
    for i in (2, 3):
        if abs(Decimal(got[i]) - Decimal(want[i])) > DRIFT_MB:
            bad.append(COLS[i])
    if abs(Decimal(got[4]) - Decimal(want[4])) > DRIFT_PCT:
        bad.append(COLS[4])
    if abs(int(got[5]) - int(want[5])) > DRIFT_PLANS:
        bad.append(COLS[5])
    return bad


def predict(sa):
    """S54's shipped rule applied to sa's zero-threshold row: [] or [row]."""
    single, pct = float(sa[2]), float(sa[4])
    if sa[0] == "0" and single >= MIN_MB and pct >= MIN_PCT:
        return [sa]
    return []


def conclusive(sa):
    """False when sa's numbers sit so close to a threshold that drift could flip the result."""
    single, pct = float(sa[2]), float(sa[4])
    return abs(single - MIN_MB) > DRIFT_MB and abs(pct - MIN_PCT) > 1.0


def main(path, sa_text, reader_text):
    sa = parse_read(sa_text)
    rd = parse_read(reader_text)
    if sa is None or rd is None:
        print("FAIL: SA_READ and READER_READ must each be one zero-threshold S54 row of 7 '|' cells")
        return 1
    if sa[0:2] != ["0", "0"] or int(sa[5]) < PLANTED or sa[6] != NOTE_ADHOC:
        print(f"FAIL: sa's read does not show the fixture (option 0/0, >= {PLANTED} single-use ad hoc plans, ad hoc note)")
        return 1
    if not conclusive(sa):
        print("FAIL: sa's numbers sit too close to an S54 threshold; the lab result is inconclusive")
        return 1
    bad = [c for i, c in enumerate(COLS) if i in (0, 1, 6) and rd[i] != sa[i]]
    if int(rd[5]) < PLANTED:
        bad.append("single_use_plans (reader sees fewer than the planted plans)")
    bad += numeric_diff(rd, sa)
    if bad:
        print(f"FAIL: hc_reader's zero-threshold read differs from sa's in: {', '.join(bad)}")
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
    check = server.get("S54")
    if not isinstance(check, dict):
        print("FAIL: S54 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S54 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S54 expected rows of {WIDTH} strings")
        return 1
    want = predict(sa)
    if len(rows) != len(want):
        print(f"FAIL: S54 listed {len(rows)} row(s); sa's numbers predict {len(want)}")
        return 1
    if want:
        # Listed: every cell must parse like a read row; option values and note match exactly,
        # sizes, percent and plan count within the drift bounds.
        r, w = parse_read("|".join(rows[0])), want[0]
        if r is None:
            print(f"FAIL: S54 row is not {WIDTH} well-formed cells")
            return 1
        diff = [COLS[i] for i in (0, 1, 6) if r[i] != w[i]] + numeric_diff(r, w)
        if diff:
            print(f"FAIL: S54 row differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S54 and listed {len(rows)} row(s) as sa's numbers predict "
          f"({sa[5]} single-use ad hoc plans, {sa[2]} MB of {sa[3]} MB = {sa[4]}%, option 0); with the "
          f"thresholds at 0 the reader saw the same cache ({rd[5]} plans, {rd[2]} MB)")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--print-zero-sql"]:
        print("SET NOCOUNT ON;")
        print(zero_sql())
        sys.exit(0)
    if len(sys.argv) != 4:
        print("FAIL: expected a results.json path, SA_READ and READER_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
