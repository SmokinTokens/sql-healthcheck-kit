"""LAB ONLY: tempdb pages each check allocates, read as the hc_reader login.

sql_batch_completed has no tempdb column, and each collector call is its own short
session, so tempdb use is measured in a separate pass after the collector runs. The
pass replays exactly the (check, database) pairs the collector sent, in its order,
taken from the calls-*.json files measure_collector.py wrote. For each pair it runs,
in ONE sa session: USE the database, EXECUTE AS LOGIN = 'hc_reader', the catalog
check text, REVERT, then a reading of sys.dm_db_session_space_usage for its own
session. That view is cumulative per session and is updated when each batch ends, so
one check's cost is the difference between two readings (pages allocated, not net
pages held: user objects + internal objects such as sort/hash worktables).

Limits, stated in SUMMARY: the pass runs the checks under impersonation in one sa
session, not as separate hc_reader logins, and after the timed runs (warm cache).
Because EXECUTE AS LOGIN makes the batches look like hc_reader to the Extended Events
filter, run-load.sh runs this pass only after the capture is stopped and exported.

This is a lab measurement tool run as sa on a throwaway container. It is not part of
the shipped collector and does not pass the collector's read-only guard.

Binding: every call's text hash must equal the hash of the catalog check with that id,
so the pass runs the same text the collector sent. Each reading carries a random
per-pass nonce and its plan index; parse accepts only a complete, in-order set of
readings with that nonce (check output printed between readings cannot pose as one).

  python3 lab/load/tempdb_pass.py script --calls calls-1.json ... --sql pass.sql --plan plan.json
  (run pass.sql as sa: sqlcmd -b -x -h -1 -W -s <0x1F>; -x so no $(var) is expanded)
  python3 lab/load/tempdb_pass.py parse --plan plan.json --raw raw.txt --out tempdb.json

Exit codes: 0 = ok; 2 = refused (bad input, unknown check, hash mismatch, bad name);
4 = parse found the pass incomplete or malformed (no output file is written).
"""
import argparse
import json
import os
import re
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from measure_collector import text_hash  # noqa: E402
from sqlhc.checks import DB_CHECKS, DB_PRIV_PROBE, PRIV_PROBE, SERVER_CHECKS  # noqa: E402
from sqlhc.runner import DB_NAME_OK  # noqa: E402

SEP = "\x1f"
NONCE_RE = re.compile(r"[0-9a-f]{32}\Z")
# Page counters: 1..18 ASCII digits or 0 (int() alone would also take '+5', ' 5', '٥').
COUNT_RE = re.compile(r"(0|[1-9][0-9]{0,17})\Z")
SKIP_LABELS = ("DBLIST", "OTHER")  # not catalog checks; aggregate.py needs no tempdb reading for them
READING = ("SELECT 'TDB', '{nonce}', {idx}, user_objects_alloc_page_count, internal_objects_alloc_page_count\n"
           "FROM sys.dm_db_session_space_usage WHERE session_id = @@SPID;\nGO\n")


class Refused(Exception):
    pass


class Incomplete(Exception):
    pass


def catalog():
    return {c["id"]: c["sql"] for c in SERVER_CHECKS + DB_CHECKS + [PRIV_PROBE, DB_PRIV_PROBE]}


def _sql_ok(sql):
    """Check text must be safe to place between GO lines in a sqlcmd script."""
    for ln in sql.replace("\r", "").split("\n"):
        s = ln.strip()
        if re.match(r"(?i)GO\b", s) or s.startswith(":") or s.startswith("!!"):
            return False
    return True


def plan_from_calls(call_docs):
    """(check, db) pairs in first-seen collector order, deduplicated; refuses anything
    that is not exactly a catalog check sent to a plainly named database."""
    cat = catalog()
    seen, out = set(), []
    for d in call_docs:
        if not isinstance(d, dict) or not isinstance(d.get("calls"), list):
            raise Refused("calls file has no calls list")
        for c in d["calls"]:
            if not isinstance(c, dict):
                raise Refused("call is not an object")
            chk, db, h = c.get("check"), c.get("db"), c.get("text_sha256_utf16")
            if chk in SKIP_LABELS:
                continue
            if not isinstance(chk, str) or chk not in cat:
                raise Refused(f"unknown check id {chk!r}")
            if not isinstance(db, str) or not DB_NAME_OK.match(db) or db != db.strip():
                raise Refused(f"database name refused for {chk}: {db!r}")
            if not isinstance(h, str) or h.upper() != text_hash(cat[chk]):
                raise Refused(f"{chk} in {db}: call text hash differs from the catalog check")
            if (chk, db) not in seen:
                seen.add((chk, db))
                out.append({"check": chk, "db": db})
    if not out:
        raise Refused("no catalog checks in the calls files")
    return out


def script(plan, nonce):
    if not NONCE_RE.match(nonce):
        raise Refused("bad nonce")
    cat = catalog()
    parts = ["SET NOCOUNT ON;\nGO\nUSE [master];\nGO\n", READING.format(nonce=nonce, idx=0)]
    for i, p in enumerate(plan, 1):
        sql = cat[p["check"]]
        if not _sql_ok(sql):
            raise Refused(f"{p['check']}: check text has a GO or sqlcmd command line")
        db = p["db"].replace("]", "]]")
        parts.append(f"USE [{db}];\nGO\nEXECUTE AS LOGIN = N'hc_reader';\nGO\n{sql}\nGO\nREVERT;\nGO\n")
        parts.append(READING.format(nonce=nonce, idx=i))
    return "".join(parts)


def parse(text, plan, nonce):
    """Readings 0..len(plan), exactly once each, in order, with this pass's nonce.
    Returns per-pair deltas; raises Incomplete on anything else."""
    got = []
    for ln in text.splitlines():
        p = ln.split(SEP)
        if p[0].strip() != "TDB":
            continue  # check output, not a reading
        # The TDB marker is reserved: a record with it must be a whole, well-formed reading.
        if len(p) != 5:
            raise Incomplete(f"malformed reading record ({len(p)} fields)")
        if p[1].strip() != nonce:
            raise Incomplete("reading with a foreign nonce")
        idx, u, i = (x.strip() for x in p[2:])
        if not (COUNT_RE.match(idx) and COUNT_RE.match(u) and COUNT_RE.match(i)):
            raise Incomplete("malformed reading")
        got.append((int(idx), int(u), int(i)))
    want = len(plan) + 1
    if [g[0] for g in got] != list(range(want)):
        raise Incomplete(f"expected readings 0..{want - 1} once each in order, got {len(got)}")
    out = []
    for k, p in enumerate(plan):
        du, di = got[k + 1][1] - got[k][1], got[k + 1][2] - got[k][2]
        if du < 0 or di < 0:
            raise Incomplete(f"{p['check']} in {p['db']}: cumulative counter went down")
        out.append({"check": p["check"], "db": p["db"], "user_pages": du, "internal_pages": di,
                    "tempdb_kb": (du + di) * 8})
    return out


def _load(path):
    def bad_const(x):
        raise ValueError(f"non-finite constant {x}")

    def no_dup(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(pairs)
    with open(path, encoding="utf-8") as f:
        return json.load(f, parse_constant=bad_const, object_pairs_hook=no_dup)


def _write_new(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("script")
    s.add_argument("--calls", nargs="+", required=True)
    s.add_argument("--sql", required=True)
    s.add_argument("--plan", required=True)
    r = sub.add_parser("parse")
    r.add_argument("--plan", required=True)
    r.add_argument("--raw", required=True)
    r.add_argument("--out", required=True)
    a = p.parse_args(argv)
    try:
        if a.cmd == "script":
            plan = plan_from_calls([_load(c) for c in a.calls])
            nonce = secrets.token_hex(16)
            sql = script(plan, nonce)
            _write_new(a.plan, json.dumps({"nonce": nonce, "pairs": plan}, indent=1))
            _write_new(a.sql, sql)
            return 0
        doc = _load(a.plan)
        if not (isinstance(doc, dict) and isinstance(doc.get("nonce"), str) and NONCE_RE.match(doc["nonce"])
                and isinstance(doc.get("pairs"), list) and doc["pairs"]):
            raise Refused("plan file malformed")
        with open(a.raw, encoding="utf-8", errors="replace") as f:
            res = parse(f.read(), doc["pairs"], doc["nonce"])
        _write_new(a.out, json.dumps(res, indent=1))
        return 0
    except (Refused, ValueError, OSError, KeyError, TypeError) as e:
        print(f"tempdb_pass: refused: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    except Incomplete as e:
        print(f"tempdb_pass: INCOMPLETE: {e}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
