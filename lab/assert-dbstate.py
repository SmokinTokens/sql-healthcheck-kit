"""LAB ONLY: check that S41 ran as hc_reader and judged the planted database states.

lab/seed-dbstate.sql plants StateOffline (OFFLINE), StateSingle (ONLINE, SINGLE_USER),
StateRestricted (ONLINE, RESTRICTED_USER) and the control StateOnline (ONLINE, MULTI_USER), and
fails unless no other database is non-ONLINE or non-MULTI_USER. The reader's run must have
completed (this results.json exists) with StateRestricted never opened: not in "dbs", no
results.db entry, and "restricted_dbs" either ["StateRestricted"] (its probe failed and the
runner skipped it) or [] (the server did not offer it as accessible). The S41 result must then
be exactly:
  StateSingle  -> ["StateSingle", "ONLINE", "SINGLE_USER", <SINGLE_USER note>]
  StateRestricted -> ["StateRestricted", "ONLINE", "RESTRICTED_USER", <RESTRICTED_USER note>]
  StateOffline -> ["StateOffline", "OFFLINE", "MULTI_USER", <OFFLINE note>], or, when the reader
                  cannot see an OFFLINE row in sys.databases, the single fail-closed row
                  ["(not visible to this login)", "unknown", "unknown", "1 database(s) ..."]
and nothing else (StateOnline and every other database are not listed).

Usage: python3 lab/assert-dbstate.py OUT_DIR/results.json
Exit 0 = proof holds; 1 = invalid input, S41 errored, or a planted state was misjudged.
"""
import json
import sys

WIDTH = 4
SINGLE = ["StateSingle", "ONLINE", "SINGLE_USER",
          "ONLINE but SINGLE_USER: one connection at a time; confirm maintenance is over"]
RESTRICTED = ["StateRestricted", "ONLINE", "RESTRICTED_USER",
              "ONLINE but RESTRICTED_USER: only db_owner, dbcreator and sysadmin can connect; confirm it is intended"]
OFFLINE = ["StateOffline", "OFFLINE", "MULTI_USER",
           "OFFLINE: taken offline by a user action; confirm it is intended"]
HIDDEN_NAME = "(not visible to this login)"
HIDDEN = [HIDDEN_NAME, "unknown", "unknown",
          "1 database(s) have files in sys.master_files but no sys.databases row this login can see; "
          "state unknown"]


def _reject_constant(name):
    raise ValueError(name)


def main(path):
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
    dbs, restricted = data.get("dbs"), data.get("restricted_dbs")
    if not isinstance(dbs, list) or not isinstance(data["results"].get("db"), dict):
        print("FAIL: expected dbs list and results.db object")
        return 1
    if "StateRestricted" in dbs or "StateRestricted" in data["results"]["db"]:
        print("FAIL: the reader's run opened StateRestricted (RESTRICTED_USER)")
        return 1
    if restricted == ["StateRestricted"]:
        rhow = "its probe failed and the run skipped it"
    elif restricted == []:
        rhow = "the server did not offer it as accessible"
    else:
        print("FAIL: restricted_dbs is not [\"StateRestricted\"] or []")
        return 1
    check = server.get("S41")
    if not isinstance(check, dict):
        print("FAIL: S41 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S41 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S41 expected rows of {WIDTH} strings")
        return 1
    names = [r[0] for r in rows]
    if len(names) != len(set(names)):
        print("FAIL: S41 listed a database more than once")
        return 1
    got = {r[0]: r for r in rows}
    if got.get("StateSingle") != SINGLE:
        print("FAIL: S41 did not list StateSingle as ONLINE but SINGLE_USER (column mismatch or missing)")
        return 1
    if got.get("StateRestricted") != RESTRICTED:
        print("FAIL: S41 did not list StateRestricted as ONLINE but RESTRICTED_USER (column mismatch or missing)")
        return 1
    if "StateOnline" in got:
        print("FAIL: S41 listed StateOnline (ONLINE, MULTI_USER control)")
        return 1
    if "StateOffline" in got and HIDDEN_NAME in got:
        print("FAIL: S41 listed StateOffline and a not-visible row; only one may cover it")
        return 1
    if "StateOffline" in got:
        if got["StateOffline"] != OFFLINE:
            print("FAIL: S41 StateOffline row does not match (state, user_access or note)")
            return 1
        how = "StateOffline listed as OFFLINE"
        expect = {"StateSingle", "StateRestricted", "StateOffline"}
    elif HIDDEN_NAME in got:
        if got[HIDDEN_NAME] != HIDDEN:
            print("FAIL: S41 not-visible row does not count exactly one hidden database")
            return 1
        how = ("StateOffline hidden from the reader in sys.databases and counted by the fail-closed "
               "not-visible row")
        expect = {"StateSingle", "StateRestricted", HIDDEN_NAME}
    else:
        print("FAIL: S41 neither listed StateOffline nor counted it as not visible")
        return 1
    if set(got) != expect:
        print(f"FAIL: S41 listed unexpected database(s): {len(set(got) - expect)}")
        return 1
    print(f"proof: hc_reader ran S41 to completion (StateSingle listed as SINGLE_USER; StateRestricted "
          f"listed as RESTRICTED_USER and not opened: {rhow}; {how}; StateOnline control not listed)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("FAIL: expected one results.json path")
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
