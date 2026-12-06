"""LAB ONLY: check that S63 ran as hc_reader and judged the planted auto create statistics and
recursive triggers settings.

lab/seed-autostats.sql creates NoAutoCreate (AUTO_CREATE_STATISTICS OFF), RecTrig
(RECURSIVE_TRIGGERS ON) and the control AcsControl (both defaults).
lab/run-lab.sh reads, as sa and after the reader's run, every database's settings and passes them
here as
'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_auto_create_stats_on>|<is_recursive_triggers_on>;'
per database (NULL read as -1).

The proof holds only if:
  * sa's read shows the fixture exactly as planted, and every ONLINE user database has a
    documented value (so the reader's run must not be 'not judged'), and
  * the reader's S63 rows are exactly the rows S63's rule predicts from sa's read, every
    column compared (database, setting, value, concern, note), and master, tempdb, model and
    msdb never are listed, and
  * NoAutoCreate and RecTrig are listed and AcsControl is not, and
  * both settings are at their defaults for new databases, so the listed rows are exactly the two
    seeded ones: any other lab database with a non-default value is a fixture surprise and fails
    the proof.

Usage: python3 lab/assert-autostats.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S63 errored, or a planted setting was misjudged.
"""
import json
import math
import sys

WIDTH = 5
COLS = ["database", "setting", "value", "concern", "note"]
NOTE_ACS = ("OFF: the optimizer does not create the single-column statistics it would use at compile time, "
            "so estimates and query plans can be poor; the default is ON")
NOTE_RT = ("ON: an AFTER trigger can fire itself again through its own changes while the server nested "
           "triggers option allows nesting (up to 32 levels); the default is OFF; may be deliberate")
# name -> (is_auto_create_stats_on, is_recursive_triggers_on) as planted
SEEDED = {"NoAutoCreate": (0, 0), "RecTrig": (1, 1), "AcsControl": (1, 0)}
EXPECTED = {("NoAutoCreate", "auto create statistics"):
            ["NoAutoCreate", "auto create statistics", "OFF", "medium", NOTE_ACS],
            ("RecTrig", "recursive triggers"):
            ["RecTrig", "recursive triggers", "ON", "low", NOTE_RT]}
SYSTEM = ("master", "tempdb", "model", "msdb")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S63" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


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
    """Return {name: (database_id, state, is_snapshot, auto_create, recursive)} or None if malformed."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    dbs, ids = {}, set()
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "DB":
            return None
        _, sid, name, st, snap, acs, rt = parts
        dbid, state = _num(sid), _num(st, True)
        acs_v, rt_v = _num(acs, True), _num(rt, True)
        if dbid is None or dbid == 0 or state is None or snap not in ("0", "1") \
                or acs_v is None or rt_v is None or not _name_ok(name) or name in dbs or dbid in ids:
            return None
        dbs[name] = (dbid, state, int(snap), acs_v, rt_v)
        ids.add(dbid)
    if not dbs:
        return None
    return dbs


def judged(dbid, state, snap):
    return dbid > 4 and snap == 0 and state == 0


def unreadable(dbs):
    return sorted(n for n, (i, st, sn, acs, rt) in dbs.items()
                  if judged(i, st, sn) and (acs not in (0, 1) or rt not in (0, 1)))


def predict(dbs):
    """S63's rule applied to sa's read: {(database, setting): expected row}."""
    out = {}
    for name, (dbid, state, snap, acs, rt) in dbs.items():
        if not judged(dbid, state, snap):
            continue
        if acs == 0:
            out[(name, "auto create statistics")] = [name, "auto create statistics", "OFF", "medium", NOTE_ACS]
        if rt == 1:
            out[(name, "recursive triggers")] = [name, "recursive triggers", "ON", "low", NOTE_RT]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    dbs = parse_sa(sa_text)
    if dbs is None:
        print("FAIL: SA_READ is not 'DB|<id>|<name>|<state>|<is_snapshot>|"
              "<is_auto_create_stats_on>|<is_recursive_triggers_on>;' per database")
        return 1
    for name, want in SEEDED.items():
        got = dbs.get(name)
        if got is None or not judged(*got[:3]) or got[3:] != want:
            print(f"FAIL: sa's read does not show {name} as planted (seed-autostats.sql)")
            return 1
    bad = unreadable(dbs)
    if bad:
        print(f"FAIL: sa's read has {len(bad)} ONLINE user database(s) with no documented value; "
              "the proof needs every value readable")
        return 1
    want = predict(dbs)
    if want != EXPECTED:
        others = sorted(set(want) - set(EXPECTED))
        print(f"FAIL: sa's read predicts {len(others)} unexpected non-default setting(s); the fixture "
              "expects exactly NoAutoCreate (auto create statistics OFF) and RecTrig (recursive triggers ON)")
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
    check = server.get("S63")
    if not isinstance(check, dict):
        print("FAIL: S63 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S63 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S63 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S63 listed a database and setting more than once")
            return 1
        got[key] = row
    if any(k[0] == "AcsControl" for k in got):
        print("FAIL: S63 listed the AcsControl control")
        return 1
    for name in SYSTEM:
        if any(k[0] == name for k in got):
            print(f"FAIL: S63 listed the system database {name}")
            return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name or setting shows as
        # that column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S63 row for {key[0]} ({key[1]}) differs from sa's read in: "
                  f"{', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S63 did not list {key[0]} ({key[1]}), which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S63 listed {len(extra)} row(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S63 row for {key[0]} ({key[1]}) differs from sa's read in: {', '.join(diff)}")
            return 1
    print(f"proof: hc_reader ran S63 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(NoAutoCreate auto create statistics OFF, RecTrig recursive triggers ON; AcsControl "
          f"control, other lab databases and system databases not listed). NOTE: the not-judged branches "
          f"(unreadable values, hidden databases) are proven offline only in this run")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
