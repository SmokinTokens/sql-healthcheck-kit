"""LAB ONLY: check that S52 ran as hc_reader and judged the planted chaining settings.

lab/seed-xdbchain.sql leaves 'cross db ownership chaining' at 0 (in use and configured),
creates ChainOn (DB_CHAINING ON, S52 must list it) and ChainOff (DB_CHAINING OFF, a control
S52 must not list). lab/run-lab.sh reads, as sa and after the reader's run, the option and
every database's chaining setting, and passes it here as 'XDB|<value_in_use>|<value>;'
followed by 'DB|<database_id>|<name>|<is_db_chaining_on>;' per database.

The proof holds only if:
  * sa's read shows the fixture exactly as planted (option 0/0, ChainOn 1, ChainOff 0), and
  * the reader's S52 rows are exactly the rows S52's rule predicts from sa's read, every
    column compared (name, scope, xdb_in_use, xdb_configured, note), so any other lab user
    database with chaining on must be listed too and master, tempdb and msdb never are, and
  * ChainOn is among them, and ChainOff and the server-option row are not.

Usage: python3 lab/assert-xdbchain.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S52 errored, or a planted setting was misjudged.
"""
import json
import math
import sys

WIDTH = 5
COLS = ["name", "scope", "xdb_in_use", "xdb_configured", "note"]
SERVER = ("(server option)", "(instance)")
SKIP_IDS = (1, 2, 4)  # master, tempdb, msdb: chaining on by design
NOTE_ON = ("on: every user database can take part in cross-database ownership chains, "
           "whatever its own setting")
NOTE_ON_PENDING_OFF = "on now; configured off, waits for RECONFIGURE"
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_DB_SERVER_ON = "DB_CHAINING on; the server option is on too, so this database takes part either way"
NOTE_DB = ("DB_CHAINING on: can be the source or target of an ownership chain with other databases "
           "that have it on (master, tempdb and msdb do by design)")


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


def _bit(s):
    return int(s) if s in ("0", "1") else None


def _dbid(s):
    # 1-9 ASCII digits only: str.isdigit() accepts superscripts that int() rejects.
    if not (1 <= len(s) <= 9) or not all("0" <= c <= "9" for c in s) or s[0] == "0":
        return None
    return int(s)


def parse_sa(text):
    """Return (in_use, configured, {name: (database_id, chaining)}) or None if malformed."""
    if not text or not text.endswith(";"):
        return None
    items = text[:-1].split(";")
    head = items[0].split("|")
    if len(head) != 3 or head[0] != "XDB":
        return None
    in_use, cfg = _bit(head[1]), _bit(head[2])
    if in_use is None or cfg is None:
        return None
    dbs, ids = {}, set()
    for item in items[1:]:
        parts = item.split("|")
        if len(parts) != 4 or parts[0] != "DB":
            return None
        _, sid, name, on = parts
        dbid, chain = _dbid(sid), _bit(on)
        if dbid is None or chain is None or not _name_ok(name) or name in dbs or dbid in ids:
            return None
        dbs[name] = (dbid, chain)
        ids.add(dbid)
    if not dbs:
        return None
    return in_use, cfg, dbs


def predict(in_use, cfg, dbs):
    """S52's rule applied to sa's read: {(name, scope): expected row}."""
    out = {}
    if in_use == 1 or cfg == 1:
        note = NOTE_ON if in_use == 1 and cfg == 1 else NOTE_ON_PENDING_OFF if in_use == 1 else NOTE_OFF_PENDING_ON
        out[SERVER] = [SERVER[0], SERVER[1], str(in_use), str(cfg), note]
    for name, (dbid, chain) in dbs.items():
        if chain == 1 and dbid not in SKIP_IDS:
            out[(name, "database")] = [name, "database", str(in_use), str(cfg),
                                       NOTE_DB_SERVER_ON if in_use == 1 else NOTE_DB]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'XDB|<in use>|<configured>;' then 'DB|<id>|<name>|<chaining>;' per database")
        return 1
    in_use, cfg, dbs = parsed
    if (in_use, cfg) != (0, 0):
        print("FAIL: sa's read of cross db ownership chaining is not 0 in use and 0 configured as planted")
        return 1
    if dbs.get("ChainOn", (0, 0))[1] != 1:
        print("FAIL: sa's read does not show ChainOn with DB_CHAINING on")
        return 1
    if "ChainOff" not in dbs or dbs["ChainOff"][1] != 0:
        print("FAIL: sa's read does not show ChainOff with DB_CHAINING off")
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
    check = server.get("S52")
    if not isinstance(check, dict):
        print("FAIL: S52 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S52 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S52 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S52 listed an item more than once")
            return 1
        got[key] = row
    want = predict(in_use, cfg, dbs)
    if ("ChainOn", "database") not in want:
        print("FAIL: sa's read does not predict ChainOn")
        return 1
    if any(k[0] == "ChainOff" for k in got):
        print("FAIL: S52 listed the ChainOff control")
        return 1
    for name in ("master", "tempdb", "msdb"):
        if any(k[0] == name for k in got):
            print(f"FAIL: S52 listed {name}, which has chaining on by design")
            return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name or scope shows
        # as that column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S52 row for {key[0]} differs from sa's read in: {', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S52 did not list {key[0]}, which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S52 listed {len(extra)} item(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S52 row for {key[0]} differs from sa's read in: {', '.join(diff)}")
            return 1
    others = len(want) - 1
    print(f"proof: hc_reader ran S52 and listed exactly the {len(want)} item(s) sa's read predicts "
          f"(server option off, not listed; ChainOn listed; ChainOff control, master, tempdb and msdb "
          f"not listed; {others} other user database(s) with chaining on)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
