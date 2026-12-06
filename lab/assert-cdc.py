"""LAB ONLY: check that S61 ran as hc_reader and judged the planted change data capture fixture.

lab/seed-cdc.sql creates CdcOn (EXEC sys.sp_cdc_enable_db) and the control CdcControl (CDC off,
not published, not a distributor). lab/run-lab.sh reads, as sa, every database's flags just before
(SA_PRE) and just after (SA_POST) the reader's run and passes both here, each as
'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_cdc_enabled>|<is_published>|<is_merge_published>|<is_distributor>|<log_reuse_wait_desc>;'
per database (a NULL number read as -1, a NULL log_reuse_wait_desc read as -).

log_reuse_wait_desc is the reason recorded at the last checkpoint and can change on its own, so
if any listed row or any flag differs between SA_PRE and SA_POST, the reader's run cannot be
judged: exit 4 (INCONCLUSIVE, not evidence; rerun the lab). Otherwise the proof holds only if:
  * sa's read shows the fixture exactly as planted, and every ONLINE user database has a
    documented flag value (so the reader's run must not be 'not judged'), and
  * the reader's S61 rows are exactly the rows S61's rule predicts from sa's read, every column
    compared (database, feature, log_reuse_wait, note), so any other lab user database with one
    of these flags must be listed too, and master, tempdb, model and msdb never are, and
  * CdcOn is among them and CdcControl is not.
Usage: python3 lab/assert-cdc.py OUT_DIR/results.json SA_PRE SA_POST
Exit 0 = proof holds; 1 = invalid input, S61 errored, or a planted flag was misjudged;
4 = sa's two reads differ (inconclusive).
"""
import json
import math
import sys

WIDTH = 4
COLS = ["database", "feature", "log_reuse_wait", "note"]
CDC = "change data capture"
PUB = "publication"
MERGE = "merge publication"
DIST = "distribution database"
NOTE = {
    CDC: ("CDC on: the log truncation point does not advance until the capture process has read the changes "
          "marked for capture (the CDC capture job, or the Log Reader Agent when transactional replication "
          "also runs), so if that process stops, the log can keep growing; may be deliberate"),
    PUB: ("transactional or snapshot publication: for transactional publications, log records marked for "
          "replication stay in the log until the Log Reader Agent has read them, so if it stops the log can "
          "keep growing; may be deliberate"),
    MERGE: ("merge publication: changes are tracked in this database for merge agents; listed so the "
            "replication topology is visible; may be deliberate"),
    DIST: ("distribution database: it stores replicated commands until distribution cleanup removes them, so "
           "it can keep growing if agents or cleanup jobs stop; may be deliberate"),
}
# Flag order in sa's read and the feature each flag lists.
FLAGS = (CDC, PUB, MERGE, DIST)
# name -> (is_cdc_enabled, is_published, is_merge_published, is_distributor) as planted
SEEDED = {"CdcOn": (1, 0, 0, 0), "CdcControl": (0, 0, 0, 0)}
# Documented log_reuse_wait_desc values (sys.databases); '-' is a NULL.
WAITS = {"NOTHING", "CHECKPOINT", "LOG_BACKUP", "ACTIVE_BACKUP_OR_RESTORE", "ACTIVE_TRANSACTION",
         "DATABASE_MIRRORING", "REPLICATION", "DATABASE_SNAPSHOT_CREATION", "LOG_SCAN", "AVAILABILITY_REPLICA",
         "OLDEST_PAGE", "XTP_CHECKPOINT", "SLOG_SCAN", "OTHER_TRANSIENT", "-"}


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
    """Return {name: (database_id, state, is_snapshot, (cdc, pub, merge, dist), wait)} or None."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    dbs, ids = {}, set()
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 10 or parts[0] != "DB":
            return None
        _, sid, name, st, snap, cdc, pub, merge, dist, wait = parts
        dbid, state = _num(sid), _num(st, True)
        flags = tuple(_num(v, True) for v in (cdc, pub, merge, dist))
        if dbid is None or dbid == 0 or state is None or snap not in ("0", "1") or None in flags \
                or wait not in WAITS or not _name_ok(name) or name in dbs or dbid in ids:
            return None
        dbs[name] = (dbid, state, int(snap), flags, wait)
        ids.add(dbid)
    if not dbs:
        return None
    return dbs


def judged(dbid, state, snap):
    return dbid > 4 and snap == 0 and state == 0


def unreadable(dbs):
    return sorted(n for n, (i, st, sn, flags, _w) in dbs.items()
                  if judged(i, st, sn) and any(f not in (0, 1) for f in flags))


def predict(dbs):
    """S61's rule applied to sa's read: {(database, feature): expected row}."""
    out = {}
    for name, (dbid, state, snap, flags, wait) in dbs.items():
        if not judged(dbid, state, snap):
            continue
        shown = "(not recorded)" if wait == "-" else wait
        for feature, flag in zip(FLAGS, flags):
            if flag == 1:
                out[(name, feature)] = [name, feature, shown, NOTE[feature]]
    return out


def _diff(a, b):
    return [COLS[i] for i in range(WIDTH) if a[i] != b[i]]


def stable(pre, post):
    """True if nothing S61 judges changed between sa's two reads: the same databases with the same
    ids, states and flags, and the same predicted rows (so log_reuse_wait of every listed row)."""
    def key(dbs):
        return {n: v[:4] for n, v in dbs.items()}
    return key(pre) == key(post) and predict(pre) == predict(post)


def main(path, pre_text, sa_text):
    pre, dbs = parse_sa(pre_text), parse_sa(sa_text)
    if pre is None or dbs is None:
        print("FAIL: SA_READ is not 'DB|<id>|<name>|<state>|<is_snapshot>|<cdc>|<published>|"
              "<merge_published>|<distributor>|<log_reuse_wait_desc>;' per database")
        return 1
    if not stable(pre, dbs):
        print("INCONCLUSIVE: sa's reads before and after the reader's run differ (flags or a listed "
              "log_reuse_wait changed), so the reader's S61 rows cannot be judged; not evidence, rerun the lab")
        return 4
    for name, want in SEEDED.items():
        got = dbs.get(name)
        if got is None or not judged(*got[:3]) or got[3] != want:
            print(f"FAIL: sa's read does not show {name} as planted (seed-cdc.sql)")
            return 1
    bad = unreadable(dbs)
    if bad:
        print(f"FAIL: sa's read has {len(bad)} ONLINE user database(s) with no documented flag value; "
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
    check = server.get("S61")
    if not isinstance(check, dict):
        print("FAIL: S61 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S61 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S61 expected rows of {WIDTH} strings")
        return 1
    got = {}
    for row in rows:
        key = (row[0], row[1])
        if key in got:
            print("FAIL: S61 listed an item more than once")
            return 1
        got[key] = row
    want = predict(dbs)
    if ("CdcOn", CDC) not in want:
        print("FAIL: sa's read does not predict CdcOn")
        return 1
    if any(k[0] == "CdcControl" for k in got):
        print("FAIL: S61 listed the CdcControl control")
        return 1
    for name in ("master", "tempdb", "model", "msdb"):
        if any(k[0] == name for k in got):
            print(f"FAIL: S61 listed the system database {name}")
            return 1
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    for key in missing:
        # Pair a missing row with the closest unexpected row so a wrong name or feature shows
        # as that column, not only as one missing and one extra row.
        if extra:
            best = min(extra, key=lambda k: len(_diff(got[k], want[key])))
            print(f"FAIL: S61 row for {key[0]} ({key[1]}) differs from sa's read in: "
                  f"{', '.join(_diff(got[best], want[key]))}")
        else:
            print(f"FAIL: S61 did not list {key[0]} ({key[1]}), which sa's read predicts")
        return 1
    if extra:
        print(f"FAIL: S61 listed {len(extra)} item(s) sa's read does not predict")
        return 1
    for key, row in want.items():
        diff = _diff(got[key], row)
        if diff:
            print(f"FAIL: S61 row for {key[0]} ({key[1]}) differs from sa's read in: {', '.join(diff)}")
            return 1
    others = len(want) - 1
    print(f"proof: hc_reader ran S61 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(CdcOn change data capture listed with log_reuse_wait {want[('CdcOn', CDC)][2]}; CdcControl control "
          f"and system databases not listed; {others} other row(s)). NOTE: publication, merge publication, "
          f"distribution database and the not-judged branches (unreadable flags, hidden databases) are proven "
          f"offline only in this run; sa's reads before and after the reader's run agreed")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("FAIL: expected a results.json path, SA_PRE and SA_POST")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
