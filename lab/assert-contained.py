"""LAB ONLY: check that S50 ran as hc_reader and judged the planted containment settings.

lab/seed-contained.sql turns 'contained database authentication' on (in use and configured),
creates ContainPartial (CONTAINMENT = PARTIAL, S50 must list it) and ContainNone
(CONTAINMENT = NONE, a control S50 must not list). lab/run-lab.sh reads, as sa and after the
reader's run, the option and every database's containment, and passes it here as
'CDA|<value_in_use>|<value>;' followed by 'DB|<name>|<containment>|<containment_desc>;' per
database.

The proof holds only if:
  * sa's read shows the fixture exactly as planted (option 1/1, ContainPartial 1 PARTIAL,
    ContainNone 0 NONE), and
  * the reader's S50 rows are exactly the rows S50's rule predicts from sa's read, every
    column compared (name, containment, cda_in_use, cda_configured, note), so any other lab
    database that is contained must be listed too, and
  * the server-option row and ContainPartial are among them and ContainNone is not.

Usage: python3 lab/assert-contained.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S50 errored, or a planted setting was misjudged.
"""
import json
import sys

WIDTH = 5
COLS = ["name", "containment", "cda_in_use", "cda_configured", "note"]
SERVER = ("(server option)", "(instance)")
NOTE_ON = ("on: contained databases can be created or attached, and their users with passwords "
           "can connect without a server login")
NOTE_ON_PENDING_OFF = "on now; configured off, waits for RECONFIGURE"
NOTE_OFF_PENDING_ON = "off now; configured on, takes effect at RECONFIGURE"
NOTE_DB_ON = "contained users with passwords can connect to this database without a server login"
NOTE_DB_OFF = ("contained database authentication is off in use, so contained users cannot connect "
               "now; they can once it is on")


def _reject_constant(name):
    raise ValueError(name)


def _name_ok(s):
    return 1 <= len(s) <= 128 and all(c.isascii() and (c.isalnum() or c in "_-") for c in s)


def _bit(s):
    return int(s) if s in ("0", "1") else None


def parse_sa(text):
    """Return (in_use, configured, {db: (containment, desc)}) or None if malformed."""
    if not text or not text.endswith(";"):
        return None
    items = text[:-1].split(";")
    head = items[0].split("|")
    if len(head) != 3 or head[0] != "CDA":
        return None
    in_use, cfg = _bit(head[1]), _bit(head[2])
    if in_use is None or cfg is None:
        return None
    dbs = {}
    for item in items[1:]:
        parts = item.split("|")
        if len(parts) != 4 or parts[0] != "DB":
            return None
        _, name, cont, desc = parts
        if not _name_ok(name) or cont not in ("0", "1", "2") or not _name_ok(desc) or name in dbs:
            return None
        dbs[name] = (int(cont), desc)
    if not dbs:
        return None
    return in_use, cfg, dbs


def predict(in_use, cfg, dbs):
    """S50's rule applied to sa's read: {(name, containment): expected row}."""
    out = {}
    if in_use == 1 or cfg == 1:
        note = NOTE_ON if in_use == 1 and cfg == 1 else NOTE_ON_PENDING_OFF if in_use == 1 else NOTE_OFF_PENDING_ON
        out[SERVER] = [SERVER[0], SERVER[1], str(in_use), str(cfg), note]
    for name, (cont, desc) in dbs.items():
        if cont != 0:
            out[(name, desc)] = [name, desc, str(in_use), str(cfg), NOTE_DB_ON if in_use == 1 else NOTE_DB_OFF]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'CDA|<in use>|<configured>;' then 'DB|<name>|<containment>|<desc>;' per database")
        return 1
    in_use, cfg, dbs = parsed
    if (in_use, cfg) != (1, 1):
        print("FAIL: sa's read of contained database authentication is not 1 in use and 1 configured as planted")
        return 1
    if dbs.get("ContainPartial") != (1, "PARTIAL"):
        print("FAIL: sa's read does not show ContainPartial as PARTIAL")
        return 1
    if dbs.get("ContainNone") != (0, "NONE"):
        print("FAIL: sa's read does not show ContainNone as NONE")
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
    check = server.get("S50")
    if not isinstance(check, dict):
        print("FAIL: S50 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S50 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S50 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S50 listed an item more than once")
            return 1
        got[key] = row
    want = predict(in_use, cfg, dbs)
    if SERVER not in want or ("ContainPartial", "PARTIAL") not in want:
        print("FAIL: sa's read does not predict the server row and ContainPartial")
        return 1
    if ("ContainNone", "NONE") in got or any(k[0] == "ContainNone" for k in got):
        print("FAIL: S50 listed the ContainNone control")
        return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong containment label or
        # name shows as that column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S50 row for {key[0]} differs from sa's read in: {', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S50 did not list {key[0]}, which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S50 listed {len(extra)} item(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S50 row for {key[0]} differs from sa's read in: {', '.join(diff)}")
            return 1
    others = len(want) - 2
    print(f"proof: hc_reader ran S50 and listed exactly the {len(want)} item(s) sa's read predicts "
          f"(server option on, ContainPartial PARTIAL listed; ContainNone control not listed; "
          f"{others} other contained database(s))")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
