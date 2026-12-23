#!/usr/bin/env bash
# LAB ONLY: measure what the collector costs the server, per check.
# Starts a throwaway SQL Server container, seeds DemoShop (lab/seed-demo.sql),
# creates hc_reader, starts the Extended Events capture (lab/load/xe-start.sql),
# replays lab/load/workload-loop.sql in the background as sa (not captured), runs the
# real collector RUNS times (default 3) through lab/load/measure_collector.py, stops
# and exports the capture, then builds per-check.csv + SUMMARY.md in OUT_DIR with
# lab/load/aggregate.py --strict.
#
# The capture is stopped (lab/load/xe-stop.sql) on EVERY exit path: success, any
# failure after the start was attempted, and interrupt (INT/TERM), from the EXIT trap,
# before the container is removed. So no capture keeps writing, even with KEEP=1.
# During that cleanup further INT/TERM are ignored, so a second signal cannot cut the
# stop short; the stop is bounded at 60 s instead. Cleanup also kills and reaps every
# child still in the job table (TERM, then KILL), so a child launched just before a
# signal cannot outlive the driver. Every docker call is bounded by a timeout, and the
# setup SQL runs in the background + wait, so a hung client cannot hold a signal back.
# The container is created, then started, so a created container that fails to start is
# still removed (by id). KEEP=1 stops the container (so no SQL keeps running in it) but
# does not remove it. EXPECT_IMAGE_ID is a literal hex prefix of the image id.
#
# Passwords: random, in this process's environment only, never on argv.
# Usage: DOCKER="sudo -n --preserve-env=MSSQL_SA_PASSWORD,SQLCMDPASSWORD,HC_PW docker" \
#          [EXPECT_IMAGE_ID=<id prefix>] bash lab/load/run-load.sh [CONTAINER_NAME] [OUT_DIR]
# The image must already be local (--pull=never). The script refuses an existing
# container name and removes only the container it created (unless KEEP=1).
#
# Exit codes: 0 = every run, the workload, the capture and the join are complete;
# 2 = refused or container setup failed; 3 = a setup SQL script failed;
# 4 = finished but INCOMPLETE (reasons in OUT_DIR/SUMMARY.md and meta.txt): not evidence;
# 130/143 = interrupted. Per-check tempdb pages come from a separate pass after the
# capture is stopped (lab/load/tempdb_pass.py, warm cache, impersonated hc_reader in one
# sa session); a failed or skipped pass also gives 4.
set -uo pipefail
NAME="${1:-test-sqlhc-load}"
OUT="${2:-lab-load-out}"
RUNS="${RUNS:-3}"
PAUSE="${PAUSE:-3}"   # seconds between steps (XE dispatch latency is 1 s); tests set 0
DOCKER="${DOCKER:-docker}"
IMAGE="${IMAGE:-mcr.microsoft.com/mssql/server:2022-latest}"
EXPECT_IMAGE_ID="${EXPECT_IMAGE_ID:-}"
SQLCMD=/opt/mssql-tools18/bin/sqlcmd
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$(dirname "$HERE")")"
PY="${PY:-python3}"
SEPC=$'\x1f'
# The collector runs in its own process group (setsid), so cleanup can end its sqlcmd /
# docker exec children too; without setsid that cannot be done, so refuse.
command -v setsid >/dev/null 2>&1 || { echo "refusing: setsid (util-linux) not found"; exit 2; }
# Positive whole numbers only, no leading zero: timeout treats 0 (and 00) as "no limit",
# and $(( )) reads 08/09 as bad octal.
case "$RUNS" in ''|*[!0-9]*|0*) echo "refusing: RUNS must be a positive whole number"; exit 2;; esac
case "$PAUSE" in ''|*[!0-9]*) echo "refusing: PAUSE must be a whole number of seconds"; exit 2;; esac
WL_WAIT="${WL_WAIT:-30}"   # seconds to wait for workload sessions to end after the loop stops
case "$WL_WAIT" in ''|*[!0-9]*|0*) echo "refusing: WL_WAIT must be a positive whole number"; exit 2;; esac
CLEAN_TIMEOUT="${CLEAN_TIMEOUT:-60}"   # seconds each exit step (capture stop, container stop/rm) may take
case "$CLEAN_TIMEOUT" in ''|*[!0-9]*|0*) echo "refusing: CLEAN_TIMEOUT must be a positive whole number"; exit 2;; esac
STEP_TIMEOUT="${STEP_TIMEOUT:-600}"   # seconds each setup SQL script (seed, grants, capture start) may take
case "$STEP_TIMEOUT" in ''|*[!0-9]*|0*) echo "refusing: STEP_TIMEOUT must be a positive whole number"; exit 2;; esac
# Expected image: a hex prefix of the image id, with or without "sha256:".
# Unset or empty = no check; anything else must leave a hex prefix ("sha256:" alone is refused).
if [ -n "$EXPECT_IMAGE_ID" ]; then
  EXPECT_IMAGE_ID="${EXPECT_IMAGE_ID#sha256:}"
  case "$EXPECT_IMAGE_ID" in ''|*[!0-9a-f]*) echo "refusing: EXPECT_IMAGE_ID must be a lowercase hex id prefix"; exit 2;; esac
fi
[ -e "$OUT" ] && { echo "refusing: $OUT exists"; exit 2; }
mkdir -p "$OUT" || { echo "refusing: cannot create $OUT"; exit 2; }
OUT="$(cd "$OUT" && pwd)"   # absolute: the collector and aggregate steps run from the kit root
META="$OUT/meta.txt"
note() { echo "$*" | tee -a "$META"; }

timeout -k 5 "$CLEAN_TIMEOUT" $DOCKER inspect --type container "$NAME" >/dev/null 2>&1; irc=$?
if [ "$irc" = 0 ]; then
  note "RESULT: refusing: container $NAME already exists (not ours, not touched)"; exit 2
fi
case "$irc" in 124|137) note "RESULT: refusing: docker inspect timed out after ${CLEAN_TIMEOUT} s"; exit 2;; esac

randpw() { "$PY" -I -c 'import secrets; print("Lab-" + secrets.token_urlsafe(18) + "9a!")'; }
export MSSQL_SA_PASSWORD="$(randpw)"
export HC_PW="$(randpw)"
[ -n "$MSSQL_SA_PASSWORD" ] && [ -n "$HC_PW" ] || { note "RESULT: could not make lab passwords"; exit 2; }

WL_PID=""
COL_PID=""
COL_PREV="none"  # $! just before a collector launch (see cleanup)
COL_LAUNCH=0     # 1 from just before a collector fork until its group is stopped
CID=""          # set only after our own docker run succeeds
XE_ON=0         # 1 from the moment xe-start.sql is attempted until xe-stop.sql succeeds
FAIL=()

xe_stop() {  # stop the capture; nonzero if the stop script failed or took over CLEAN_TIMEOUT s
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 5 "$CLEAN_TIMEOUT" $DOCKER exec -i -e SQLCMDPASSWORD "$CID" \
    $SQLCMD -S localhost -U sa -C -b -i /dev/stdin < "$HERE/xe-stop.sql" >/dev/null 2>&1
}

stop_workload() {  # end the loop AND its running docker exec client (the loop's TERM trap kills it)
  [ -n "$WL_PID" ] || return 0
  kill "$WL_PID" 2>/dev/null; wait "$WL_PID" 2>/dev/null; WL_PID=""
}

kill_jobs() {  # every child still in this shell's job table: TERM, up to 10 s, then KILL; reap
  # A job is in the table from the moment it is forked, so this also catches a child
  # launched just before a signal, whose pid never reached WL_PID/COL_PID. TERM first,
  # and wait longer than any inner escalation (timeout -k 5 KILLs its own child 5 s after
  # TERM; the workload loop's trap waits 8 s), so KILL never hits a timeout monitor
  # before it has killed its child: a KILLed monitor would orphan that child.
  # A job may lead its own process group (the collector, started with setsid): its whole
  # group is signalled and waited for too, so the collector's docker exec / sqlcmd child
  # (which loses its own timeout when the Python collector dies) cannot outlive the driver.
  # "kill -- -PID" for a job that leads no group finds nothing and does no harm.
  local j k g grps live
  j="$(jobs -pr)"; grps="$j${COL_PID:+ $COL_PID}"
  [ -n "$j" ] && kill -TERM $j 2>/dev/null
  for g in $grps; do kill -TERM -- "-$g" 2>/dev/null; done
  for k in $(seq 1 100); do
    live="$(jobs -pr)"
    for g in $grps; do kill -0 -- "-$g" 2>/dev/null && live=1; done
    [ -z "$live" ] && break; sleep 0.1
  done
  j="$(jobs -pr)"; [ -n "$j" ] && kill -KILL $j 2>/dev/null
  for g in $grps; do kill -KILL -- "-$g" 2>/dev/null; done
  [ -n "$j" ] && wait $j 2>/dev/null   # by pid, never a bare wait (see wl_term)
}

stop_group() {  # $1 = process group id: TERM, up to 10 s, then KILL anything left in it
  local g="$1" k
  kill -0 -- "-$g" 2>/dev/null || return 0
  kill -TERM -- "-$g" 2>/dev/null
  for k in $(seq 1 100); do kill -0 -- "-$g" 2>/dev/null || return 0; sleep 0.1; done
  kill -KILL -- "-$g" 2>/dev/null
  return 0
}

cleanup() {
  local rc=$?
  # Ignore (not reset) INT/TERM: a second signal must not cut the capture stop short.
  # Children started from here inherit the ignore, so a process-group signal cannot kill
  # the stop client either; xe_stop is bounded by timeout instead.
  trap - EXIT
  trap '' INT TERM
  # A signal between the collector's fork and COL_PID=$! leaves COL_PID empty, and a
  # collector that already exited is no longer in jobs -pr, while a child it left may
  # still run in its group. $! is set at the fork, so take it when it changed since the
  # launch began (COL_PREV). Linux keeps a pid unused while it still names a live group.
  if [ -z "$COL_PID" ] && [ "$COL_LAUNCH" = 1 ] && [ "${!:-none}" != "$COL_PREV" ]; then COL_PID=$!; fi
  [ -n "$COL_PID" ] && kill -TERM -- "-$COL_PID" "$COL_PID" 2>/dev/null   # whole collector group
  stop_workload
  kill_jobs
  if [ -n "$CID" ] && [ "$XE_ON" = 1 ]; then
    if xe_stop; then
      XE_ON=0; note "capture stopped on exit (xe-stop.sql)"
    else
      note "WARNING: xe-stop.sql failed on exit; capture may still be running"
      [ "$rc" = 0 ] && rc=4
    fi
  fi
  if [ -n "$CID" ]; then
    # Removing (or, with KEEP=1, stopping) the container ends every process in it: any
    # workload or collector SQL still running there after its host-side client was killed.
    # Bounded like the capture stop: INT/TERM are ignored here, so nothing may hang.
    if [ "${KEEP:-0}" = 1 ]; then
      timeout -k 5 "$CLEAN_TIMEOUT" $DOCKER stop "$CID" >/dev/null 2>&1 && note "container stopped and kept (KEEP=1): $NAME (${CID:0:12})" \
        || { note "WARNING: docker stop failed for $NAME (${CID:0:12})"; [ "$rc" = 0 ] && rc=4; }
    else
      timeout -k 5 "$CLEAN_TIMEOUT" $DOCKER rm -f "$CID" >/dev/null 2>&1 && note "container removed: $NAME (${CID:0:12})" \
        || { note "WARNING: docker rm failed for $NAME (${CID:0:12})"; [ "$rc" = 0 ] && rc=4; }
    fi
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'note "RESULT: interrupted (INT)"; exit 130' INT
trap 'note "RESULT: interrupted (TERM)"; exit 143' TERM

# create, then start: CID is known as soon as the container exists, so a container that
# was created but failed to start is still removed by cleanup (by id, never by name).
# If create printed an id but then failed or timed out, keep that id: the container may
# exist, so cleanup removes it (by that id). Anything that is not one plain token is dropped.
crc=0
CID="$(timeout -k 5 "$STEP_TIMEOUT" $DOCKER create --pull=never --name "$NAME" --cpus 4 --memory 4g -e MSSQL_MEMORY_LIMIT_MB=3200 \
  -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD "$IMAGE")" || crc=$?
case "$CID" in ''|*[!0-9A-Za-z]*) CID="";; esac
[ "$crc" = 0 ] || { note "RESULT: docker create failed (exit $crc; image must be local)${CID:+; removing printed id ${CID:0:12}}"; exit 2; }
[ -n "$CID" ] || { note "RESULT: docker create printed no container id"; exit 2; }
IMG_ID="$(timeout -k 5 "$CLEAN_TIMEOUT" $DOCKER inspect -f '{{.Image}}' "$CID" 2>/dev/null)"
note "image: $IMAGE (${IMG_ID:0:19})"
if [ -n "$EXPECT_IMAGE_ID" ]; then
  # Literal prefix match on the bare id (quoted, so no pattern characters apply).
  case "${IMG_ID#sha256:}" in
    "$EXPECT_IMAGE_ID"*) ;;
    *) note "RESULT: image id ${IMG_ID:0:19} is not the expected $EXPECT_IMAGE_ID"; exit 2;;
  esac
fi
timeout -k 5 "$STEP_TIMEOUT" $DOCKER start "$CID" >/dev/null || { note "RESULT: docker start failed"; exit 2; }
note "container limits: 4 CPUs, 4 GB, max server memory 3200 MB"
ready=""
for i in $(seq 1 120); do
  if SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 2 10 $DOCKER exec -e SQLCMDPASSWORD "$CID" \
       $SQLCMD -S localhost -U sa -C -Q "SELECT 1" >/dev/null 2>&1; then ready="$i"; break; fi
  sleep 2
done
[ -n "$ready" ] || { note "RESULT: SQL Server not ready after 240 s"; exit 2; }

as_sa() {  # $1 = sql file on stdin; output withheld (failed batches can echo values)
  # bash runs a trap only after a foreground command returns, so a hung client here would
  # hold INT/TERM (and the capture stop) back. So: bounded by STEP_TIMEOUT s, and run in
  # the background + wait, so a signal reaches the trap at once; cleanup's kill_jobs then
  # ends the client (it is in the job table even if a signal lands before $! is read).
  local rc=0 p
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 5 "$STEP_TIMEOUT" $DOCKER exec -i -e SQLCMDPASSWORD -e HC_PW "$CID" \
       $SQLCMD -S localhost -U sa -C -b -i /dev/stdin < "$1" >/dev/null 2>&1 &
  p=$!
  wait "$p" || rc=$?
  if [ "$rc" != 0 ]; then
    note "RESULT: failed at $(basename "$1") (exit $rc; output withheld)"; exit 3
  fi
  echo "ok: $(basename "$1")" >> "$META"
}
sa_out() {  # $1 = sql file, $2 = output file (sep 0x1F, no headers, trailing spaces trimmed)
  # No -y: sqlcmd rejects -h with -y 0, and -W with -y. No output column is (max), so default widths fit.
  # Bounded like the cleanup steps (CLEAN_TIMEOUT s; exit 124/137 on timeout): a hung export
  # must not hold the run, and the cleanup that stops the capture, forever.
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 5 "$CLEAN_TIMEOUT" $DOCKER exec -i -e SQLCMDPASSWORD "$CID" \
    $SQLCMD -S localhost -U sa -C -b -x -h -1 -W -s "$SEPC" -i /dev/stdin < "$1" > "$2" 2>"$2.err"
}
SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 2 30 $DOCKER exec -e SQLCMDPASSWORD "$CID" $SQLCMD -S localhost -U sa -C -h -1 -W \
  -Q "SET NOCOUNT ON; SELECT CONCAT('version: ', CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(128)), ' ', CAST(SERVERPROPERTY('ProductLevel') AS nvarchar(128)), ' ', CAST(SERVERPROPERTY('ProductUpdateLevel') AS nvarchar(128)), ', ', (SELECT cpu_count FROM sys.dm_os_sys_info), ' CPUs visible')" \
  2>/dev/null | tee -a "$META"

as_sa "$ROOT/lab/seed-demo.sql"
as_sa "$ROOT/sql/grant-reader.sql"
as_sa "$ROOT/lab/workload.sql"
XE_ON=1   # before the attempt: a start that fails half way must still be stopped
as_sa "$HERE/xe-start.sql"

# Background workload as sa (not captured: the XE filter is login hc_reader).
# Each pass appends ok/fail to workload.log; any failure invalidates the measurement.
# Each pass runs as a child the loop waits for, so the loop's TERM trap can kill and reap
# the running docker exec client at once. Its sessions carry the workstation name
# hc-workload, so the driver can check in sys.dm_exec_sessions that none is left.
WLOG="$OUT/workload.log"
# The TERM trap kills every job in the loop's job table, not only "$c": a job is in the
# table from the moment it is forked, so a TERM between the fork and c=$! still kills it.
# TERM first (sudo relays TERM to docker; it cannot relay KILL), then KILL after 8 s for
# anything left, so the trap's final wait cannot hang. 8 s > the 5 s kill-after of the
# client's timeout: on TERM, timeout KILLs a client that ignores TERM after 5 s, so it
# must not itself be KILLed first (that would orphan the client). The in-container
# session is checked separately below.
# The final wait names its pids: with no arguments, bash 5.3.9 can loop forever in a trap
# on a child it already reaped ("wait: pid N is not a child of this shell").
( trap - EXIT INT
  c=""
  wl_term() {
    local j k
    j="$(jobs -pr)"; [ -n "$j" ] && kill -TERM $j 2>/dev/null
    for k in $(seq 1 80); do [ -z "$(jobs -pr)" ] && break; sleep 0.1; done
    j="$(jobs -pr)"; [ -n "$j" ] && kill -KILL $j 2>/dev/null
    [ -n "$j" ] && wait $j 2>/dev/null
    exit 0
  }
  trap wl_term TERM
  while true; do
    SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 5 "$STEP_TIMEOUT" $DOCKER exec -i -e SQLCMDPASSWORD "$CID" \
      $SQLCMD -S localhost -U sa -C -b -H hc-workload -i /dev/stdin < "$HERE/workload-loop.sql" >/dev/null 2>&1 &
    c=$!
    if wait "$c"; then
      echo ok >> "$WLOG"
    else
      echo fail >> "$WLOG"; sleep 1
    fi
    c=""
  done ) &
WL_PID=$!
note "background workload: lab/load/workload-loop.sql in a loop (pid $WL_PID)"
sleep "$PAUSE"

export SQLCMDPASSWORD="$HC_PW"
for n in $(seq 1 "$RUNS"); do
  # Background + wait, so INT/TERM reach the trap at once instead of after the run.
  # setsid: the collector leads its own process group, so cleanup can TERM/KILL the whole
  # group, its docker exec / sqlcmd child included. A background job of this
  # non-interactive shell never leads a group, so setsid does not fork: the collector's
  # pid ($!) is its group id. COL_PREV/COL_LAUNCH let cleanup find that group even if a
  # signal lands before COL_PID=$! runs.
  COL_PREV="${!:-none}"; COL_LAUNCH=1
  ( cd "$ROOT" && exec setsid "$PY" lab/load/measure_collector.py --run "$n" --out "$OUT/calls-$n.json" \
      --server localhost --user hc_reader --trust-cert --sqlcmd "$SQLCMD" --docker "$CID" \
      --docker-cmd "$DOCKER" ) > "$OUT/run-$n.out" 2>"$OUT/run-$n.err" &
  COL_PID=$!
  wait "$COL_PID"; rc=$?
  stop_group "$COL_PID"   # a child the collector left behind (it exited or crashed) ends too
  COL_PID=""; COL_LAUNCH=0
  cat "$OUT/run-$n.out" >> "$OUT/runs.log"
  [ "$rc" = 0 ] || FAIL+=("collector run $n exit $rc")
  sleep "$PAUSE"
done
unset SQLCMDPASSWORD
stop_workload
wl_ok=$(grep -c '^ok$' "$WLOG" 2>/dev/null); wl_fail=$(grep -c '^fail$' "$WLOG" 2>/dev/null)
# Killing the host-side client does not by itself end the SQL in the container: wait
# (bounded) until no hc-workload session is left, and count it a failure otherwise.
# Bounded by an elapsed-time deadline AND a per-call timeout (sqlcmd has no query timeout),
# so a hung poll can neither overrun WL_WAIT by more than one call nor delay INT/TERM.
# A poll that times out or fails gives no number, so it can never read as 0 left.
wl_left=""
wl_end=$((SECONDS + WL_WAIT))
while :; do
  wl_left="$(SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" timeout -k 2 5 $DOCKER exec -e SQLCMDPASSWORD "$CID" \
    $SQLCMD -S localhost -U sa -C -b -h -1 -W \
    -Q "SET NOCOUNT ON; SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE host_name = N'hc-workload'" \
    2>/dev/null)" || wl_left=""
  wl_left="$(printf '%s' "$wl_left" | tr -d '[:space:]')"
  case "$wl_left" in ''|*[!0-9]*) wl_left="";; esac
  [ "$wl_left" = 0 ] && break
  [ "$SECONDS" -ge "$wl_end" ] && break
  sleep 1
done
note "background workload stopped: ${wl_ok:-0} ok, ${wl_fail:-0} failed passes, ${wl_left:-unknown} sessions left"
[ "${wl_ok:-0}" -gt 0 ] || FAIL+=("background workload never completed a pass")
[ "${wl_fail:-0}" = 0 ] || FAIL+=("background workload failed ${wl_fail} passes")
[ "$wl_left" = 0 ] || FAIL+=("background workload sessions still open after ${WL_WAIT} s: ${wl_left:-unknown}")

sleep "$PAUSE"   # let the last events dispatch (MAX_DISPATCH_LATENCY = 1 s)
if xe_stop; then XE_ON=0; echo "ok: xe-stop.sql" >> "$META"; else FAIL+=("xe-stop.sql failed"); fi
sa_out "$HERE/xe-export.sql" "$OUT/xe-raw.txt" || FAIL+=("xe export exit $?")

shopt -s nullglob
CALLS=("$OUT"/calls-*.json)
shopt -u nullglob
if [ "${#CALLS[@]}" = 0 ]; then
  note "RESULT: INCOMPLETE (no calls files written; ${FAIL[*]:-no driver failure recorded}) - not usable as evidence"
  exit 4
fi
# tempdb pass (lab/load/tempdb_pass.py): replays the collector's (check, db) pairs as sa
# under EXECUTE AS LOGIN = 'hc_reader' and reads the session's tempdb page counters.
# Those batches look like hc_reader to the capture filter, so it runs only once the
# capture is stopped (XE_ON=0) and exported. Any failure leaves no tempdb.json, and
# aggregate.py --strict then reports the pass missing (exit 4).
TDB=()
if [ "$XE_ON" = 0 ]; then
  if ( cd "$ROOT" && exec "$PY" lab/load/tempdb_pass.py script --calls "${CALLS[@]}" \
         --sql "$OUT/tempdb-pass.sql" --plan "$OUT/tempdb-plan.json" ) 2>"$OUT/tempdb-script.err"; then
    if sa_out "$OUT/tempdb-pass.sql" "$OUT/tempdb-raw.txt"; then
      if ( cd "$ROOT" && exec "$PY" lab/load/tempdb_pass.py parse --plan "$OUT/tempdb-plan.json" \
             --raw "$OUT/tempdb-raw.txt" --out "$OUT/tempdb.json" ) 2>"$OUT/tempdb-parse.err"; then
        TDB=(--tempdb "$OUT/tempdb.json"); echo "ok: tempdb pass" >> "$META"
      else FAIL+=("tempdb parse exit $?"); fi
    else FAIL+=("tempdb pass exit $?"); fi
  else FAIL+=("tempdb script exit $?"); fi
else
  FAIL+=("tempdb pass skipped: capture not stopped")
fi
FARGS=(); for f in "${FAIL[@]}"; do FARGS+=(--harness-failure "$f"); done
( cd "$ROOT" && exec "$PY" lab/load/aggregate.py --strict --expect-runs "$RUNS" --calls "${CALLS[@]}" \
    --xe "$OUT/xe-raw.txt" "${TDB[@]}" "${FARGS[@]}" --csv "$OUT/per-check.csv" --summary "$OUT/SUMMARY.md" --meta "$META" )
arc=$?
if [ "$arc" = 0 ] && [ "${#FAIL[@]}" = 0 ]; then
  note "RESULT: done ($OUT/per-check.csv, $OUT/SUMMARY.md)"; exit 0
fi
note "RESULT: INCOMPLETE (aggregate exit $arc; reasons in $OUT/SUMMARY.md) - not usable as evidence"
exit 4
