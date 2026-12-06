"""LAB ONLY: check that S62 ran as hc_reader and judged the planted asynchronous statistics settings.

lab/seed-asyncstats.sql creates StatsAsync (AUTO_UPDATE_STATISTICS_ASYNC ON), AsyncNoEff
(AUTO_UPDATE_STATISTICS OFF, ASYNC ON) and the control AsyncControl (async OFF).
lab/run-lab.sh reads, as sa and after the reader's run, every database's settings and passes them
here as
'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_auto_update_stats_async_on>|<is_auto_update_stats_on>;'
per database (NULL read as -1).

The proof holds only if:
  * sa's read shows the fixture exactly as planted, and every ONLINE user database has a
    documented value (so the reader's run must not be 'not judged'), and
  * the reader's S62 rows are exactly the rows S62's rule predicts from sa's read, every
    column compared (database, value, note), and master, tempdb, model and msdb never are
    listed, and
  * StatsAsync and AsyncNoEff are listed and AsyncControl is not, and
  * the async option is OFF by default, so the listed rows are exactly the two seeded ones: any
    other lab database with async ON is a fixture surprise and fails the proof.

Usage: python3 lab/assert-asyncstats.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S62 errored, or a planted setting was misjudged.
"""
import json
import math
import sys

WIDTH = 3
COLS = ["database", "value", "note"]
NOTE_AS = ("ON: queries can compile with out-of-date statistics while a background request updates them, so a "
           "plan may suit the data badly until then; may be deliberate for more predictable response times")
NOTE_AS_NOEFF = ("ON (no effect): AUTO_UPDATE_STATISTICS is OFF, so this option does nothing until that is on "
                 "(D12 lists AUTO_UPDATE_STATISTICS OFF)")
# name -> (is_auto_update_stats_async_on, is_auto_update_stats_on) as planted
SEEDED = {"StatsAsync": (1, 1), "AsyncNoEff": (1, 0), "AsyncControl": (0, 1)}
EXPECTED = {"StatsAsync": ["StatsAsync", "ON", NOTE_AS],
            "AsyncNoEff": ["AsyncNoEff", "ON (no effect)", NOTE_AS_NOEFF]}


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _name_ok(s):
    return 1 <= len(s) <= 128 and all(c.isascii() and (c.isalnum() or c in "_-") for c in s)


def _num(s, allow_neg_one=False):
    """1-9 ASCII digits (no leading zero unless '0'); '-1' (a NULL) only when allowed."""
    if allow_neg_one and s == "-1":
        return -1
    if not (1 <= len(s) <= 9) or not all("0" <= c <= "9" for c in s) or (len(s) > 1 and s[0] == "0"):
        return None
    return int(s)


def parse_sa(text):
    """Return {name: (database_id, state, is_snapshot, async, auto_update)} or None if malformed."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    dbs, ids = {}, set()
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "DB":
            return None
        _, sid, name, st, snap, asy, au = parts
        dbid, state = _num(sid), _num(st, True)
        as_v, au_v = _num(asy, True), _num(au, True)
        if dbid is None or dbid == 0 or state is None or snap not in ("0", "1") \
                or as_v is None or au_v is None or not _name_ok(name) or name in dbs or dbid in ids:
            return None
        dbs[name] = (dbid, state, int(snap), as_v, au_v)
        ids.add(dbid)
    if not dbs:
        return None
    return dbs


def judged(dbid, state, snap):
    return dbid > 4 and snap == 0 and state == 0


def unreadable(dbs):
    return sorted(n for n, (i, st, sn, asy, au) in dbs.items()
                  if judged(i, st, sn) and (asy not in (0, 1) or au not in (0, 1)))


def predict(dbs):
    """S62's rule applied to sa's read: {database: expected row}."""
    out = {}
    for name, (dbid, state, snap, asy, au) in dbs.items():
        if judged(dbid, state, snap) and asy == 1:
            out[name] = [name, "ON", NOTE_AS] if au == 1 else [name, "ON (no effect)", NOTE_AS_NOEFF]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    dbs = parse_sa(sa_text)
    if dbs is None:
        print("FAIL: SA_READ is not 'DB|<id>|<name>|<state>|<is_snapshot>|"
              "<is_auto_update_stats_async_on>|<is_auto_update_stats_on>;' per database")
        return 1
    for name, want in SEEDED.items():
        got = dbs.get(name)
        if got is None or not judged(*got[:3]) or got[3:] != want:
            print(f"FAIL: sa's read does not show {name} as planted (seed-asyncstats.sql)")
            return 1
    bad = unreadable(dbs)
    if bad:
        print(f"FAIL: sa's read has {len(bad)} ONLINE user database(s) with no documented value; "
              "the proof needs every value readable")
        return 1
    want = predict(dbs)
    if want != EXPECTED:
        others = sorted(set(want) - set(EXPECTED))
        print(f"FAIL: sa's read predicts {len(others)} unexpected database(s) with async statistics ON; "
              "the fixture expects exactly StatsAsync and AsyncNoEff (the option is OFF by default)")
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
    check = server.get("S62")
    if not isinstance(check, dict):
        print("FAIL: S62 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S62 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S62 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        if row[0] in got:
            print("FAIL: S62 listed a database more than once")
            return 1
        got[row[0]] = row
    if "AsyncControl" in got:
        print("FAIL: S62 listed the AsyncControl control")
        return 1
    for name in ("master", "tempdb", "model", "msdb"):
        if name in got:
            print(f"FAIL: S62 listed the system database {name}")
            return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name shows as that
        # column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S62 row for {key} differs from sa's read in: {', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S62 did not list {key}, which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S62 listed {len(extra)} database(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S62 row for {key} differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S62 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(StatsAsync async statistics ON, AsyncNoEff async statistics ON (no effect); AsyncControl "
          f"control, other lab databases and system databases not listed). NOTE: the not-judged branches "
          f"(unreadable values, hidden databases) are proven offline only in this run")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
