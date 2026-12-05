"""LAB ONLY: check that S48 ran as hc_reader and judged the planted file growth settings.

lab/seed-growth.sql builds GrowthSmall with three files S48 must list (1 GB data file with
1 MB growth, 1 GB data file with 63 MB growth, 1 GB log with 1 MB growth) and six controls
it must not list (64 MB growth, 10% growth, 1023 MB size, data and log files already at
their max size, growth 0). lab/run-lab.sh reads sys.master_files as sa (outside tempdb, data
and log files only) after the reader's run and passes it here as
'<db>|<file>|<type>|<size pages>|<max_size>|<growth>|<is_percent_growth>;' per file.

The proof holds only if:
  * the GrowthSmall files in sa's read are exactly as planted, and
  * the reader's S48 rows are exactly the rows S48's rule predicts from sa's read (every
    column compared: database, file, type, growth_kb, size_mb), so other lab files that
    match the rule (for example a log grown in small steps) must be listed too, and
  * the three planted GrowthSmall rows are among them and no GrowthSmall control is.

Usage: python3 lab/assert-growth.py OUT_DIR/results.json SA_FILES
Exit 0 = proof holds; 1 = invalid input, S48 errored, or a planted setting was misjudged.
"""
import json
import sys

WIDTH = 5
GB_PAGES = 131072          # 1 GB in 8 KB pages
STEP_PAGES = 8192          # 64 MB in 8 KB pages
LOG_LIMIT_PAGES = 268435456  # 2 TB in 8 KB pages
TYPES = {"0": "ROWS", "1": "LOG"}

# GrowthSmall as seed-growth.sql plants it: file -> (type, size, max_size, growth, pct);
# max_size None = any value that is not at or under size (the unlimited log).
PLANTED = {
    "GrowthSmall": ("0", 131072, -1, 128, 0),
    "gs_63mb": ("0", 131072, -1, 8064, 0),
    "gs_64mb": ("0", 131072, -1, 8192, 0),
    "gs_pct": ("0", 131072, -1, 10, 1),
    "gs_under": ("0", 130944, -1, 128, 0),
    "gs_atmax": ("0", 131072, 131072, 128, 0),
    "gs_nogrow": ("0", 131072, -1, 0, 0),
    "GrowthSmall_log": ("1", 131072, None, 128, 0),
    "gs_log_atmax": ("1", 131072, 131072, 128, 0),
}
LISTED = {
    "GrowthSmall": ["GrowthSmall", "GrowthSmall", "ROWS", "1024", "1024"],
    "gs_63mb": ["GrowthSmall", "gs_63mb", "ROWS", "64512", "1024"],
    "GrowthSmall_log": ["GrowthSmall", "GrowthSmall_log", "LOG", "1024", "1024"],
}
COLS = ["database", "file", "type", "growth_kb", "size_mb"]


def _diff(a, b):
    """Names of the columns where two rows differ."""
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def _reject_constant(name):
    raise ValueError(name)


def _small_int(s, allow_minus=False):
    """1-9 ASCII digits (optionally one leading '-'), else None."""
    neg = allow_minus and s.startswith("-")
    body = s[1:] if neg else s
    if not (1 <= len(body) <= 9) or any(c not in "0123456789" for c in body):
        return None
    return -int(body) if neg else int(body)


def _name_ok(s):
    return 1 <= len(s) <= 128 and all(c.isascii() and (c.isalnum() or c in "_-") for c in s)


def parse_sa(text):
    """Return {(db, file): (type, size, max_size, growth, pct)} or None if malformed."""
    if not text or not text.endswith(";"):
        return None
    files = {}
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 7:
            return None
        db, name, kind, size, max_size, growth, pct = parts
        if not _name_ok(db) or not _name_ok(name) or kind not in TYPES or pct not in ("0", "1"):
            return None
        size, growth = _small_int(size), _small_int(growth)
        max_size = _small_int(max_size, allow_minus=True)
        if size is None or growth is None or max_size is None or (max_size < 0 and max_size != -1):
            return None
        if (db, name) in files:
            return None
        files[(db, name)] = (kind, size, max_size, growth, int(pct))
    return files


def predict(files):
    """S48's rule applied to sa's read: {(db, file): expected row}."""
    out = {}
    for (db, name), (kind, size, max_size, growth, pct) in files.items():
        if pct or not 0 < growth < STEP_PAGES or size < GB_PAGES:
            continue
        if not (max_size == -1 or max_size > size):
            continue
        if kind == "1" and size >= LOG_LIMIT_PAGES:
            continue
        out[(db, name)] = [db, name, TYPES[kind], str(growth * 8), str(size // 128)]
    return out


def main(path, sa_text):
    files = parse_sa(sa_text)
    if files is None:
        print("FAIL: SA_FILES is not '<db>|<file>|<type>|<size>|<max>|<growth>|<pct>;' per file")
        return 1
    for name, (kind, size, max_size, growth, pct) in PLANTED.items():
        got = files.get(("GrowthSmall", name))
        if got is None:
            print(f"FAIL: sa's read has no GrowthSmall file {name}")
            return 1
        ok_max = got[2] == max_size if max_size is not None else not (got[2] != -1 and got[2] <= got[1])
        if got[0] != kind or got[1] != size or got[3] != growth or got[4] != pct or not ok_max:
            print(f"FAIL: sa's read of GrowthSmall file {name} is not as seed-growth.sql planted it")
            return 1
    if sum(1 for db, _ in files if db == "GrowthSmall") != len(PLANTED):
        print("FAIL: sa's read has GrowthSmall files the seed did not plant")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, parse_constant=_reject_constant)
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
    check = server.get("S48")
    if not isinstance(check, dict):
        print("FAIL: S48 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S48 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S48 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S48 listed a file more than once")
            return 1
        got[key] = row
    want = predict(files)
    for name, row in LISTED.items():
        if want.get(("GrowthSmall", name)) != row:
            print(f"FAIL: sa's read does not predict planted GrowthSmall file {name} as listed")
            return 1
    missing = sorted(set(want) - set(got), key=lambda k: (k[0] != "GrowthSmall", k))
    extra = set(got) - set(want)
    for key in missing:
        # Pair each missing row with the unexpected row closest to it, so a changed database
        # or file name is reported as that column, not only as one missing and one extra row.
        if extra:
            best = min(sorted(extra), key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S48 row for {key[0]}.{key[1]} differs from sa's read in: "
                  f"{', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S48 did not list {key[0]}.{key[1]}, which sa's read predicts")
        return 1
    for key in sorted(extra):
        if key[0] == "GrowthSmall" and key[1] in PLANTED:
            print(f"FAIL: S48 listed GrowthSmall control {key[1]}")
        else:
            print(f"FAIL: S48 listed {len(extra)} file(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S48 row for {key[0]}.{key[1]} differs from sa's read in: {', '.join(diff)}")
            return 1
    others = len(want) - len(LISTED)
    print(f"proof: hc_reader ran S48 and listed exactly the {len(want)} file(s) sa's read predicts "
          f"(GrowthSmall 1 MB data, 63 MB data and 1 MB log listed; 64 MB, 10%, 1023 MB, at-max data, "
          f"at-max log and growth-0 controls not listed; {others} other lab file(s) matched the rule)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_FILES")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
