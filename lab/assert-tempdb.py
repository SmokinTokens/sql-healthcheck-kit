"""LAB ONLY: check that S38 ran as hc_reader and listed the planted tempdb mismatch exactly.

Usage: python3 lab/assert-tempdb.py OUT_DIR/results.json SA_SEEN
SA_SEEN is what sa read on its own (lab/run-lab.sh), independent of S38, from
tempdb.sys.database_files for the data files (type 0) in file_id order, as
'<name>:<size pages>:<growth>:<is_percent_growth>:<max_size>' joined by ';', e.g.
'tempdev:1024:8192:0:-1;lab_s38_pct:3072:10:1:-1'. lab/seed-tempdb.sql adds lab_s38_pct
(24 MB, FILEGROWTH 10%), so S38 must list every tempdb data file, in file_id order, with
'percent growth' among its issues. The proof is that every column of every reader row is
exactly what this script predicts from sa's read with its own copy of S38's rules; the
differing row and column are named. Sizes are current sizes: tempdb could grow between the
reader's run and sa's read, which would show as a size mismatch here (rerun the lab).
Only the branches the seeded lab reaches are proven live; the other branches (no-growth,
max size cap, a clean tempdb) stay offline only, as the proof line says.
Exit 0 = proof holds; 1 = invalid input, seed missing, S38 errored, or S38 did not match.
"""
import json
import re
import sys

WIDTH = 5
SEED = "lab_s38_pct"
# ASCII only, bounded: names of 1-64 word characters, 1-9 digit size/growth, max_size -1 or
# 1-10 digits, at most 64 data files.
FILE_RE = r"[A-Za-z0-9_]{1,64}:[0-9]{1,9}:[0-9]{1,9}:[01]:(?:-1|[0-9]{1,10})"
SEEN_RE = re.compile(rf"{FILE_RE}(?:;{FILE_RE}){{0,63}}", re.ASCII)
OFFLINE = "no-growth, max-size and clean-tempdb branches are proven offline only in this run"


def growth_label(growth, pct, max_size):
    if growth == 0 or max_size == 0:
        return "none"
    if pct:
        return f"{growth}%"
    if growth % 128 == 0:
        return f"{growth // 128} MB"
    return f"{growth * 8} KB"


def expected(files):
    """files: [(name, size, growth, pct, max_size)]. The S38 rows predicted, or [] if clean."""
    sizes = {f[1] for f in files}
    kinds = {(f[3], f[2], f[4]) for f in files}
    any_pct = any(f[3] for f in files)
    any_off = any(f[2] == 0 or f[4] == 0 for f in files)
    issues = ""
    if len(sizes) > 1:
        issues += "sizes differ; "
    if len(kinds) > 1:
        issues += "growth settings differ (increment or max size); "
    if any_pct:
        issues += "percent growth; "
    if any_off:
        issues += "autogrow off on some file; "
    if not issues:
        return []
    # sqlcmd -W and the runner strip trailing blanks from every cell.
    return [[name, str(size * 8), growth_label(growth, pct, mx),
             "unlimited" if mx == -1 else f"{mx * 8} KB", issues.strip()]
            for name, size, growth, pct, mx in files]


def parse_seen(sa_seen):
    if not isinstance(sa_seen, str) or not SEEN_RE.fullmatch(sa_seen):
        return None
    files = []
    for part in sa_seen.split(";"):
        name, size, growth, pct, mx = part.split(":")
        files.append((name, int(size), int(growth), int(pct), int(mx)))
    return files


def _no_constant(name):
    raise ValueError(f"invalid JSON constant {name}")


def main(path, sa_seen):
    files = parse_seen(sa_seen)
    if files is None:
        print("FAIL: SA_SEEN must be '<name>:<size>:<growth>:<0|1>:<max_size>' per data file, ';' separated")
        return 1
    names = [f[0] for f in files]
    if len(set(names)) != len(names):
        print("FAIL: SA_SEEN lists a tempdb file name twice")
        return 1
    seed = [f for f in files if f[0] == SEED]
    if not seed or seed[0][2:4] != (10, 1):
        print(f"FAIL: sa does not see the seeded {SEED} file with 10% growth; seed-tempdb.sql did not apply")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            # NaN / Infinity are not JSON: refuse them instead of Python's lenient default.
            data = json.load(f, parse_constant=_no_constant)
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
    check = server.get("S38")
    if not isinstance(check, dict):
        print("FAIL: S38 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S38 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S38 expected rows of {WIDTH} strings")
        return 1
    want = expected(files)
    if len(rows) != len(want):
        print(f"FAIL: S38 listed {len(rows)} row(s); sa's read of {len(files)} data file(s) predicts {len(want)}")
        return 1
    for i, (got, exp) in enumerate(zip(rows, want)):
        if got != exp:
            bad = [c for c in range(WIDTH) if got[c] != exp[c]]
            print(f"FAIL: S38 row {i} (sa file {exp[0]}) does not match sa's read; column(s) {bad} differ")
            return 1
    print(f"proof: hc_reader ran S38: {len(rows)} tempdb data file row(s) incl. seeded {SEED}, all "
          f"{WIDTH} columns as sa's own read predicts ({want[0][4]}). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_SEEN "
              "('<name>:<size>:<growth>:<0|1>:<max_size>;...')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
