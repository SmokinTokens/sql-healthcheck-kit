"""LAB ONLY: check that S35 ran as hc_reader and judged the lab server's own release.

Usage: python3 lab/assert-version.py OUT_DIR/results.json SA_SEEN
SA_SEEN is what sa read on its own (lab/run-lab.sh), independent of S35, as
'<ProductVersion>|<server date YYYYMMDD>', e.g. '16.0.4135.4|20261204'. S35 needs no seed:
its only input is the version, so the proof is that the reader's S35 result is exactly
what this script's own copy of the Lifecycle date table predicts for that version and date.
The lab image is a supported release, so the expected result is normally no row; the
past-mainstream, past-extended and not-judged branches then stay proven offline only, and
the proof line says so. Exit 0 = proof holds; 1 = invalid input, S35 errored, or S35 did
not match the prediction.
"""
import datetime
import json
import re
import sys

WIDTH = 6
# Major -> (release, mainstream end, extended end): Microsoft Lifecycle support dates, the
# same table as S35 in sqlhc/checks.py (tests/test_lab_version.py pins the two together).
LIFECYCLE = {
    9: ("SQL Server 2005", "2011-04-13", "2016-04-13"),
    10: ("SQL Server 2008 or 2008 R2", "2014-07-09", "2019-07-10"),
    11: ("SQL Server 2012", "2017-07-12", "2022-07-13"),
    12: ("SQL Server 2014", "2019-07-10", "2024-07-10"),
    13: ("SQL Server 2016", "2021-07-14", "2026-07-15"),
    14: ("SQL Server 2017", "2022-10-12", "2027-10-13"),
    15: ("SQL Server 2019", "2025-03-01", "2030-01-09"),
    16: ("SQL Server 2022", "2028-01-12", "2033-01-12"),
    17: ("SQL Server 2025", "2031-01-07", "2036-01-07"),
}
# ASCII digits only (str.isdigit() accepts superscripts that int() rejects), bounded length.
# Exactly four parts: S35 reads the major with PARSENAME(..., 4), so a 2- or 3-part string
# is unreadable to S35 and must not be accepted here as a judged version.
VERSION_RE = re.compile(r"[0-9]{1,3}(\.[0-9]{1,9}){3}", re.ASCII)
DATE_RE = re.compile(r"20[0-9]{6}", re.ASCII)


def real_date(text):
    """True only for a real calendar date (rejects 20260230, 20261300, 20260000)."""
    try:
        datetime.date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        return False
    return True


def expected(version, today):
    """The S35 state this version gets on this server date: None (no row) or the state."""
    major = int(version.split(".")[0])
    if major not in LIFECYCLE:
        return "not judged"
    _, ms_end, ext_end = LIFECYCLE[major]
    if today > int(ext_end.replace("-", "")):
        return "past extended support"
    if today > int(ms_end.replace("-", "")):
        return "past mainstream support"
    return None


def main(path, sa_seen):
    parts = sa_seen.split("|") if isinstance(sa_seen, str) else []
    if len(parts) != 2 or not VERSION_RE.fullmatch(parts[0]) or not DATE_RE.fullmatch(parts[1]) \
            or not real_date(parts[1]):
        print("FAIL: SA_SEEN must be '<ProductVersion>|<YYYYMMDD>' as read by sa")
        return 1
    version, today = parts[0], int(parts[1])
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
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
    check = server.get("S35")
    if not isinstance(check, dict):
        print("FAIL: S35 missing or invalid check object")
        return 1
    want = expected(version, today)
    if "error" in check:
        # The collector turns a 'not judged' row into a check error; anything else is a fault.
        err = check.get("error")
        if want == "not judged" and isinstance(err, str) and err.startswith("not judged:"):
            print("proof: hc_reader ran S35; this lab release is not in the date table and S35 "
                  "recorded it as not judged (unknown, never clean). The past-support branches "
                  "are proven offline only in this run")
            return 0
        print("FAIL: S35 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S35 expected rows of {WIDTH} strings")
        return 1
    if want == "not judged":
        print("FAIL: S35 judged a release that is not in the date table (expected not judged)")
        return 1
    if want is None:
        if rows:
            print("FAIL: S35 listed a release that sa's version and date say is still in mainstream support")
            return 1
        print(f"proof: hc_reader ran S35 on {LIFECYCLE[int(version.split('.')[0])][0]} ({version}): no "
              "row, as the date table predicts for the server's date. NOTE: the lab release is in "
              "mainstream support, so the past-support and not-judged branches are proven offline only "
              "in this run")
        return 0
    name, ms_end, ext_end = LIFECYCLE[int(version.split(".")[0])]
    if len(rows) != 1:
        print(f"FAIL: S35 expected exactly one row, got {len(rows)}")
        return 1
    r = rows[0]
    if r[0] != version or r[1:5] != [name, want, ms_end, ext_end]:
        print(f"FAIL: S35 row does not match the prediction ({want}) for sa's version and date")
        return 1
    print(f"proof: hc_reader ran S35 on {name} ({version}): listed as {want}, as the date table "
          "predicts for the server's date")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_SEEN ('<ProductVersion>|<YYYYMMDD>')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
