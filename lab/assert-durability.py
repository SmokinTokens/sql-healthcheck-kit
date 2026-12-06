"""LAB ONLY: check that S59 ran as hc_reader and judged the planted durability and checkpoint settings.

lab/seed-durability.sql creates DurForced (DELAYED_DURABILITY = FORCED), DurAllowed (ALLOWED),
LegacyCkpt (TARGET_RECOVERY_TIME = 0 SECONDS) and the control DurControl (defaults: DISABLED,
60 seconds). lab/run-lab.sh reads, as sa and after the reader's run, every database's settings
and passes them here as
'DB|<database_id>|<name>|<state>|<is_snapshot>|<delayed_durability>|<target_recovery_time_in_seconds>;'
per database (NULL read as -1).

The proof holds only if:
  * sa's read shows the fixture exactly as planted, and every ONLINE user database has a
    documented value (so the reader's run must not be 'not judged'), and
  * the reader's S59 rows are exactly the rows S59's rule predicts from sa's read, every
    column compared (database, setting, value, concern, note), so any other lab user database
    with delayed durability or target recovery time 0 must be listed too, and master, tempdb,
    model and msdb never are, and
  * DurForced, DurAllowed and LegacyCkpt are among them and DurControl is not.

Usage: python3 lab/assert-durability.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S59 errored, or a planted setting was misjudged.
"""
import json
import math
import sys

WIDTH = 5
COLS = ["database", "setting", "value", "concern", "note"]
DD = "delayed durability"
TRT = "target recovery time"
NOTE_FORCED = ("FORCED: single-database commits are delayed durable (cross-database, distributed and "
               "change-tracked ones stay fully durable), so recent commits can be lost on a crash, "
               "restart or failover")
NOTE_ALLOWED = ("ALLOWED: a transaction that asks for delayed durability can be lost on a crash, "
                "restart or failover after its commit; other commits stay fully durable")
NOTE_LEGACY = ("legacy automatic checkpoints (paced by the server recovery interval option); indirect "
               "checkpoints with 60 seconds are the default for databases created on SQL Server 2016 "
               "and later")
# name -> (delayed_durability, target_recovery_time_in_seconds) as planted
SEEDED = {"DurForced": (2, 60), "DurAllowed": (1, 60), "LegacyCkpt": (0, 0), "DurControl": (0, 60)}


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
    """Return {name: (database_id, state, is_snapshot, dd, trt)} or None if malformed."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    dbs, ids = {}, set()
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "DB":
            return None
        _, sid, name, st, snap, dd, trt = parts
        dbid, state = _num(sid), _num(st, True)
        dd_v, trt_v = _num(dd, True), _num(trt, True)
        if dbid is None or dbid == 0 or state is None or snap not in ("0", "1") or dd_v is None \
                or trt_v is None or not _name_ok(name) or name in dbs or dbid in ids:
            return None
        dbs[name] = (dbid, state, int(snap), dd_v, trt_v)
        ids.add(dbid)
    if not dbs:
        return None
    return dbs


def judged(dbid, state, snap):
    return dbid > 4 and snap == 0 and state == 0


def unreadable(dbs):
    return sorted(n for n, (i, st, sn, dd, trt) in dbs.items()
                  if judged(i, st, sn) and (dd not in (0, 1, 2) or trt < 0))


def predict(dbs):
    """S59's rule applied to sa's read: {(database, setting): expected row}."""
    out = {}
    for name, (dbid, state, snap, dd, trt) in dbs.items():
        if not judged(dbid, state, snap):
            continue
        if dd == 2:
            out[(name, DD)] = [name, DD, "FORCED", "medium", NOTE_FORCED]
        elif dd == 1:
            out[(name, DD)] = [name, DD, "ALLOWED", "low", NOTE_ALLOWED]
        if trt == 0:
            out[(name, TRT)] = [name, TRT, "0", "low", NOTE_LEGACY]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    dbs = parse_sa(sa_text)
    if dbs is None:
        print("FAIL: SA_READ is not 'DB|<id>|<name>|<state>|<is_snapshot>|<delayed_durability>|"
              "<target_recovery_time>;' per database")
        return 1
    for name, (dd, trt) in SEEDED.items():
        got = dbs.get(name)
        if got is None or not judged(*got[:3]) or (got[3], got[4]) != (dd, trt):
            print(f"FAIL: sa's read does not show {name} as planted (seed-durability.sql)")
            return 1
    bad = unreadable(dbs)
    if bad:
        print(f"FAIL: sa's read has {len(bad)} ONLINE user database(s) with no documented value; "
              "the proof needs every value readable")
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
    check = server.get("S59")
    if not isinstance(check, dict):
        print("FAIL: S59 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S59 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S59 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S59 listed an item more than once")
            return 1
        got[key] = row
    want = predict(dbs)
    for key in ((("DurForced", DD)), ("DurAllowed", DD), ("LegacyCkpt", TRT)):
        if key not in want:
            print(f"FAIL: sa's read does not predict {key[0]}")
            return 1
    if any(k[0] == "DurControl" for k in got):
        print("FAIL: S59 listed the DurControl control")
        return 1
    for name in ("master", "tempdb", "model", "msdb"):
        if any(k[0] == name for k in got):
            print(f"FAIL: S59 listed the system database {name}")
            return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name or setting shows
        # as that column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S59 row for {key[0]} ({key[1]}) differs from sa's read in: "
                  f"{', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S59 did not list {key[0]} ({key[1]}), which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S59 listed {len(extra)} item(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S59 row for {key[0]} ({key[1]}) differs from sa's read in: {', '.join(diff)}")
            return 1
    others = len(want) - 3
    print(f"proof: hc_reader ran S59 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(DurForced FORCED, DurAllowed ALLOWED, LegacyCkpt target 0 listed; DurControl control and "
          f"system databases not listed; {others} other row(s)). NOTE: the not-judged branches "
          f"(unreadable values, hidden databases) are proven offline only in this run")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
