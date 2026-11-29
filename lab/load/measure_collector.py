"""LAB ONLY: run the real collector once and time every query it sends.

This wraps the kit's own Sqlcmd connection, so the queries, their order and the guard
are exactly what a customer run sends. For each call it records the check id, the
database, the client wall time and a hash of the batch text.

Client wall time is measured around one sqlcmd process: it includes process start,
login and (with --docker) docker exec. It is an upper bound on what one check costs
the client side, not the server-side CPU of the query. Server CPU, reads and tempdb
need a separate server capture; the hash is there so that capture can be joined to
these calls. Each run also makes a random host token (hcload-<16 hex>) and sends it
as the sqlcmd workstation name (-H) on every login, and records it on every call:
the capture reads it back per event, so events of one run can be told apart from
events of another run or an earlier capture. The token is client-supplied correlation,
not provenance or authentication: it separates runs only when every client on the lab
server is isolated and trusted. It does not defend against a client that copies a token.

Usage (from the kit root, password in SQLCMDPASSWORD as for sqlhc):
  python3 lab/load/measure_collector.py --run 1 --out calls-1.json \\
      --server localhost --user hc_reader --trust-cert \\
      --sqlcmd /opt/mssql-tools18/bin/sqlcmd --docker CONTAINER

Exit codes: 0 = complete run; 5 = run finished but some checks returned errors;
6 = run finished but some databases were skipped (unusual names), so they were not
measured. For 5 and 6 the calls JSON is still written, with "complete": false and
"incomplete_reasons", but it is not a complete measurement. If the run stops on an
exception (timeout, interrupt, refusal), an incomplete JSON with the timings taken so
far is written first and the exception is then raised again.
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from sqlhc import runner  # noqa: E402
from sqlhc.checks import DB_CHECKS, DB_PRIV_PROBE, PRIV_PROBE, SERVER_CHECKS  # noqa: E402

DBLIST_PREFIX = "SELECT name FROM sys.databases WHERE database_id > 4"


def norm(sql):
    """Normalise batch text for hashing: drop CR, LF/TAB -> space, trim spaces.

    A server-side capture must apply the same steps (REPLACE chain + LTRIM/RTRIM)."""
    return sql.replace("\r", "").replace("\n", " ").replace("\t", " ").strip(" ")


def text_hash(sql):
    """SHA-256 of the normalised text as UTF-16LE (= HASHBYTES('SHA2_256') over nvarchar)."""
    return hashlib.sha256(norm(sql).encode("utf-16-le")).hexdigest().upper()


def label_map():
    return {norm(c["sql"]): c["id"] for c in SERVER_CHECKS + DB_CHECKS + [PRIV_PROBE, DB_PRIV_PROBE]}


def label_of(sql, labels):
    n = norm(sql)
    if n in labels:
        return labels[n]
    if n.startswith(DBLIST_PREFIX):
        return "DBLIST"
    return "OTHER"


TOKEN_PREFIX = "hcload-"


def new_run_token():
    """Random per-run token, e.g. hcload-3f9a0c1d2b4e5f60 (64 random bits)."""
    return TOKEN_PREFIX + secrets.token_hex(8)


def tag_host(inner, token):
    """Make every sqlcmd login of this run send `token` as its workstation name (-H).

    The server records it per session (sys.dm_exec_sessions.host_name) and the Extended
    Events capture reads it with the sqlserver.client_hostname action. aggregate.py then
    joins an event to a call only if both carry the same token, so an event from another
    run or an earlier capture of these isolated, trusted lab clients does not stand in for
    this run's call. Any client can send any workstation name, so this is correlation, not
    proof of who sent the event. The batch text sent to
    the server is unchanged (the kit's guard refuses comments, so no token goes in there)."""
    if not (isinstance(token, str) and re.fullmatch(TOKEN_PREFIX + "[0-9a-f]{16}", token)):
        raise ValueError("bad run token")
    inner.base = list(inner.base) + ["-H", token]
    return inner


class TimedConn:
    """Drop-in for runner.Sqlcmd: forwards each query unchanged and records its timing.

    host_token is recorded on every call; it must be the -H value the inner connection
    sends (see tag_host), so the server-side capture can be tied to this run."""

    def __init__(self, inner, run, clock=time.perf_counter, wall=time.time, host_token=None):
        self.inner, self.run, self.calls = inner, run, []
        self.clock, self.wall = clock, wall
        self.host_token = host_token if host_token is not None else new_run_token()
        self.labels = label_map()

    def query(self, sql, db="master"):
        rec = {"run": self.run, "seq": len(self.calls) + 1, "check": label_of(sql, self.labels), "db": db,
               "host_token": self.host_token, "text_sha256_utf16": text_hash(sql), "sql": sql}
        t0, p0 = self.wall(), self.clock()
        try:
            rc, out, err = self.inner.query(sql, db)
        except BaseException as e:
            # A timeout or interrupt may still have cost the server something: keep the row, re-raise.
            rec.update(start_epoch=round(t0, 3), client_wall_ms=round((self.clock() - p0) * 1000.0, 1),
                       rc=None, out_chars=0, exception=type(e).__name__)
            self.calls.append(rec)
            raise
        rec.update(start_epoch=round(t0, 3), client_wall_ms=round((self.clock() - p0) * 1000.0, 1),
                   rc=rc, out_chars=len(out or ""))
        self.calls.append(rec)
        return rc, out, err


def summarize(calls):
    """Per (check id, database): call count and client wall ms min / median / max."""
    groups = {}
    for c in calls:
        groups.setdefault((c["check"], c["db"]), []).append(c["client_wall_ms"])
    out = []
    for (chk, db), ms in sorted(groups.items()):
        s = sorted(ms)
        mid = len(s) // 2
        med = s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2.0
        out.append({"check": chk, "db": db, "calls": len(s), "min_ms": s[0],
                    "median_ms": round(med, 1), "max_ms": s[-1]})
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", type=int, required=True)
    p.add_argument("--out", required=True, help="calls JSON to write (must not exist)")
    p.add_argument("--server", required=True)
    p.add_argument("--user", required=True)
    p.add_argument("--trust-cert", action="store_true")
    p.add_argument("--sqlcmd", default="sqlcmd")
    p.add_argument("--docker")
    p.add_argument("--docker-cmd", default="docker")
    a = p.parse_args(argv)
    # Check the output path before any SQL runs, so a bad path cannot waste a lab run.
    if os.path.lexists(a.out):
        raise SystemExit(f"refusing to overwrite {a.out}")
    if not os.path.isdir(os.path.dirname(os.path.abspath(a.out))):
        raise SystemExit(f"output folder does not exist: {os.path.dirname(os.path.abspath(a.out))}")
    inner = runner.Sqlcmd(a.server, a.user, False, a.trust_cert, a.docker, a.sqlcmd, docker_cmd=a.docker_cmd)
    token = new_run_token()
    conn = TimedConn(tag_host(inner, token), a.run, host_token=token)
    t0 = time.perf_counter()
    try:
        data = runner.collect(conn)
    except BaseException as e:
        # Timeout, interrupt or refusal mid-run: keep the timings taken so far in an artifact
        # that says plainly it is incomplete, then re-raise so the caller still sees the failure.
        doc = {"run": a.run, "host_token": token, "complete": False, "incomplete_reasons": ["exception"],
               "exception": type(e).__name__, "total_wall_ms": round((time.perf_counter() - t0) * 1000.0, 1),
               "per_check": summarize(conn.calls), "calls": conn.calls}
        try:
            write_doc(a.out, doc)
        except Exception as w:
            # Never let a failed artifact write (or its diagnostic) hide the original failure.
            try:
                print(f"could not write incomplete artifact: {type(w).__name__}", file=sys.stderr)
            except Exception:
                pass
        raise
    total = (time.perf_counter() - t0) * 1000.0
    errors = runner.errors_of(data)
    skipped = list(data.get("skipped_dbs") or [])
    reasons = (["check_errors"] if errors else []) + (["skipped_dbs"] if skipped else [])
    doc = {"run": a.run, "host_token": token, "complete": not reasons, "incomplete_reasons": reasons,
           "started": data["started"], "collector_secs": data["secs"],
           "total_wall_ms": round(total, 1), "dbs": data["dbs"], "skipped_dbs": skipped, "check_errors": errors,
           "per_check": summarize(conn.calls), "calls": conn.calls}
    write_doc(a.out, doc)
    print(json.dumps({"run": a.run, "calls": len(conn.calls), "total_wall_ms": doc["total_wall_ms"],
                      "check_errors": len(errors), "skipped_dbs": len(skipped), "complete": doc["complete"]}))
    if errors:
        return 5
    return 6 if skipped else 0


def write_doc(path, doc):
    with open(path, "x", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)


if __name__ == "__main__":
    sys.exit(main())
