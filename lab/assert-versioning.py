"""LAB ONLY: check that S60 ran as hc_reader and judged the planted parameterization and row versioning settings.

lab/seed-versioning.sql creates ParamForced (PARAMETERIZATION FORCED), SnapAllow
(ALLOW_SNAPSHOT_ISOLATION ON), RcsiOn (READ_COMMITTED_SNAPSHOT ON) and the control VerControl
(defaults: SIMPLE, OFF, OFF). lab/run-lab.sh reads, as sa and after the reader's run, every
database's settings and passes them here as
'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_parameterization_forced>|<snapshot_isolation_state>|<is_read_committed_snapshot_on>;'
per database (NULL read as -1).

The proof holds only if:
  * sa's read shows the fixture exactly as planted, and every ONLINE user database has a
    documented value (so the reader's run must not be 'not judged'), and
  * the reader's S60 rows are exactly the rows S60's rule predicts from sa's read, every
    column compared (database, setting, value, note), so any other lab user database with one
    of these settings must be listed too, and master, tempdb, model and msdb never are, and
  * ParamForced, SnapAllow and RcsiOn are among them and VerControl is not.

Usage: python3 lab/assert-versioning.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S60 errored, or a planted setting was misjudged.
"""
import json
import math
import sys

WIDTH = 4
COLS = ["database", "setting", "value", "note"]
PF = "parameterization"
SI = "allow snapshot isolation"
RC = "read committed snapshot"
NOTE_FORCED = ("FORCED: eligible literals in ad hoc queries become parameters (Microsoft lists exceptions), "
               "so queries that differ only in values can share one plan that may suit some values badly; "
               "may be deliberate")
NOTE_SI = {
    1: ("ON", "ON: transactions may use SNAPSHOT isolation, and changes keep row versions in the version "
              "store (tempdb, or this database when ADR is on); may be deliberate"),
    2: ("PENDING_OFF", "PENDING_OFF: being turned off; it waits for the transactions that were active when "
                       "it was set to finish"),
    3: ("PENDING_ON", "PENDING_ON: being turned on; it waits for the transactions that were changing data "
                      "when it was set to finish, and SNAPSHOT transactions cannot use this database until "
                      "it is ON"),
}
NOTE_RCSI = ("ON: READ COMMITTED reads use row versions instead of shared locks, so readers and writers block "
             "each other less, and changes keep row versions in the version store (tempdb, or this database "
             "when ADR is on); may be deliberate")
# name -> (is_parameterization_forced, snapshot_isolation_state, is_read_committed_snapshot_on) as planted
SEEDED = {"ParamForced": (1, 0, 0), "SnapAllow": (0, 1, 0), "RcsiOn": (0, 0, 1), "VerControl": (0, 0, 0)}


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
    """Return {name: (database_id, state, is_snapshot, pf, si, rc)} or None if malformed."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    dbs, ids = {}, set()
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 8 or parts[0] != "DB":
            return None
        _, sid, name, st, snap, pf, si, rc = parts
        dbid, state = _num(sid), _num(st, True)
        pf_v, si_v, rc_v = _num(pf, True), _num(si, True), _num(rc, True)
        if dbid is None or dbid == 0 or state is None or snap not in ("0", "1") or pf_v is None \
                or si_v is None or rc_v is None or not _name_ok(name) or name in dbs or dbid in ids:
            return None
        dbs[name] = (dbid, state, int(snap), pf_v, si_v, rc_v)
        ids.add(dbid)
    if not dbs:
        return None
    return dbs


def judged(dbid, state, snap):
    return dbid > 4 and snap == 0 and state == 0


def unreadable(dbs):
    return sorted(n for n, (i, st, sn, pf, si, rc) in dbs.items()
                  if judged(i, st, sn) and (pf not in (0, 1) or si not in (0, 1, 2, 3) or rc not in (0, 1)))


def predict(dbs):
    """S60's rule applied to sa's read: {(database, setting): expected row}."""
    out = {}
    for name, (dbid, state, snap, pf, si, rc) in dbs.items():
        if not judged(dbid, state, snap):
            continue
        if pf == 1:
            out[(name, PF)] = [name, PF, "FORCED", NOTE_FORCED]
        if si in NOTE_SI:
            out[(name, SI)] = [name, SI, NOTE_SI[si][0], NOTE_SI[si][1]]
        if rc == 1:
            out[(name, RC)] = [name, RC, "ON", NOTE_RCSI]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    dbs = parse_sa(sa_text)
    if dbs is None:
        print("FAIL: SA_READ is not 'DB|<id>|<name>|<state>|<is_snapshot>|<parameterization_forced>|"
              "<snapshot_isolation_state>|<read_committed_snapshot>;' per database")
        return 1
    for name, want in SEEDED.items():
        got = dbs.get(name)
        if got is None or not judged(*got[:3]) or got[3:] != want:
            print(f"FAIL: sa's read does not show {name} as planted (seed-versioning.sql)")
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
    check = server.get("S60")
    if not isinstance(check, dict):
        print("FAIL: S60 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S60 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S60 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S60 listed an item more than once")
            return 1
        got[key] = row
    want = predict(dbs)
    for key in (("ParamForced", PF), ("SnapAllow", SI), ("RcsiOn", RC)):
        if key not in want:
            print(f"FAIL: sa's read does not predict {key[0]}")
            return 1
    if any(k[0] == "VerControl" for k in got):
        print("FAIL: S60 listed the VerControl control")
        return 1
    for name in ("master", "tempdb", "model", "msdb"):
        if any(k[0] == name for k in got):
            print(f"FAIL: S60 listed the system database {name}")
            return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name or setting shows
        # as that column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S60 row for {key[0]} ({key[1]}) differs from sa's read in: "
                  f"{', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S60 did not list {key[0]} ({key[1]}), which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S60 listed {len(extra)} item(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S60 row for {key[0]} ({key[1]}) differs from sa's read in: {', '.join(diff)}")
            return 1
    others = len(want) - 3
    print(f"proof: hc_reader ran S60 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(ParamForced FORCED, SnapAllow snapshot isolation ON, RcsiOn read committed snapshot ON listed; "
          f"VerControl control and system databases not listed; {others} other row(s)). NOTE: the PENDING "
          f"states and not-judged branches (unreadable values, hidden databases) are proven offline only "
          f"in this run")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
