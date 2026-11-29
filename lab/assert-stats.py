"""LAB ONLY: check that D12 ran as hc_reader and judged the planted statistics setting.

lab/seed-stats.sql builds StatsOff (AUTO_UPDATE_STATISTICS OFF) and sets DemoShop ON.
Usage: python3 lab/assert-stats.py OUT_DIR/results.json
Exit 0 = proof holds; 1 = invalid input, a check errored or a planted state was misjudged.
Also prints how many statistics the reader could not read in each database: that count
is observed and reported, not asserted, because it depends on the reader's grants.
"""
import json
import sys

WIDTH = 6
OFF = "AUTO_UPDATE_STATISTICS OFF"
UNREADABLE = "statistics not readable by this login"
ISSUES = {OFF, UNREADABLE, "stale", "stale (NORECOMPUTE)"}


def _digits(s):
    """1-9 ASCII digits only (str.isdigit() accepts superscripts that int() rejects)."""
    return isinstance(s, str) and 0 < len(s) <= 9 and all(c in "0123456789" for c in s)


def _rows(db_results, db):
    """D12 rows of one database, or an error string."""
    if not isinstance(db_results.get(db), dict):
        return f"{db} missing from results.db (was it checked?)"
    check = db_results[db].get("D12")
    if not isinstance(check, dict):
        return f"D12 missing or invalid in {db}"
    if "error" in check:
        return f"D12 errored as hc_reader in {db}"
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        return f"D12 expected rows of {WIDTH} strings in {db}"
    for row in rows:
        if row[0] not in ISSUES:
            return f"D12 returned an unknown issue label in {db}"
        if row[0] == UNREADABLE and not _digits(row[4]):
            return f"D12 'not readable' row has no valid count in {db}"
    return rows


def _unreadable(rows):
    return next((r[4] for r in rows if r[0] == UNREADABLE), "0")


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        print("FAIL: cannot read results JSON")
        return 1
    if not isinstance(data, dict) or not isinstance(data.get("results"), dict):
        print("FAIL: expected results object")
        return 1
    dbr = data["results"].get("db")
    if not isinstance(dbr, dict):
        print("FAIL: expected results.db object")
        return 1
    got = {}
    for db in ("StatsOff", "DemoShop"):
        r = _rows(dbr, db)
        if isinstance(r, str):
            print("FAIL: " + r)
            return 1
        got[db] = r
    if [r for r in got["StatsOff"] if r[0] == OFF] != [[OFF, "", "", "", "", ""]]:
        print("FAIL: D12 did not list StatsOff as AUTO_UPDATE_STATISTICS OFF (one row)")
        return 1
    if any(r[0] == OFF for r in got["DemoShop"]):
        print("FAIL: D12 listed DemoShop as OFF, whose AUTO_UPDATE_STATISTICS is ON (negative control)")
        return 1
    print("proof: hc_reader ran D12 (StatsOff AUTO_UPDATE_STATISTICS OFF listed, DemoShop ON not listed); "
          f"observed not-readable statistics: StatsOff={_unreadable(got['StatsOff'])} "
          f"DemoShop={_unreadable(got['DemoShop'])}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("FAIL: expected one results.json path")
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
