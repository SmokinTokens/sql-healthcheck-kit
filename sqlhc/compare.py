"""Compare two sqlhc results.json runs: a before/after (re-check) report.

Usage: python3 -m sqlhc.compare BEFORE.json AFTER.json [--out DIR]

Each finding row is one item. An item is matched across runs by its check id,
its scope (instance or database) and the check's key columns (for example the
login name, or table + index). Values outside the key (sizes, counts, dates)
may move without making an item new.

Status per item:
  fixed      - in BEFORE, absent in AFTER, and AFTER really ran that check there
  new        - absent in BEFORE, present in AFTER, and BEFORE really ran it there
  unchanged  - in both, same values
  changed    - in both (same key), but some non-key value differs (still open)
  unknown    - the check errored, the database was not checked in one run, or a
               server restart emptied the counters the check reads, so the tool
               cannot say. An error is never reported as a fix.

Read-only: it reads two JSON files and writes two new files. It never connects
to a server. It refuses to overwrite an existing report.
"""
import argparse
import datetime
import json
import os
import re
import sys

from .checks import DB_CHECKS, SERVER_CHECKS
from .runner import SEV_ORDER, esc, row_severity

INSTANCE = "(instance)"
NOT_IN_RUN = "check not in this run (older kit version?)"
MAX_INPUT = 64 * 1024 * 1024

# Key columns per check: they say WHICH thing a row is about. Other columns are
# measurements and may change between runs. Unknown check ids use the whole row.
KEY_COLS = {
    "S02": ["database"], "S03": ["database"], "S04": ["database"], "S05": ["database"],
    "S06": ["database", "file"], "S07": ["setting"], "S08": ["login"], "S09": ["login"],
    # S10 has at most one row (principal_id = 1 is always sa, even if renamed): a
    # rename is a changed detail, not a fix plus a new finding. Same for S11.
    "S10": [], "S11": [], "S13": ["database", "table", "equality", "inequality", "include"],
    "D01": ["table"], "D02": ["table", "index_a", "index_b"], "D03": ["table", "narrower_index", "covered_by"],
    "D04": ["table", "constraint"], "D05": ["table", "index"], "S21": ["database", "file"],
    "S22": ["database", "file_id", "page_id"], "S23": ["database"],
    "S24": ["job"], "S25": ["job"], "D07": ["user"], "D08": [],
    # D09/D10 return at most one row per database: a new VLF count or wait reason
    # is a changed detail, not a fix plus a new finding.
    "D09": [], "D10": [],
    # D11: at most one row per database (sys.database_query_store_options), so a state
    # change (OFF -> READ_ONLY) is a changed detail, not a fix plus a new finding.
    "D11": [],
    # D12: the issue is part of the key because the database-level rows (AUTO_UPDATE OFF,
    # not readable) have an empty table/statistic; dates, row counts and modification
    # counts are details. stale -> stale (NORECOMPUTE) shows as fixed plus new.
    "D12": ["issue", "table", "statistic"],
    "S26": ["database"], "S27": ["database"],
    # S29: one row per certificate name (unique in master); counts and dates are details.
    "S29": ["certificate"],
    # S31: one row per volume, keyed by its label: a resized mounted volume is a changed
    # detail. Linux reports no mount point, so the label there already holds the exact
    # size the query groups by ("(not reported, 100.0 GB, 107374182400 bytes)"): two
    # sizes that round to the same GB stay apart, and a resize shows as new + unknown,
    # never as fixed.
    "S31": ["volume"],
    # S34: one row per setting name; values and the note are details.
    "S34": ["setting"],
    # S33: one row per database; a new owner or issue is a changed detail.
    "S33": ["database"],
    # S32: one row per uncovered condition (fixed list of 10); the issue and alert count
    # are details, so 'no enabled alert' -> 'notifies no operator' is changed, not fixed.
    "S32": ["condition"],
    # S35: at most one row (the instance's release); build number and state are details.
    "S35": ["release"],
    # S36: at most one row (the engine service). The service name is a detail too: a
    # missing engine row shows a placeholder name, and N -> unknown must be 'changed',
    # never a fix plus a new finding.
    "S36": [],
    # S37: at most one row (the server's MAXDOP); values, layout and note are details.
    "S37": [],
    # S38: one row per tempdb data file (logical name); sizes, growth and issues are
    # details, so a regrown file is changed, not fixed plus new.
    "S38": ["file"],
    # S39: at most one row (the instance's memory model); model, cap and note are
    # details, so unknown model -> LOCK_PAGES at the default cap is changed, not fixed plus new.
    "S39": [],
    # S40: at most one row (the instance's cost threshold); values, schedulers and note
    # are details, so 5 in use -> 5 waiting for RECONFIGURE is changed, not fixed plus new.
    "S40": [],
    # S41: one row per database (or the single '(not visible to this login)' row); state,
    # access and note are details, so RECOVERY_PENDING -> SUSPECT is changed, not fixed plus new.
    "S41": ["database"],
    # S42: one row per extra permission on one securable, keyed by the numeric major_id
    # (never the display name, which can be a fallback); state (GRANT vs
    # GRANT_WITH_GRANT_OPTION), name and note are details, so adding the grant option is changed.
    "S42": ["permission", "class", "securable_id"],
    # S43: one catch-all mapping per linked server, keyed by the numeric server_id (never the
    # name); a renamed link, another remote login or an rpc/data access change is changed.
    "S43": ["server_id"],
    # S44: one row per enabled logon trigger, keyed by the numeric object_id (never the name);
    # a rename or a later modify_date is changed. Dropped and recreated (new object_id) is
    # fixed plus new. S45 is info (context only), so compare never reads it.
    "S44": ["object_id"],
    "S46": ["scope", "audit_id"],
    # S47: at most one row (the Agent service); status, start mode and note are details,
    # so Stopped -> Manual-but-running is changed, not fixed plus new.
    "S47": [],
    "S48": ["database", "file"],
    # S49: one row per (proxy, grantee), keyed by the numeric proxy_id plus the grantee type and
    # exact SID (msdb sysproxylogin holds one row per principal), never the display name: a
    # renamed proxy or principal, another subsystem set or credential is changed; a same-name
    # principal with a new SID is fixed plus new.
    "S49": ["proxy_id", "grantee_type", "grantee_sid"],
    # S50: one row for the server option (name '(server option)', containment '(instance)') and
    # one per contained database. containment is in the key so a database that happens to be
    # named '(server option)' cannot match the server row; option values and note are details.
    "S50": ["name", "containment"],
    # S51: at most one row (the default trace option); values and note are details, so off ->
    # pending-on is changed, not fixed plus new.
    "S51": [],
    # S52: one row for the server option (name '(server option)', scope '(instance)') and one
    # per user database with DB_CHAINING on (scope 'database'), so a database named
    # '(server option)' cannot match the server row; option values and note are details.
    "S52": ["name", "scope"],
    # S53: one row per startup procedure in master, keyed on schema and name (a procedure dropped
    # and recreated under the same name is changed, with new dates); the sentinel rows use
    # parenthesised names no real procedure row can share with the same schema.
    "S53": ["schema", "procedure"],
    # S54: at most one row (the instance's plan cache), so a singleton; sizes and note are details.
    "S54": [],
    # S55: at most one row (the backup checksum default option); values and note are details,
    # so off -> pending-on is changed, not fixed plus new.
    "S55": [],
    # S56: one row per listed option, keyed on the option name; values, pending and note are
    # details, so a pending change to an option is changed, not fixed plus new.
    "S56": ["option"],
    # S57: one row per listed option, keyed on the option name; values, pending and note are
    # details, so on -> configured off (pending) is changed, not fixed plus new.
    "S57": ["option"],
    # S58: at most one row (the server default fill factor); values, pending and note are
    # details, so a pending change is changed, not fixed plus new.
    "S58": [],
    # S59: one row per database and setting (delayed durability, target recovery time);
    # value, concern and note are details, so ALLOWED -> FORCED is changed, not fixed plus new.
    "S59": ["database", "setting"],
    # S60: one row per database and setting (parameterization, snapshot isolation, read
    # committed snapshot); value and note are details, so PENDING_ON -> ON is changed.
    "S60": ["database", "setting"],
    # S61: one row per database and feature (CDC, publication, merge publication,
    # distribution database); log_reuse_wait and note are details, so a wait change is changed.
    "S61": ["database", "feature"],
    # S62: one row per database (AUTO_UPDATE_STATISTICS_ASYNC ON); value and note are details,
    # so ON -> ON (no effect) is changed, not fixed plus new.
    "S62": ["database"],
    # S63: one row per database and setting (auto create statistics OFF, recursive triggers ON);
    # value, concern and note are details.
    "S63": ["database", "setting"],
    # S64: one row per listed option, keyed on the option name; values, pending and note are
    # details, so a pending change to an option is changed, not fixed plus new.
    "S64": ["option"],
    # S65: one row at most (the blocked process threshold option), so no key: a pending change is
    # changed, not fixed plus new.
    "S65": [],
    # S66: one row per listed option, keyed on the option name; values, max server memory, pending
    # and note are details, so a pending change to an option is changed, not fixed plus new.
    "S66": ["option"],
    # S67: one row per listed option (user options, remote query timeout), keyed on the option name;
    # values, decoded options, pending and note are details, so a change is changed, not fixed plus new.
    "S67": ["option"],
    # S68: one row per listed option, keyed on the option name; values, languages, pending and note
    # are details, so a pending change to an option is changed, not fixed plus new.
    "S68": ["option"],
    # S69: one row per listed option (remote login timeout, access check cache bucket count and quota),
    # keyed on the option name; values, pending and note are details, so a change is changed.
    "S69": ["option"],
    # S70: one row per listed option (max text repl size, media retention), keyed on the option name;
    # values, pending and note are details, so a change is changed, not fixed plus new.
    "S70": ["option"],
    # S71: one row per listed option (automatic soft-NUMA disabled, PH timeout), keyed on the option
    # name; values, pending and note are details, so a change is changed, not fixed plus new.
    "S71": ["option"],
    # S72: one row per listed option (ADR Cleaner Thread Count, ADR Preallocation Factor), keyed on the
    # option name; values, pending, adr_databases and note are details, so a change is changed, not
    # fixed plus new.
    "S72": ["option"],
    # S73: one row per listed option (allow polybase export, hadoop connectivity), keyed on the option
    # name; values, concern, pending and note are details, so a change is changed, not fixed plus new.
    "S73": ["option"],
    # Values, decoded details and pending state are details, not identity.
    "S74": ["option"],
    # S75: one row per listed option (column encryption enclave type, openrowset auto_create_statistics),
    # keyed on the option name; values, details, pending and note are details.
    "S75": ["option"],
    # S76: exact option name is identity; values, concern, pending and note are details.
    "S76": ["option"],
}
# Checks that return only the top N rows. An item missing from a full top-N list may
# just have been ranked out, so it is unknown, not fixed.
CAPPED = {"S13": 10, "S21": 15, "S22": 20, "S24": 20, "S25": 50, "S31": 20, "D07": 50, "D12": 50}
# Checks whose run can see only part of the items: when that run holds the marker row,
# an item it does not list may only have been unreadable, so it is unknown, never fixed
# or new. D12: dm_db_stats_properties returns no row for statistics the login may not view.
# The database-level AUTO_UPDATE_STATISTICS OFF row is read from sys.databases and stays exact.
PARTIAL_READ = {"D12": {"marker": "statistics not readable by this login",
                        "items": {"stale", "stale (NORECOMPUTE)"},
                        "why": "some statistics could not be read by this login; the item may only be hidden"}}
# System databases are not in the 'dbs' list (database_id <= 4), so a run holds no
# record of their state. master and tempdb cannot be set OFFLINE and the instance does
# not run without them, so they are always covered. model and msdb have no state
# evidence in a run: a vanished row for them is unknown, except in checks that list
# files whatever the database state (S06 and S48 read sys.master_files).
SYSTEM_DBS = {"master", "model", "msdb", "tempdb"}
ALWAYS_ONLINE = {"master", "tempdb"}
STATE_FREE_CHECKS = {"S06", "S48"}
# Checks over a time window of history that can also be purged (S24: SQL Agent keeps
# 1,000 rows / 100 per job by default). A row that drops out may only have aged out of
# the window or been deleted, so it is unknown, never fixed.
WINDOWED = {"S24": "after: failure may only have left the 7-day window or been purged from Agent history"}
# S26/S27 judge the latest full in msdb history. A row that drops out may mean a better
# full was taken, or only that history was purged or the database was restored (new
# database_guid). The run cannot tell these apart, so the row is unknown, never fixed.
_BACKUP_HISTORY = "after: backup history may have been purged or the database restored; confirm a new full backup"
WINDOWED.update({"S26": _BACKUP_HISTORY, "S27": _BACKUP_HISTORY})
# S29 also reads msdb history (which certificate encrypted a backup, and when), and its
# expiry issue only counts backups from the last 30 days, so a row can drop out by ageing or
# purging rather than a key export or a new certificate.
WINDOWED["S29"] = ("after: backup history may have been purged or the last encrypted backup left the "
                   "30-day window; confirm the private key export or new certificate")
# S31 is one free-space reading: space comes back when backup files are moved off or a
# log is backed up, and can drop again before the next run, so a vanished row is unknown.
WINDOWED["S31"] = ("after: free space is one reading and can drop again; confirm the cause was "
                   "fixed or capacity was added")
# S22 lists rows of msdb.dbo.suspect_pages. A row leaves the list when the page was restored or
# repaired, but also when somebody deleted old rows, and the run cannot tell these apart.
WINDOWED["S22"] = ("after: no longer listed; the page may have been restored or repaired, but the row may also "
                   "only have been deleted from msdb or fallen out of the top 20. Confirm with a clean "
                   "DBCC CHECKDB")
# Checks that read counters or caches which a server restart empties. After a restart a
# vanished row is no proof of a fix. D05 can also appear only because of the restart: it lists
# indexes with 0 reads, and the restart set that counter back to 0.
RESTART_CHECKS = {"S13", "S21", "S54", "D05"}
RESTART_NEW = {"D05"}
# uptime_h counts hour boundaries in the server's local time. That is up to 1 h off, and it moves
# with the server's UTC offset: 1 h for daylight saving, more when the zone itself changes. No
# change can be larger than 26 h (UTC-12 to UTC+14). One more hour is room for small clock errors.
RESTART_MARGIN_H = 28
# Older files hold only the local time of the machine that ran the kit. Two machines can be
# 26 h apart too, and a daylight-saving change stays inside that range.
ZONE_MARGIN_H = 26
RESTART_NOTE = "the server restarted between the runs: the after values count from the last restart"
NOT_KNOWN = "Check not known to this compare tool"
STATUSES = ("new", "fixed", "changed", "unchanged", "unknown")
# Checks whose row names an unordered pair: (IX_A, IX_B) and (IX_B, IX_A) are the
# same finding. D02 orders the pair by index_id, which a drop/recreate can flip.
UNORDERED_PAIRS = {"D02": ("index_a", "index_b")}


class CompareError(Exception):
    pass


def _checks():
    return [(c, True) for c in SERVER_CHECKS] + [(c, False) for c in DB_CHECKS]


def _validate(data, label):
    if not isinstance(data, dict):
        raise CompareError(f"{label}: not a sqlhc results object")
    res = data.get("results")
    if not isinstance(res, dict) or not isinstance(res.get("server"), dict) or not isinstance(res.get("db"), dict):
        raise CompareError(f"{label}: missing results.server / results.db")
    dblist = res["server"].get("DBLIST")
    if "DBLIST" in res["server"] and not (isinstance(dblist, dict) and isinstance(dblist.get("error"), str)):
        raise CompareError(f"{label}: malformed DBLIST entry")
    if not isinstance(data.get("dbs"), list):
        raise CompareError(f"{label}: missing dbs list")
    skipped = data.get("skipped_dbs", [])
    if not isinstance(skipped, list) or not all(isinstance(d, str) for d in skipped):
        raise CompareError(f"{label}: malformed skipped_dbs list")
    if "kit" in data:  # absent in files made before the kit recorded it
        kit = data["kit"]
        if not (isinstance(kit, dict) and isinstance(kit.get("version"), str)
                and re.fullmatch(r"[0-9A-Za-z.+-]{1,40}", kit["version"])
                and isinstance(kit.get("checks_sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", kit["checks_sha256"])):
            raise CompareError(f"{label}: malformed kit entry")
    for db in data["dbs"]:
        if not isinstance(db, str) or not isinstance(res["db"].get(db), dict):
            raise CompareError(f"{label}: database entry missing or malformed")


def read_json(path, label):
    """Strict JSON: UTF-8, no name twice in one object, no NaN or Infinity, not too large."""
    with open(path, "rb") as f:
        raw = f.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise CompareError(f"{label}: file too large")

    def no_dupes(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise CompareError(f"{label}: duplicate JSON key")
        return dict(pairs)
    def no_constants(name):
        raise CompareError(f"{label}: non-finite number {name}")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_dupes, parse_constant=no_constants)
    except (ValueError, RecursionError):  # ValueError: bad UTF-8, bad JSON, or a number with too many digits
        raise CompareError(f"{label}: not valid UTF-8 JSON") from None


def load(path, label):
    data = read_json(path, label)
    _validate(data, label)
    return data


def _result(data, chk, is_server, scope):
    """Return (rows, status) where status is 'ok' or 'unknown' with a reason."""
    res = data["results"]
    if is_server:
        r = res["server"].get(chk["id"])
    else:
        if scope not in data["dbs"]:
            return None, "database not checked in this run"
        r = res["db"][scope].get(chk["id"])
    if r is None:
        return None, NOT_IN_RUN
    if not isinstance(r, dict):
        return None, "result malformed"
    if "error" in r:
        # Partial rows next to an error are not a complete picture: never a basis for 'fixed'.
        return None, "check error: " + str(r["error"])[:200]
    rows = r.get("rows")
    n = len(chk["cols"])
    # Every row must have exactly the check's columns, all strings (as runner writes them).
    # One bad row makes the whole check unknown: partial rows are not complete evidence.
    if not isinstance(rows, list) or not all(
            isinstance(x, list) and len(x) == n and all(isinstance(v, str) for v in x) for x in rows):
        return None, "rows malformed"
    unj = chk.get("unjudged")
    if unj is not None:
        # A run file holding a 'not judged' row (the collector normally stores it as an
        # error) could not assess the item: the whole check is unknown in that run.
        i = chk["cols"].index(unj["col"])
        if any(x[i] == unj["value"] for x in rows):
            return None, "check error: " + unj["error"][:200]
    return [_canon(chk, list(x)) for x in rows], None


def _canon(chk, row):
    """Put an unordered pair in one fixed order, so orientation is not identity."""
    pair = UNORDERED_PAIRS.get(chk["id"])
    if pair:
        i, j = (chk["cols"].index(n) for n in pair)
        if row[j] < row[i]:
            row[i], row[j] = row[j], row[i]
    return row


def _key(chk, row):
    names = KEY_COLS.get(chk["id"])
    if names is None:
        return tuple(row)
    return tuple(row[chk["cols"].index(n)] for n in names)


def _index(chk, rows):
    out = {}
    for row in rows:
        out.setdefault(_key(chk, row), []).append(row)
    return out


def _pair(bl, al):
    """Pair rows that share one key. Identical rows pair first (order does not
    matter), then the rest pair in sorted order. Returns [(before, after)]."""
    bl, al, pairs = sorted(bl), sorted(al), []
    rest_a = list(al)
    rest_b = []
    for b in bl:
        if b in rest_a:
            rest_a.remove(b)
            pairs.append((b, b))
        else:
            rest_b.append(b)
    for i in range(max(len(rest_b), len(rest_a))):
        pairs.append((rest_b[i] if i < len(rest_b) else None, rest_a[i] if i < len(rest_a) else None))
    return pairs


def _db_of(chk, row):
    if "database" in chk["cols"]:
        return row[chk["cols"].index("database")]
    # S50 and S52 call it "name"; their rows for the server option and for hidden databases are not databases.
    kind = {"S50": "containment", "S52": "scope"}.get(chk["id"])
    if kind and row[chk["cols"].index(kind)] not in ("(instance)", "unknown"):
        return row[chk["cols"].index("name")]
    return None


def _uptime_h(data):
    """Hours since startup from S01, or None when the run does not hold a usable value."""
    chk = next(c for c in SERVER_CHECKS if c["id"] == "S01")
    rows, _ = _result(data, chk, True, INSTANCE)
    up = rows[0][chk["cols"].index("uptime_h")] if rows else ""
    return int(up) if re.fullmatch(r"[0-9]{1,9}", up) else None


def _hours_between(before, after):
    """(hours between the two starts, how far off that can be), or None when it cannot be read."""
    for key, utc, margin in (("started_utc", True, 0), ("started", False, ZONE_MARGIN_H)):
        if utc and not (key in before and key in after):
            continue  # an older kit made one of the files: use the local times of both
        try:
            times = [datetime.datetime.fromisoformat(d.get(key)) for d in (before, after)]
        except (TypeError, ValueError):
            return None
        if any(t.utcoffset() != (datetime.timedelta(0) if utc else None) for t in times):
            return None
        return (times[1] - times[0]).total_seconds() / 3600, margin
    return None


def _restarted(before, after):
    """True: the server restarted between the runs. False: it did not. None: cannot say.

    True: the after run saw a shorter uptime than the time since the before run, or than the
    before run saw. False: the server was up longer than the time between the runs, and both
    uptimes point to the same startup time. All of it needs the clocks to be right, so every
    case inside the margins is None.
    """
    span = _hours_between(before, after)
    b_up, a_up = _uptime_h(before), _uptime_h(after)
    if span is None or a_up is None:
        return None
    hours, zone = span
    if hours < zone:  # the files may be in the wrong order
        return None
    margin = zone + RESTART_MARGIN_H
    if a_up < hours - margin or (b_up is not None and a_up < b_up - RESTART_MARGIN_H):
        return True
    if b_up is not None and a_up > hours + margin and abs(a_up - b_up - hours) <= margin:
        return False
    return None


def _restart_why(chk, status, restarted):
    """Reason a counter-based row cannot count as 'fixed' or 'new', or None."""
    if restarted is False or chk["id"] not in (RESTART_CHECKS if status == "fixed" else RESTART_NEW):
        return None
    said = ("the server restarted between the runs" if restarted
            else "a restart between the runs cannot be ruled out")
    if status == "fixed":
        return (f"after: not seen since startup, but {said}; a restart empties these counters, "
                "so this is no proof of a fix")
    return (f"after: no reads since startup, but {said}; a restart sets the read counter to 0, "
            "so this is no proof of a new item")


def _dblist_error(data):
    """The run's database-list error text, or None when the list was read."""
    r = data["results"]["server"].get("DBLIST")
    return r["error"] if r else None


def _kit_warnings(before, after):
    """Say so when the files do not show that one kit made both."""
    b, a = before.get("kit"), after.get("kit")
    risk = "A check that differs between kits can add or drop rows although nobody changed the server."
    if b is None or a is None:
        who = ("before file and the after file do" if b is a else
               "before file does" if b is None else "after file does")
        return [f"the {who} not say which kit version made it (older kit). {risk}"]
    if (b["version"], b["checks_sha256"]) != (a["version"], a["checks_sha256"]):
        said = ["version {}, checks {}".format(k["version"], k["checks_sha256"][:12]) for k in (b, a)]
        return [f"the two files come from different kits (before: {said[0]}; after: {said[1]}). {risk}"]
    return []


def _unknown_checks(before, after):
    """Items for results in a file that this tool does not compare: never leave them out silently.

    That is a check this tool does not know, or a database that the file's own list does not name.
    """
    known = {True: {c["id"] for c in SERVER_CHECKS} | {"DBLIST"}, False: {c["id"] for c in DB_CHECKS}}
    found = {}
    for side, data in (("before", before), ("after", after)):
        res = data["results"]
        for is_server, scope, checks in ([(True, INSTANCE, res["server"])]
                                         + [(False, d, checks) for d, checks in res["db"].items()]):
            for cid, r in checks.items() if isinstance(checks, dict) else ():
                if cid in known[is_server]:
                    continue
                if isinstance(r, dict) and "error" in r:
                    what = "check error: " + str(r["error"])[:200]
                elif isinstance(r, dict) and isinstance(r.get("rows"), list):
                    what = f"{len(r['rows'])} row(s)"
                else:
                    what = "result malformed"
                found.setdefault((cid, scope), []).append(f"{side}: {what}")
    items = [(cid[:100], NOT_KNOWN, scope, "; ".join(sides) + "; not compared: use the compare tool of the kit "
              "that made the file") for (cid, scope), sides in found.items()]
    for side, data in (("before", before), ("after", after)):
        items += [("DBLIST", "Database result that is not in the file's database list", d,
                   f"{side}: the file holds results for this database but does not list it; they are not compared")
                  for d in data["results"]["db"] if d not in data["dbs"]]
    return [{"check": cid, "title": title, "severity": "high", "area": "Coverage", "scope": scope, "cols": [],
             "status": "unknown", "before": None, "after": None, "reason": reason}
            for cid, title, scope, reason in items]


def _why_not_fixed(chk, row, before, after, a_rows):
    """Reason a vanished instance-level row cannot count as fixed, or None."""
    db = _db_of(chk, row)
    if db is not None and db in SYSTEM_DBS:
        if db not in ALWAYS_ONLINE and chk["id"] not in STATE_FREE_CHECKS:
            return f"after: no evidence that system database {db} was online"
    elif db is not None:
        if _dblist_error(after) is not None:
            return "after: database list could not be read"
        if db not in after["dbs"]:
            # Offline, no access or skipped name: the after run never looked at it.
            return f"after: database {db} not checked in this run"
    if chk["id"] in WINDOWED:
        return WINDOWED[chk["id"]]
    cap = CAPPED.get(chk["id"])
    if cap is not None and len(a_rows) >= cap:
        return f"after: list is a full top {cap}; the item may only have been ranked out"
    return None


def _capped_why(chk, rows, side, row=None):
    """Per-database checks (scope = the database): the top-N cap, or a partial read, can hide a row."""
    cap = CAPPED.get(chk["id"])
    if cap is not None and len(rows) >= cap:
        return f"{side}: list is a full top {cap}; the item may only have been ranked out"
    part = PARTIAL_READ.get(chk["id"])
    if part is not None and row is not None and row[0] in part["items"] \
            and any(r[0] == part["marker"] for r in rows):
        return f"{side}: {part['why']}"
    return None


def _why_not_new(chk, row, before, after, b_rows):
    """Reason an instance-level row absent before cannot count as new, or None."""
    db = _db_of(chk, row)
    if db is not None and db in SYSTEM_DBS:
        # Same rule as for 'fixed': model/msdb may have been OFFLINE in the first run.
        if db not in ALWAYS_ONLINE and chk["id"] not in STATE_FREE_CHECKS:
            return f"before: no evidence that system database {db} was online"
    elif db is not None:
        if _dblist_error(before) is not None:
            return "before: database list could not be read"
        if db not in before["dbs"]:
            # Offline, no access or skipped name in the first run: it may have had
            # this finding already. Absence from the list is not proof of creation.
            return f"before: database {db} not checked in this run"
    cap = CAPPED.get(chk["id"])
    if cap is not None and len(b_rows) >= cap:
        return f"before: list is a full top {cap}; the item may only have been ranked out"
    return None


def open_after(after):
    """Finding rows per severity in the readable checks of the AFTER run alone.

    This does not depend on the before run or on any comparison status: a finding
    the after run shows is open, even when the before side was unreadable (its item
    is 'unknown'). Checks that errored or were not run in AFTER count nothing.
    """
    out = {"high": 0, "medium": 0, "low": 0}
    for chk, is_server in _checks():
        sev = chk.get("severity", "info")
        if sev not in out:
            continue
        for scope in [INSTANCE] if is_server else list(dict.fromkeys(after["dbs"])):
            rows, why = _result(after, chk, is_server, scope)
            if why is None and rows is not None:
                for row in rows:
                    out[row_severity(chk, row)] += 1
    return out


def compare(before, after):
    items = _unknown_checks(before, after)
    restarted = _restarted(before, after)
    b_dberr, a_dberr = _dblist_error(before), _dblist_error(after)
    if b_dberr is not None or a_dberr is not None:
        # The database inventory itself is a gap: show it, so that the per-database
        # items below are never read as a complete picture.
        reason = "; ".join(x for x in (b_dberr is not None and "before: database list could not be read: "
                                       + str(b_dberr)[:200],
                                       a_dberr is not None and "after: database list could not be read: "
                                       + str(a_dberr)[:200]) if x)
        items.append({"check": "DBLIST", "title": "User database list", "severity": "high",
                      "area": "Coverage", "scope": INSTANCE, "cols": [], "status": "unknown",
                      "before": None, "after": None, "reason": reason})
    for side, data in (("before", before), ("after", after)):
        # The collector skips databases with unusual or unparsable names: none of
        # their checks ran. Show each one, so the gap is never read as '0 unknown'.
        for name in data.get("skipped_dbs", []):
            items.append({"check": "SKIPPED", "title": "Database skipped by the collector", "severity": "high",
                          "area": "Coverage", "scope": name, "cols": [], "status": "unknown",
                          "before": None, "after": None,
                          "reason": f"{side}: database skipped by the collector (unusual or unparsable "
                                    "name); its checks did not run"})
    for chk, is_server in _checks():
        if chk.get("severity", "info") == "info":
            continue
        scopes = [INSTANCE] if is_server else list(dict.fromkeys(before["dbs"] + after["dbs"]))
        for scope in scopes:
            b_rows, b_why = _result(before, chk, is_server, scope)
            a_rows, a_why = _result(after, chk, is_server, scope)
            if b_why == a_why == NOT_IN_RUN:
                continue  # both runs came from a kit version without this check
            # A database missing from one run's list is unknown on that side (set by
            # _result). The list only holds ONLINE databases the login can open, so
            # absence before does not prove the database was created since: its
            # findings are never 'new'; absence after never makes them 'fixed'.
            if not is_server and scope not in before["dbs"] and b_dberr is not None:
                b_why = "database list could not be read"
            elif not is_server and scope not in after["dbs"] and a_dberr is not None:
                a_why = "database list could not be read"
            base = {"check": chk["id"], "title": chk["title"], "severity": chk["severity"],
                    "area": chk["area"], "scope": scope, "cols": chk["cols"]}
            if b_why or a_why:
                # Still list what the readable side saw, so nothing silently vanishes.
                # A check-level item is always emitted, so the gap shows in the report.
                reason = "; ".join(x for x in (b_why and "before: " + b_why, a_why and "after: " + a_why) if x)
                seen_before = b_rows is not None
                rows = (b_rows if seen_before else a_rows) or [None]
                for row in rows:
                    items.append(dict(base, severity=row_severity(chk, row),
                                      status="unknown", before=row if seen_before else None,
                                      after=None if seen_before else row, reason=reason))
                continue
            bi, ai = _index(chk, b_rows), _index(chk, a_rows)
            for key in list(dict.fromkeys(list(bi) + list(ai))):
                for b, a in _pair(bi.get(key, []), ai.get(key, [])):
                    extra = {}
                    if b is None:
                        why = (_why_not_new(chk, a, before, after, b_rows) if is_server
                               else _capped_why(chk, b_rows, "before", a)) or _restart_why(chk, "new", restarted)
                        if why:
                            st, extra = "unknown", {"reason": why}
                        else:
                            st = "new"
                    elif a is None:
                        why = (_why_not_fixed(chk, b, before, after, a_rows) if is_server
                               else _capped_why(chk, a_rows, "after", b)) or _restart_why(chk, "fixed", restarted)
                        if why:
                            st, extra = "unknown", {"reason": why}
                        else:
                            st = "fixed"
                    elif a == b:
                        st = "unchanged"
                    else:
                        st = "changed"
                    if restarted and st != "unknown" and chk["id"] in RESTART_CHECKS:
                        extra = {"note": RESTART_NOTE}
                    items.append(dict(base, severity=row_severity(chk, a if a is not None else b),
                                      status=st, before=b, after=a, **extra))
    items.sort(key=lambda x: (STATUSES.index(x["status"]), SEV_ORDER[x["severity"]], x["check"], x["scope"]))
    counts = {s: sum(1 for x in items if x["status"] == s) for s in STATUSES}
    open_by_sev = open_after(after)
    return {"before": {"started": before.get("started"), "dbs": before["dbs"], "kit": before.get("kit")},
            "after": {"started": after.get("started"), "dbs": after["dbs"], "kit": after.get("kit")},
            "warnings": _kit_warnings(before, after),
            "restart": {True: "yes", False: "no", None: "unknown"}[restarted],
            "uptime_after_h": _uptime_h(after),
            "counts": counts, "open_by_severity": open_by_sev, "items": items}


def _row_text(chk_cols, row):
    if row is None:
        return "-"
    if len(row) != len(chk_cols):
        return esc(", ".join(row))
    return esc(", ".join(f"{c}={v}" for c, v in zip(chk_cols, row)))


def render_markdown(diff, title="SQL Server Health Check - Re-check comparison"):
    c, o = diff["counts"], diff["open_by_severity"]
    L = [f"# {title}", ""]
    L.append(f"- Before run: {esc(diff['before']['started'])}, {len(diff['before']['dbs'])} user database(s).")
    L.append(f"- After run: {esc(diff['after']['started'])}, {len(diff['after']['dbs'])} user database(s).")
    L += [f"- WARNING: {esc(w)}" for w in diff["warnings"]]
    if diff["restart"] == "yes":
        L.append(f"- Restart: the server restarted between the runs (up {diff['uptime_after_h']} h at the after run). "
                 "That empties the counters of S13, S21, S54 and D05.")
    elif diff["restart"] == "unknown":
        L.append("- Restart: the uptimes in the files do not settle it, so a restart between the runs cannot be "
                 "ruled out. It would empty the counters of S13, S21, S54 and D05.")
    gone = [d for d in diff["before"]["dbs"] if d not in diff["after"]["dbs"]]
    added = [d for d in diff["after"]["dbs"] if d not in diff["before"]["dbs"]]
    if gone:
        L.append("- Not checked in the after run: " + ", ".join(esc(d) for d in gone) + " (their items are unknown, not fixed).")
    if added:
        L.append("- Not checked in the before run: " + ", ".join(esc(d) for d in added)
                 + " (offline, no access or created since; their items are unknown, not new).")
    L.append("- Matching: by check, scope and the check's key columns. Each finding row is one item.")
    L += ["", "## Summary", "",
          f"**{c['fixed']} fixed, {c['new']} new, {c['changed']} changed, {c['unchanged']} unchanged, "
          f"{c['unknown']} unknown.**", "",
          f"Still open after (finding rows seen in the after run): {o['high']} high, {o['medium']} medium, "
          f"{o['low']} low.", ""]
    if any(x["title"] == NOT_KNOWN for x in diff["items"]):
        L += ["Checks that this tool does not know are listed as unknown and are not in these open counts.", ""]
    heads = {"fixed": "Fixed", "new": "New since the first run", "changed": "Still open, details changed",
             "unchanged": "Still open, unchanged", "unknown": "Could not compare (each line says why)"}
    for st in STATUSES:
        group = [x for x in diff["items"] if x["status"] == st]
        if not group:
            continue
        L += ["", f"## {heads[st]} ({len(group)})", ""]
        for x in group:
            where = esc(x["scope"])
            line = f"- **{x['severity'].upper()}** {esc(x['check'])} {x['title']} - {where}"
            if st == "changed":
                line += f": before {_row_text(x['cols'], x['before'])}; after {_row_text(x['cols'], x['after'])}"
            else:
                row = x["after"] if x["after"] is not None else x["before"]
                line += f": {_row_text(x['cols'], row)}"
            if st == "unknown":
                line += f" ({esc(x['reason'])})"
            elif x.get("note"):
                line += f" ({esc(x['note'])})"
            L.append(line)
    L += ["", "---", "Generated by sql-healthcheck-kit compare. S13, S21, S54 and D05 read counters or "
          "caches that a restart empties; they can also be cleared without one (for example when a database "
          "goes offline or the plan cache is cleared), which this report cannot see. S22 (suspect pages) never "
          "shows 'fixed': the msdb list can be cleaned by hand. S24 (failed Agent jobs) "
          "never shows 'fixed': a failure that drops out may only have aged out of the 7-day window."]
    return "\n".join(L) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(prog="sqlhc.compare", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("before", help="results.json from the first run")
    p.add_argument("after", help="results.json from the re-check run")
    p.add_argument("--out", "-o", default="sqlhc-compare", help="output folder (default sqlhc-compare)")
    a = p.parse_args(argv)
    try:
        diff = compare(load(a.before, "before"), load(a.after, "after"))
    except (CompareError, OSError) as e:
        print(f"compare failed: {e}", file=sys.stderr)
        return 2
    for w in diff["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    os.makedirs(a.out, exist_ok=True)
    rp, jp = os.path.join(a.out, "compare.md"), os.path.join(a.out, "compare.json")
    for path in (rp, jp):
        # Check both first, so a refusal never leaves a new report next to an old one.
        if os.path.lexists(path):
            print(f"refusing to overwrite {path}", file=sys.stderr)
            return 2
    made = []
    try:
        # UTF-8 always: server text (login, database names) may be any Unicode,
        # whatever the locale of the machine that runs the compare.
        with open(rp, "x", encoding="utf-8") as f:
            made.append(rp)
            f.write(render_markdown(diff))
        with open(jp, "x", encoding="utf-8") as f:
            made.append(jp)
            json.dump(diff, f, indent=1)
    except Exception as e:
        # Created between the check and here, or a write failed (disk full...):
        # remove only what this run made, so no half pair is left behind.
        for path in made:
            try:
                os.remove(path)
            except OSError:
                pass
        if isinstance(e, FileExistsError):
            print(f"refusing to overwrite {e.filename}", file=sys.stderr)
        else:
            print(f"compare failed writing report: {getattr(e, 'strerror', None) or e}", file=sys.stderr)
        return 2
    print(json.dumps({"report": rp, "json": jp, "counts": diff["counts"],
                      "open_by_severity": diff["open_by_severity"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
