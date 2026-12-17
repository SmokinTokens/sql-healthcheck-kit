"""LAB ONLY: join collector calls, Extended Events rows and tempdb deltas.

Inputs: calls-N.json (measure_collector.py), xe-raw.txt (xe-export.sql output) and
optionally tempdb.json (a list of {"check", "db", "tempdb_kb"} readings). Outputs:
per-call CSV and a one-page Markdown summary. Join rule: each XE row matches the next
unused call with the same text hash, exact database name (case kept) and run token
(host_token: the sqlcmd -H value of that run, read back per event as client_hostname),
in time order, and only if the event time falls inside that call's client window
[start_epoch, start_epoch + client wall] +/- --window-tolerance-s. Unmatched rows on
either side are counted and printed in the summary, never dropped silently. A line
that starts with the XE tag but cannot be parsed is counted as malformed; with
--strict any malformed line, incomplete calls file, NULL metric, XE result other than
OK, invalid call start_epoch, XE row outside its call window, missing/shared run token,
XE row whose token is not one of these runs', or an export trailer
(XEF) that is missing, reports more than one .xel file or a different event count
makes the result incomplete (exit 4). Without --strict, a run where no call matched an
XE row (or no calls were recorded) still exits 4: no server data is never a pass. A
partial match, unmatched XE rows or malformed lines then only warn (stderr, summary
banner and the JSON "warnings" list), with counts.

The run token is client-supplied correlation (the sqlcmd workstation name), not
provenance or authentication. It separates runs only when every client on the lab
server is isolated and trusted; it does not defend against a client that copies a token.

  python3 lab/load/aggregate.py --calls calls-1.json calls-2.json calls-3.json \
      --xe xe-raw.txt --tempdb tempdb.json --csv per-check.csv --summary SUMMARY.md --meta meta.txt
"""
import argparse
import calendar
import csv
import datetime
import fractions
import json
import math
import re
import statistics
import sys
from collections import defaultdict, deque

SEP = "\x1f"
XE_COLS = ("tag", "ts", "session_id", "database", "duration_us", "cpu_us", "logical_reads",
           "physical_reads", "writes", "row_count", "result", "text_sha256_utf16", "host_token")
# Per-run token measure_collector.py sends as the sqlcmd workstation name (-H) and records
# on every call; the capture reads it back with the sqlserver.client_hostname action.
TOKEN_RE = re.compile(r"^hcload-[0-9a-f]{16}$")
CSV_COLS = ("run", "seq", "check", "db", "client_wall_ms", "server_ms", "cpu_ms", "logical_reads",
            "physical_reads", "writes", "row_count", "result", "tempdb_kb", "matched")


METRICS = ("duration_us", "cpu_us", "logical_reads", "physical_reads", "writes", "row_count")
HEX = set("0123456789ABCDEF")


def _metric(v):
    """'' / NULL -> None; 1-18 ASCII digits -> int; anything else raises ValueError."""
    if v in ("", "NULL"):
        return None
    if not (1 <= len(v) <= 18) or any(ch not in "0123456789" for ch in v):
        raise ValueError("bad metric")
    return int(v)


def decode_host(field):
    """xe-export.sql prints client_hostname as hex of its UTF-16LE bytes, so spaces, line
    breaks or the column separator inside a hostname cannot be trimmed away or split into
    a fake row. Returns the exact hostname, or None for NULL / empty (no token: never matches,
    --strict counts it). Raises ValueError for anything that is not whole UTF-16LE hex.
    The value is not trimmed: ' hcload-...' stays a foreign hostname, never this run's token."""
    if field in ("", "NULL"):
        return None
    if len(field) % 4 or not set(field) <= HEX:
        raise ValueError("host hex")
    try:
        return bytes.fromhex(field).decode("utf-16-le")
    except UnicodeDecodeError:
        raise ValueError("host utf-16") from None


def parse_xe(text, malformed=None, trailer=None):
    """Parse xe-export.sql lines. Lines whose first field is the XE tag but which have
    the wrong column count, a non-numeric metric or a bad hash are appended (as line
    numbers) to `malformed` instead of being dropped silently. Other lines (sqlcmd
    noise) are ignored. The XEF trailer line (file count, event count) is appended to
    `trailer` as a (files, events) tuple; a bad trailer counts as malformed."""
    rows = []
    for n, ln in enumerate(text.splitlines(), 1):
        p = [x.strip() for x in ln.split(SEP)]
        if p[0] == "XEF":
            try:
                if len(p) != 3:
                    raise ValueError("columns")
                files, events = _metric(p[1]), _metric(p[2])
                if files is None or events is None:
                    raise ValueError("null")
            except ValueError:
                if malformed is not None:
                    malformed.append(n)
                continue
            if trailer is not None:
                trailer.append((files, events))
            continue
        if p[0] != "XE":
            continue
        try:
            if len(p) != len(XE_COLS):
                raise ValueError("columns")
            r = dict(zip(XE_COLS, p))
            # Database names are compared exactly, so never strip them: a name with leading or
            # trailing spaces cannot be told apart from the trimmed name (and sqlcmd -W already
            # cuts trailing spaces), so such a row is malformed, not silently renamed.
            raw_db = ln.split(SEP)[XE_COLS.index("database")]
            if raw_db != raw_db.strip():
                raise ValueError("database name with edge spaces")
            for k in METRICS:
                r[k] = _metric(r[k])
            r["text_sha256_utf16"] = r["text_sha256_utf16"].upper()
            if len(r["text_sha256_utf16"]) != 64 or not set(r["text_sha256_utf16"]) <= HEX:
                raise ValueError("hash")
            r["t"] = parse_ts(r["ts"])
            r["host_token"] = decode_host(r["host_token"])
        except ValueError:
            if malformed is not None:
                malformed.append(n)
            continue
        rows.append(r)
    rows.sort(key=lambda r: r["t"])
    return rows


TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,7}))?Z?$")


def parse_ts(ts):
    """XE event timestamp (ISO 8601, UTC, e.g. 2026-11-23T15:06:26.008Z) -> sortable key.
    Anything else raises ValueError, so a corrupted timestamp cannot reorder the join."""
    m = TS_RE.match(ts)
    if not m:
        raise ValueError("timestamp")
    # (whole second, fraction in 100 ns ticks): keeps all 7 accepted fraction digits for ordering.
    return (datetime.datetime.fromisoformat(m.group(1)), int((m.group(2) or "").ljust(7, "0")))


def ts_epoch(t):
    """parse_ts key (UTC) -> exact POSIX seconds as a Fraction (no float rounding at 100 ns)."""
    dt, ticks = t
    return fractions.Fraction(calendar.timegm(dt.timetuple())) + fractions.Fraction(ticks, 10 ** 7)


# Default slack (seconds) around a call's window [start_epoch, start_epoch + client wall].
# Live run 4: every matched event fell inside its window with 0 s slack (same host clock).
DEFAULT_WINDOW_TOL_S = 1.0


def in_window(x, c, tol_s):
    """True if XE row x completed inside call c's client window +/- tol_s seconds.
    A call without a valid start_epoch or wall time has no window and never matches."""
    s, w = c.get("start_epoch"), c.get("client_wall_ms")
    if not (_reading(s) and _reading(w)):
        return False
    # Exact arithmetic: an event 100 ns past the edge is outside, even with tolerance 0.
    F = fractions.Fraction
    s, w, tol = F(s), F(w), F(tol_s)
    e = ts_epoch(x["t"])
    return s - tol <= e <= s + w / 1000 + tol


def _ms(us):
    return "" if us is None else round(us / 1000.0, 3)


def _v(x):
    return "" if x is None else x


def _start_key(c):
    """Sort key for a call's start time. A start_epoch that is not a finite number >= 0
    sorts after all valid ones (it cannot reorder the join) and --strict reports it."""
    v = c.get("start_epoch")
    return (0, v) if _reading(v) else (1, 0)


def _id_key(v):
    """Tie-break on run/seq: ints in numeric order; anything else after them, never a TypeError."""
    return (0, v, "") if isinstance(v, int) and not isinstance(v, bool) else (1, 0, str(v))


def join(call_docs, xe_rows, tempdb=None, tol_s=DEFAULT_WINDOW_TOL_S, out_of_window=None):
    """Database names are compared exactly (no case folding): on a case-sensitive server
    Sales and sales are two databases. An XE row only matches the next pending call with
    its hash and database if it completed inside that call's window (in_window); a row
    outside it (stale file, wrong clock, other capture) stays unmatched and is also
    appended to `out_of_window`."""
    calls = [c for d in call_docs for c in d["calls"]]
    calls.sort(key=lambda c: (_start_key(c), _id_key(c.get("run")), _id_key(c.get("seq"))))
    pending = defaultdict(deque)
    for c in calls:
        tok = c.get("host_token")
        if not _token(tok):
            continue  # no valid run token: the call cannot be tied to any event (--strict reports it)
        pending[(c["text_sha256_utf16"], c["db"], tok)].append(c)
    unmatched_xe = []
    matched = {}
    for x in xe_rows:
        # The run token must match too: an event inside the window but from another run or
        # capture (different -H token) never stands in for this call.
        q = pending.get((x["text_sha256_utf16"], x["database"] or "", x.get("host_token")))
        if q and in_window(x, q[0], tol_s):
            matched[id(q.popleft())] = x
        else:
            if q and out_of_window is not None:
                out_of_window.append(x)
            unmatched_xe.append(x)
    # Only valid readings are shown; invalid or missing ones stay blank and --strict reports them.
    tdb = {(t.get("check"), str(t.get("db", ""))): t["tempdb_kb"] for t in (tempdb or [])
           if _reading(t.get("tempdb_kb"))}
    out = []
    for c in calls:
        x = matched.get(id(c))
        row = {"run": c["run"], "seq": c["seq"], "check": c["check"], "db": c["db"],
               "client_wall_ms": c["client_wall_ms"] if _reading(c.get("client_wall_ms")) else "",
               "tempdb_kb": tdb.get((c["check"], c["db"]), ""),
               "matched": "yes" if x else "no"}
        if x:
            row.update(server_ms=_ms(x["duration_us"]), cpu_ms=_ms(x["cpu_us"]),
                       logical_reads=_v(x["logical_reads"]), physical_reads=_v(x["physical_reads"]),
                       writes=_v(x["writes"]), row_count=_v(x["row_count"]), result=x["result"])
        else:
            row.update(server_ms="", cpu_ms="", logical_reads="", physical_reads="", writes="",
                       row_count="", result="")
        out.append(row)
    return out, unmatched_xe


def _one_per_slot(h_ts, m_ts):
    """True if the H rows of one session pair 1:1 with its matched check rows (m_ts, sorted),
    each H row inside its check's slot: slot i = [m_ts[i-1], m_ts[i]] (slot 0 = up to m_ts[0]).

    XE timestamps have millisecond precision, so a setup row can tie with the check before
    or after it; closed slot ends allow that. Greedy earliest-slot assignment over sorted
    H rows is exact for these ordered intervals. Fails on two H rows that must share a slot,
    an empty slot, or an H row after the last check.
    """
    if len(h_ts) != len(m_ts):
        return False
    j = 0
    for t in sorted(h_ts):
        while j < len(m_ts) and m_ts[j] < t:
            j += 1  # slot j closed before t
        if j >= len(m_ts) or (j > 0 and m_ts[j - 1] > t):
            return False  # after the last check, or earlier than slot j opens (slot already used)
        j += 1
    return True


# Per-row ceilings for a row to count as connection setup. SQL Server reports cpu_time in
# whole-ms ticks (1000 us), so 1 tick is allowed; live run 3 maxima were 1000 us CPU and
# 150 us duration. Anything above stays unmatched and keeps --strict failing.
SETUP_MAX_CPU_US = 1000
SETUP_MAX_DURATION_US = 2000


def _near_free(x):
    io = (x["logical_reads"], x["physical_reads"], x["writes"])
    if any(x[k] is None for k in METRICS) or x.get("result") != "OK":
        return False
    return (all(v == 0 for v in io) and 0 <= x["cpu_us"] <= SETUP_MAX_CPU_US
            and 0 <= x["duration_us"] <= SETUP_MAX_DURATION_US)


def split_setup(xe_rows, unmatched_xe, call_hashes, n_calls):
    """Set aside unmatched XE rows that have the structure of per-connection setup batches.

    Each check runs on a fresh login; the client may send its own setup batches first.
    An unmatched hash H is set aside only if ALL of these hold (otherwise every row of H
    stays unmatched and --strict keeps failing):
      1. H is not the hash of any recorded check call (duplicate check rows never qualify);
      2. there are >= 2 calls, and on each (run token, session) the rows are split into segments that
         end at a matched check row: every segment holds exactly one H row, no H row
         comes after the last matched row of its session, and the H row count == n_calls;
      3. every H row is measured and near-free: logical reads, physical reads and writes
         all present and 0, CPU present and <= SETUP_MAX_CPU_US, duration present and
         <= SETUP_MAX_DURATION_US (a NULL metric never counts as zero), and result is OK.
    This is a structural test, not proof of which client sent H; the summary says so.
    Returns (setup, rest): setup = [{hash, count, cpu_us, duration_us, ...}], rest = rows.
    """
    unmatched_ids = {id(x) for x in unmatched_xe}
    by_hash = defaultdict(list)
    for x in unmatched_xe:
        by_hash[x["text_sha256_utf16"]].append(x)
    cand = {h for h, xs in by_hash.items()
            if h not in call_hashes and n_calls >= 2 and len(xs) == n_calls
            and all(_near_free(x) for x in xs)}
    if cand:
        # Group by (run token, session): SQL Server reuses session ids, so two runs can share
        # one. A setup row only pairs with matched check rows of its OWN run token (matched
        # rows already carry their call's token), never with another run's checks.
        sessions = defaultdict(list)
        for x in xe_rows:  # already sorted by ts
            sessions[(x.get("host_token"), x["session_id"])].append(x)
        for rs in sessions.values():
            m_ts = [x["t"] for x in rs if id(x) not in unmatched_ids]  # matched check rows
            for c in list(cand):
                if not _one_per_slot([x["t"] for x in rs if x["text_sha256_utf16"] == c], m_ts):
                    cand.discard(c)
    setup, rest = [], []
    for h, xs in by_hash.items():
        if h in cand:
            agg = {"hash": h, "count": len(xs)}
            for k in ("cpu_us", "duration_us", "logical_reads", "physical_reads", "writes"):
                agg[k] = sum(x[k] or 0 for x in xs)
            setup.append(agg)
        else:
            rest.extend(xs)
    rest.sort(key=lambda r: r["t"])
    setup.sort(key=lambda s: s["hash"])
    return setup, rest


def _num(rows, k):
    return [r[k] for r in rows if r[k] != "" and r[k] is not None]


def _sum(vals):
    return round(sum(vals), 1) if vals else 0


def completeness(rows, unmatched_xe, call_docs, expect_runs=None, tempdb=None, harness_failures=(),
                 malformed_xe=(), null_xe=0, bad_result_xe=0, out_of_window=0, xe_files=None, xe_lines=None,
                 no_token_xe=0):
    """Return the reasons this measurement is not complete evidence (empty list = complete).
    xe_files: list of (files, events) trailer tuples from parse_xe. Anything other than
    exactly one trailer reporting exactly one .xel file means rollover (events may be
    gone) or a stale file; an event count other than xe_lines (XE lines seen, parsed or
    malformed) means a cut-off export."""
    why = list(harness_failures)
    if xe_files is not None:
        if len(xe_files) != 1:
            why.append(f"Extended Events export has {len(xe_files)} XEF trailer lines (need exactly 1)")
        else:
            files, events = xe_files[0]
            if files != 1:
                why.append(f"Extended Events capture spans {files} .xel files (rollover or stale file; need 1)")
            if xe_lines is not None and events != xe_lines:
                why.append(f"Extended Events export lists {xe_lines} rows but the trailer counts {events} events")
    if out_of_window:
        why.append(f"{out_of_window} Extended Events rows fall outside their call's time window")
    runs = sorted(d["run"] for d in call_docs)
    if expect_runs is not None and (len(runs) != expect_runs or runs != list(range(1, expect_runs + 1))):
        why.append(f"expected runs 1..{expect_runs}, got {runs}")
    for d in call_docs:
        if d.get("complete") is not True:
            reasons = ", ".join(str(r) for r in d.get("incomplete_reasons") or []) or "no complete flag"
            why.append(f"run {d['run']}: calls file not complete ({reasons})")
        if d.get("check_errors"):
            why.append(f"run {d['run']}: {len(d['check_errors'])} check errors")
        if d.get("skipped_dbs"):
            why.append(f"run {d['run']}: {len(d['skipped_dbs'])} databases skipped")
        if not d.get("calls"):
            why.append(f"run {d['run']}: no calls recorded")
        cs = d.get("calls") or []
        wrong_run = sum(1 for c in cs if c.get("run") != d["run"])
        if wrong_run:
            why.append(f"run {d['run']}: {wrong_run} calls carry another run id")
        seqs = [c.get("seq") for c in cs]
        if seqs != list(range(1, len(cs) + 1)):
            why.append(f"run {d['run']}: call seq is not 1..{len(cs)}")
    if len(runs) != len(set(runs)):
        why.append(f"duplicate run ids in calls files: {runs}")
    # Run tokens: each calls file has one valid token, every call carries it, and no two
    # files share one (a copied or replayed file would otherwise claim the same events).
    toks = []
    for d in call_docs:
        tok = d.get("host_token")
        if not _token(tok):
            why.append(f"run {d['run']}: calls file has no valid host_token")
            continue
        toks.append(tok)
        off = sum(1 for c in d.get("calls") or [] if c.get("host_token") != tok)
        if off:
            why.append(f"run {d['run']}: {off} calls do not carry the file's host_token")
    if len(toks) != len(set(toks)):
        why.append("two or more calls files share a host_token")
    if no_token_xe:
        why.append(f"{no_token_xe} Extended Events rows carry no run token of these calls files")
    bad_wall = sum(1 for d in call_docs for c in d.get("calls", []) if not _reading(c.get("client_wall_ms")))
    if bad_wall:
        why.append(f"{bad_wall} calls have no valid client wall time (need a number >= 0)")
    bad_start = sum(1 for d in call_docs for c in d.get("calls", []) if not _reading(c.get("start_epoch")))
    if bad_start:
        why.append(f"{bad_start} calls have no valid start_epoch (need a number >= 0)")
    if null_xe:
        why.append(f"{null_xe} Extended Events rows have a NULL metric")
    if bad_result_xe:
        why.append(f"{bad_result_xe} Extended Events rows have a result other than OK")
    bad_rc = sum(1 for d in call_docs for c in d.get("calls", []) if c.get("rc") != 0)
    if bad_rc:
        why.append(f"{bad_rc} calls returned nonzero or no rc")
    if malformed_xe:
        why.append(f"{len(malformed_xe)} malformed Extended Events lines")
    null_metric = sum(1 for r in rows if r["matched"] == "yes"
                      and any(r[k] == "" for k in ("server_ms", "cpu_ms", "logical_reads", "physical_reads", "writes",
                                                   "row_count")))
    if null_metric:
        why.append(f"{null_metric} matched calls have a NULL server metric")
    if not rows:
        why.append("no calls")
    unmatched = sum(1 for r in rows if r["matched"] != "yes")
    if unmatched:
        why.append(f"{unmatched} of {len(rows)} calls have no Extended Events row")
    if unmatched_xe:
        why.append(f"{len(unmatched_xe)} Extended Events rows match no call")
    if not tempdb:
        why.append("tempdb pass missing or empty")
    else:
        have, bad, clash = {}, 0, set()
        for t in tempdb:
            key = (t.get("check"), str(t.get("db", "")))  # exact: Sales and sales are two databases
            v = t.get("tempdb_kb")
            if not _reading(v):
                bad += 1
                continue
            if key in have and have[key] != v:
                clash.add(key)
            have[key] = v
        if bad:
            why.append(f"{bad} tempdb entries have no valid reading (need a number >= 0)")
        if clash:
            why.append(f"{len(clash)} check/db pairs have conflicting tempdb readings")
        miss = sorted({(r["check"], r["db"]) for r in rows if r["check"] not in ("DBLIST", "OTHER")
                       and (r["check"], r["db"]) not in have})
        if miss:
            why.append(f"{len(miss)} check/db pairs have no tempdb reading")
    return why


def lax_check(rows, unmatched_xe, malformed_xe):
    """Without --strict: (fail, warnings). A run that matched NO call (or recorded no
    calls) has no server data at all, so it fails (exit 4) instead of passing silently.
    A partial match, unmatched XE rows or malformed XE lines only warn, with counts;
    use --strict to make those fail too."""
    n = len(rows)
    m = sum(1 for r in rows if r["matched"] == "yes")
    warn = []
    if n == 0:
        warn.append("no calls recorded")
    elif m < n:
        warn.append(f"matched {m} of {n} calls to Extended Events rows ({n - m} unmatched)")
    if unmatched_xe:
        warn.append(f"{len(unmatched_xe)} Extended Events rows match no call")
    if malformed_xe:
        warn.append(f"{len(malformed_xe)} malformed Extended Events lines")
    return m == 0, warn


# Upper bound for any reading (tempdb KB, client wall ms, start epoch seconds). Far above any
# real value (1e15 ms is ~31,000 years), low enough that sums, medians and /1000 stay finite.
MAX_READING = 10 ** 15


def _token(v):
    """A run token is exactly hcload-<16 lowercase hex> (what measure_collector.new_run_token makes)."""
    return isinstance(v, str) and TOKEN_RE.fullmatch(v) is not None  # fullmatch: '$' alone allows a final \n


def _reading(v):
    """A reading is a real number in 0..MAX_READING (not bool, None, '', text, NaN or inf).
    Ints are compared without float conversion, so huge ints are rejected, never an OverflowError."""
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return 0 <= v <= MAX_READING
    return isinstance(v, float) and math.isfinite(v) and 0 <= v <= MAX_READING


def summary(rows, unmatched_xe, call_docs, meta_lines=(), incomplete=(), setup=(), lax_failed=False,
            warnings=()):
    runs = sorted({r["run"] for r in rows})
    L = ["# Collector load per check (lab only)", ""]
    if incomplete:
        L += ["**INCOMPLETE - NOT USABLE AS EVIDENCE.** Reasons:", ""]
        L += [f"- {w}" for w in incomplete] + [""]
    if lax_failed:
        L += ["**NO CALL MATCHED AN EXTENDED EVENTS ROW - NOT USABLE AS EVIDENCE.** Details:", ""]
        L += [f"- {w}" for w in warnings] + [""]
    elif warnings:
        L += ["**WARNING - PARTIAL DATA (not checked with --strict).** Details:", ""]
        L += [f"- {w}" for w in warnings] + [""]
    L += [f"- {m}" for m in meta_lines]
    L.append(f"- Runs: {len(runs)}; calls: {len(rows)}; matched to Extended Events: "
             f"{sum(1 for r in rows if r['matched'] == 'yes')}; unmatched XE rows: {len(unmatched_xe)}.")
    L.append("- Server numbers: sqlserver.sql_batch_completed for login hc_reader (duration, cpu_time, "
             "logical/physical reads, writes). Client wall time includes docker exec, sqlcmd start and login.")
    L.append("- tempdb: per-check readings from --tempdb when given (KB); '-' means no reading. "
             "run-load.sh takes them in a separate pass after the timed runs (warm cache): each check "
             "runs once as sa under EXECUTE AS LOGIN = 'hc_reader' in one session, and the reading is "
             "pages allocated (user + internal objects), not pages held.")
    L += ["", "## Per run", "", "| run | calls | client wall s | server ms | CPU ms | logical reads | "
          "physical reads | writes | check errors |", "|---|---|---|---|---|---|---|---|---|"]
    errs = {d["run"]: len(d.get("check_errors", [])) for d in call_docs}
    for n in runs:
        rr = [r for r in rows if r["run"] == n]
        L.append(f"| {n} | {len(rr)} | {_sum(_num(rr, 'client_wall_ms')) / 1000:.1f} | "
                 f"{_sum(_num(rr, 'server_ms'))} | {_sum(_num(rr, 'cpu_ms'))} | {_sum(_num(rr, 'logical_reads')):.0f} | "
                 f"{_sum(_num(rr, 'physical_reads')):.0f} | {_sum(_num(rr, 'writes')):.0f} | {errs.get(n, '?')} |")
    groups = defaultdict(list)
    for r in rows:
        groups[(r["check"], r["db"])].append(r)

    def med(rr, k):
        v = _num(rr, k)
        return statistics.median(v) if v else None

    def fmt(v, nd=1):
        return "-" if v is None or v == "" else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))

    keyed = sorted(groups.items(), key=lambda kv: -(med(kv[1], "cpu_ms") or 0))
    L += ["", "## Per check (median of runs; sorted by CPU)", "",
          "| check | db | client ms | server ms | CPU ms | max CPU ms | logical reads | tempdb KB |",
          "|---|---|---|---|---|---|---|---|"]
    for (chk, db), rr in keyed:
        cpu = _num(rr, "cpu_ms")
        L.append(f"| {chk} | {db} | {fmt(med(rr, 'client_wall_ms'))} | {fmt(med(rr, 'server_ms'), 2)} | "
                 f"{fmt(med(rr, 'cpu_ms'), 2)} | {fmt(max(cpu) if cpu else None, 2)} | "
                 f"{fmt(med(rr, 'logical_reads'), 0)} | {fmt(rr[0]['tempdb_kb'])} |")
    w = sum(_num(rows, "writes"))
    L += ["", "## Reading this", "",
          f"- Writes reported by the server across all runs: {w:.0f}. (Catalog and DMV reads can still "
          "show internal worktable pages; tempdb column shows the size.)",
          "- One lab container, tiny database, light background workload: numbers show the order of cost, "
          "not a guarantee for a large production server. Catalog checks grow with object count; "
          "S13/S14/S21 grow with plan cache and file count."]
    if setup:
        L += ["", "## Likely per-connection setup batches (excluded from per-check numbers)", "",
              "Structural match, not proof of the sender: hash belongs to no check; on its session it "
              "appears exactly once before each matched check row and never after the last; every row has "
              f"measured 0 reads and 0 writes, CPU <= {SETUP_MAX_CPU_US / 1000:g} ms and duration <= "
              f"{SETUP_MAX_DURATION_US / 1000:g} ms. Most likely the client's login setup. Totals over all calls:", "",
              "| hash | rows | server ms | CPU ms | logical reads | physical reads | writes |",
              "|---|---|---|---|---|---|---|"]
        L += [f"| {s['hash'][:16]} | {s['count']} | {s['duration_us'] / 1000:.1f} | {s['cpu_us'] / 1000:.1f} | "
              f"{s['logical_reads']} | {s['physical_reads']} | {s['writes']} |" for s in setup]
    if unmatched_xe:
        L += ["", "## Unmatched XE rows", ""]
        L += [f"- {x['ts']} db={x['database']} cpu_us={x['cpu_us']} hash={x['text_sha256_utf16'][:12]}"
              for x in unmatched_xe[:20]]
    return "\n".join(L) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--calls", nargs="+", required=True)
    p.add_argument("--xe", required=True)
    p.add_argument("--tempdb")
    p.add_argument("--csv", required=True)
    p.add_argument("--summary", required=True)
    p.add_argument("--meta", help="text file; each line becomes a header bullet")
    p.add_argument("--strict", action="store_true",
                   help="exit 4 (summary marked INCOMPLETE) unless every run, call, XE row and tempdb reading is complete")
    p.add_argument("--expect-runs", type=int)
    p.add_argument("--window-tolerance-s", type=float, default=DEFAULT_WINDOW_TOL_S,
                   help="seconds of slack around each call's [start, start + client wall] window an XE "
                        "row must fall in to match it (default %(default)s; must be 0..60)")
    p.add_argument("--harness-failure", action="append", default=[],
                   help="failure seen by the driver script; always makes the result incomplete")
    a = p.parse_args(argv)
    if not (math.isfinite(a.window_tolerance_s) and 0 <= a.window_tolerance_s <= 60):
        p.error("--window-tolerance-s must be a number from 0 to 60")
    docs = []
    for path in a.calls:
        with open(path, encoding="utf-8") as f:
            docs.append(json.load(f))
    malformed, trailer = [], []
    with open(a.xe, encoding="utf-8", errors="replace") as f:
        xe_text = f.read()
    xe = parse_xe(xe_text, malformed, trailer)
    xe_lines = sum(1 for ln in xe_text.splitlines() if ln.split(SEP)[0].strip() == "XE")
    tdb = None
    if a.tempdb:
        with open(a.tempdb, encoding="utf-8") as f:
            tdb = json.load(f)
    meta = []
    if a.meta:
        with open(a.meta, encoding="utf-8", errors="replace") as f:
            meta = [ln.strip() for ln in f if ln.strip() and not ln.startswith("ok:")]
    oow = []
    rows, unmatched = join(docs, xe, tdb, a.window_tolerance_s, oow)
    call_hashes = {c["text_sha256_utf16"].upper() for d in docs for c in d.get("calls", [])}
    setup, unmatched = split_setup(xe, unmatched, call_hashes, len(rows))
    null_xe = sum(1 for x in xe if any(x[k] is None for k in METRICS))  # all rows, setup ones included
    bad_result = sum(1 for x in xe if x["result"] != "OK")  # all rows, setup ones included
    run_tokens = {d.get("host_token") for d in docs if _token(d.get("host_token"))}
    no_token = sum(1 for x in xe if x.get("host_token") not in run_tokens)  # setup rows included
    why = (completeness(rows, unmatched, docs, a.expect_runs, tdb, a.harness_failure, malformed, null_xe,
                        bad_result, len(oow), trailer, xe_lines, no_token) if a.strict else [])
    # --strict keeps its own gate unchanged; lax mode still refuses a run with no matched call.
    lax_failed, warnings = (False, []) if a.strict else lax_check(rows, unmatched, malformed)
    with open(a.csv, "x", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS)
        w.writeheader()
        w.writerows(rows)
    with open(a.summary, "x", encoding="utf-8") as f:
        f.write(summary(rows, unmatched, docs, meta, why, setup, lax_failed, warnings))
    res = {"rows": len(rows), "matched": sum(1 for r in rows if r["matched"] == "yes"),
           "unmatched_xe": len(unmatched), "malformed_xe": len(malformed),
           "setup_xe": sum(s["count"] for s in setup), "out_of_window_xe": len(oow),
           "foreign_token_xe": no_token,
           "strict": a.strict,
           "complete": bool(a.strict) and not why, "incomplete_reasons": why}
    if not a.strict:
        res.update(no_match=lax_failed, warnings=warnings)
        for w_ in warnings:
            print(f"aggregate.py: {'ERROR' if lax_failed else 'WARNING'}: {w_}", file=sys.stderr)
    print(json.dumps(res))
    return 4 if why or lax_failed else 0


if __name__ == "__main__":
    sys.exit(main())
