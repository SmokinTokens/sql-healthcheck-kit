#!/usr/bin/env bash
# LAB ONLY: start a throwaway SQL Server 2022 container, seed the DemoShop demo
# database with planted defects, create the least-privilege login, replay a
# workload, then run the health check as that login.
#
# Passwords are random, live in this process's environment, and are never passed
# as command-line values. The container keeps MSSQL_SA_PASSWORD in its own config
# (visible to docker inspect) until you remove it. ACCEPT_EULA=Y below accepts the
# Microsoft SQL Server Developer Edition licence on your behalf.
#
# Usage: bash lab/run-lab.sh [CONTAINER_NAME] [OUT_DIR]
#   DOCKER="sudo -n --preserve-env=MSSQL_SA_PASSWORD,SQLCMDPASSWORD,HC_PW docker" bash lab/run-lab.sh
# Clean up: docker rm -f <CONTAINER_NAME>
set -euo pipefail
NAME="${1:-sqlhc-lab}"
OUT="${2:-lab-out}"
DOCKER="${DOCKER:-docker}"
IMAGE="${IMAGE:-mcr.microsoft.com/mssql/server:2022-latest}"
SQLCMD=/opt/mssql-tools18/bin/sqlcmd
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"

# Fail before Docker on reused output. Bind only this trusted, exclusive run.
cd "$ROOT"
[[ ! -e "$OUT" ]] || { echo "FAIL: output already exists"; exit 1; }
mkdir "$OUT-proof"
python3 -m sqlhc.lab_proofs snapshot "$OUT-proof/sources.json"
PASSED_ASSERTIONS=()

randpw() { python3 -c 'import secrets; print("Lab-" + secrets.token_urlsafe(18) + "9a!")'; }
export MSSQL_SA_PASSWORD="$(randpw)"
export HC_PW="$(randpw)"

# --pull=never: use only an image already on this host; never pull during a lab run.
$DOCKER run -d --pull=never --name "$NAME" -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD "$IMAGE" >/dev/null
echo "started $NAME; waiting for SQL Server"
for _ in $(seq 1 60); do
  if SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -e SQLCMDPASSWORD "$NAME" \
       $SQLCMD -S localhost -U sa -C -Q "SELECT 1" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

as_sa() {  # $1 = sql file; fed on stdin, output withheld (failed batches can echo values)
  if ! SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD -e HC_PW "$NAME" \
       $SQLCMD -S localhost -U sa -C -b -i /dev/stdin < "$1" >/dev/null 2>&1; then
    echo "FAILED: $(basename "$1") (output withheld)"; exit 1
  fi
  echo "ok: $(basename "$1")"
}
as_sa "$HERE/seed-demo.sql"
as_sa "$HERE/seed-tlog.sql"
as_sa "$HERE/seed-qs.sql"
as_sa "$HERE/seed-certs.sql"
as_sa "$HERE/seed-stats.sql"
as_sa "$HERE/seed-owner.sql"
as_sa "$HERE/seed-alerts.sql"
as_sa "$HERE/seed-tempdb.sql"
as_sa "$HERE/seed-dbstate.sql"
as_sa "$HERE/seed-public.sql"
as_sa "$HERE/seed-linked.sql"
as_sa "$HERE/seed-growth.sql"
as_sa "$HERE/seed-proxies.sql"

as_sa "$HERE/seed-contained.sql"
as_sa "$HERE/seed-dtrace.sql"
as_sa "$HERE/seed-xdbchain.sql"
as_sa "$HERE/seed-durability.sql"
as_sa "$HERE/seed-versioning.sql"
as_sa "$HERE/seed-asyncstats.sql"
as_sa "$HERE/seed-autostats.sql"
as_sa "$HERE/seed-startup.sql"
# seed-workers runs RECONFIGURE, which clears the plan cache, so it runs before seed-plancache.
as_sa "$HERE/seed-workers.sql"
# seed-dbmailxps runs RECONFIGURE too, so it also runs before seed-plancache.
as_sa "$HERE/seed-dbmailxps.sql"
# seed-fillfactor runs RECONFIGURE too, so it also runs before seed-plancache.
as_sa "$HERE/seed-fillfactor.sql"
# seed-tuning runs RECONFIGURE too, so it also runs before seed-plancache.
as_sa "$HERE/seed-tuning.sql"
# seed-bpt runs RECONFIGURE too, so it also runs before seed-plancache.
as_sa "$HERE/seed-bpt.sql"
# seed-minmem runs RECONFIGURE too, so it also runs before seed-plancache.
as_sa "$HERE/seed-minmem.sql"
# seed-useropts runs RECONFIGURE too, so it also runs before seed-plancache. It sets only remote
# query timeout 0: SQL Server refuses user options other than 0 while contained databases exist
# (Msg 12830; seed-contained planted ContainPartial), so user options stays 0 as a control.
as_sa "$HERE/seed-useropts.sql"
# seed-datelang runs RECONFIGURE too, so it also runs before seed-plancache. It sets the default
# language before sql/grant-reader.sql creates hc_reader, so hc_reader gets British English
# (dmy dates, English messages); sa keeps us_english.
as_sa "$HERE/seed-datelang.sql"
# seed-loginacc runs RECONFIGURE too, so it also runs before seed-plancache. It sets remote login
# timeout 0 and access check cache bucket count 256 and quota 1024 (the lab never logs in to a
# linked server, so no outgoing login can wait).
as_sa "$HERE/seed-loginacc.sql"
# seed-mediarepl runs RECONFIGURE too, so it also runs before seed-plancache. It sets media retention
# 7 and max text repl size -1. Every lab BACKUP ... WITH INIT (seed-demo, seed-tlog, seed-certs) runs
# before it, and no later step writes a backup, so the retention never stops a lab backup.
as_sa "$HERE/seed-mediarepl.sql"
# seed-adr runs RECONFIGURE too, so it also runs before seed-plancache, and before seed-numaph (no
# RECONFIGURE may follow seed-numaph). It sets ADR Cleaner Thread Count 2 and ADR Preallocation Factor 8.
as_sa "$HERE/seed-adr.sql"
# seed-polyexport runs RECONFIGURE too, so it also runs before seed-plancache, and before seed-numaph
# (no RECONFIGURE may follow seed-numaph). It sets allow polybase export 1 and leaves hadoop
# connectivity (absent or 0) as the control.
as_sa "$HERE/seed-polyexport.sql"
# seed-enclaveors runs RECONFIGURE too, so it also runs before seed-plancache, before seed-tempbackup
# (its static tempdb change stays pending either way) and before seed-numaph (no RECONFIGURE may follow
# seed-numaph). It sets openrowset auto_create_statistics 0 and leaves column encryption enclave type
# (absent on Linux, or 0) as the control.
as_sa "$HERE/seed-enclaveors.sql"
# Configure static tempdb metadata 1 pending restart; leave backup algorithm at baseline 0 or 1.
# No restart and no algorithm change. Run before seed-numaph and seed-plancache.
as_sa "$HERE/seed-tempbackup.sql"
# seed-numaph runs RECONFIGURE too, so it also runs before seed-plancache. It sets PH timeout 120
# (dynamic, in use) and then turns automatic soft-NUMA off (static: 1 configured, the default 0 stays
# in use because the lab never restarts). No later step runs RECONFIGURE.
as_sa "$HERE/seed-numaph.sql"
as_sa "$HERE/seed-plancache.sql"
as_sa "$HERE/seed-triggers.sql"
# seed-cdc runs AFTER seed-triggers: sys.sp_cdc_enable_db creates the Microsoft server trigger
# tr_MScdc_db_ddl_event, which would trip seed-triggers' fresh-container guard (Msg 50080).
# seed-cdc then checks that the server holds exactly the three lab triggers plus that one.
as_sa "$HERE/seed-cdc.sql"
as_sa "$ROOT/sql/grant-reader.sql"
as_sa "$HERE/workload.sql"

cd "$ROOT"

# Proof 1: the tool refuses a powerful login (sa) before running any check.
if SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" python3 -m sqlhc --server localhost --user sa --trust-cert \
     --sqlcmd "$SQLCMD" --docker "$NAME" --docker-cmd "$DOCKER" --out "$OUT-sa" 2>"$OUT-sa.err"; then
  echo "FAIL: tool ran as sa"; exit 1
fi
grep -q "refusing to run" "$OUT-sa.err" && echo "proof: tool refused sa login" || { echo "FAIL: sa not refused"; exit 1; }
rm -f "$OUT-sa.err"

# Proof 2: the reader login itself is read-only (server enforces it, not just our guard).
export SQLCMDPASSWORD="$HC_PW"
for q in "UPDATE DemoShop.dbo.Orders SET Status = 9 WHERE OrderID = 1" \
         "SELECT TOP 1 Email FROM DemoShop.dbo.Customers" \
         "EXEC sp_configure 'show advanced options', 1; RECONFIGURE" \
         "CREATE TABLE DemoShop.dbo.hc_probe (i int)"; do
  if echo "$q" | $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" $SQLCMD -S localhost -U hc_reader -C -b -i /dev/stdin >/dev/null 2>&1; then
    echo "FAIL: hc_reader was allowed: $q"; exit 1
  fi
  echo "proof: DENIED for hc_reader: ${q%% *} ..."
done

# S46 baseline: collect as the guarded reader before creating any server audit.
# Keep this separate from OUT so the normal sample/report contains the seeded state.
python3 -m sqlhc --server localhost --user hc_reader --trust-cert \
  --sqlcmd "$SQLCMD" --docker "$NAME" --docker-cmd "$DOCKER" --out "$OUT-no-audits"
python3 "$HERE/assert-audits.py" "$OUT-no-audits/results.json" baseline
as_sa "$HERE/seed-audits.sql"

# S61 / proof 38: read, as sa and independent of S61, every database's change data capture and
# replication flags as
# 'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_cdc_enabled>|<is_published>|<is_merge_published>|<is_distributor>|<log_reuse_wait_desc>;'
# (a NULL number read as -1, a NULL log_reuse_wait_desc as -). log_reuse_wait_desc is recorded at each
# checkpoint and can change on its own, so sa reads it just before (CDCFLAGS_PRE) and just after
# (CDCFLAGS) the reader's run, and assert-cdc.py refuses to judge (exit 4) if the two reads differ.
cdc_read() {
  local v
  v=$(echo "SET NOCOUNT ON; SELECT CONCAT('DB|', CAST(database_id AS varchar(11)), '|', name COLLATE DATABASE_DEFAULT, '|', CAST(COALESCE(CAST(state AS int), -1) AS varchar(11)), '|', CASE WHEN source_database_id IS NULL THEN '0' ELSE '1' END, '|', CAST(COALESCE(CAST(is_cdc_enabled AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(is_published AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(is_merge_published AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(is_distributor AS int), -1) AS varchar(11)), '|', COALESCE(log_reuse_wait_desc COLLATE DATABASE_DEFAULT, '-'), ';') FROM sys.databases ORDER BY database_id;" |
    SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
    $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || v=""
  case "$v" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read change data capture and replication flags as sa" >&2; return 1;; esac
  printf '%s' "$v"
}
CDCFLAGS_PRE=$(cdc_read) || exit 1
python3 -m sqlhc --server localhost --user hc_reader --trust-cert \
  --sqlcmd "$SQLCMD" --docker "$NAME" --docker-cmd "$DOCKER" --out "$OUT"

# S46 now requires explicit rows []; metadata/runtime status does not prove persisted events.
python3 "$HERE/assert-audits.py" "$OUT/results.json" seeded
PASSED_ASSERTIONS+=("lab/assert-audits.py")

# Proof 3: the reader login can read both corruption sources (S22, S23).
python3 "$HERE/assert-integrity.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-integrity.py")

# Proof 4: the reader login finds the planted orphaned user and guest CONNECT (D07, D08).
python3 "$HERE/assert-security.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-security.py")

# Log the REAL LogSprawl VLF count (read as sa, independent of D09) before proof 5, so a
# seed shortfall can be told apart from a D09 query fault.
VLFS=$(echo "SET NOCOUNT ON; SELECT COUNT(*) FROM sys.dm_db_log_info(DB_ID('LogSprawl'));" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || VLFS=""
case "$VLFS" in ''|*[!0-9]*) echo "FAIL: could not read the LogSprawl VLF count as sa"; exit 1;; esac
echo "ok: LogSprawl VLF count (sa, sys.dm_db_log_info) = $VLFS"

# Proof 5: the reader login can read the transaction-log sources (D09 VLFs, D10 reuse wait).
python3 "$HERE/assert-tlog.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-tlog.py")

# Proof 6: the reader login judged the planted backups (S26, S27): plain, CHECKSUM, copy-only.
python3 "$HERE/assert-backup-quality.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-backup-quality.py")

# Proof 7: the reader login read Query Store state (D11): QsReadOnly listed, DemoShop not.
python3 "$HERE/assert-qs.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-qs.py")

# Proof 8: the reader login judged the planted certificates (S29): TDE key never exported,
# backup certificate expiring in 10 days; exported and unused certificates are not listed.
python3 "$HERE/assert-certs.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-certs.py")

# Proof 9: the reader login ran D12 (statistics): StatsOff AUTO_UPDATE_STATISTICS OFF listed,
# DemoShop (ON) not listed; the count of statistics it could not read is printed.
python3 "$HERE/assert-stats.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-stats.py")

# Read, as sa and independent of S33, who owns OwnerGone after seed-owner.sql detached it,
# dropped its owner login and attached it again: NOLOGIN (no login has the owner SID) or
# SA (the attach made sa the owner). Anything else fails here, before proof 10.
GONE=$(echo "SET NOCOUNT ON; SELECT CASE WHEN SUSER_SNAME(owner_sid) IS NULL THEN 'NOLOGIN' WHEN owner_sid = 0x01 THEN 'SA' ELSE 'OTHER' END FROM sys.databases WHERE name = N'OwnerGone';" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || GONE=""
case "$GONE" in NOLOGIN|SA) ;; *) echo "FAIL: could not read the OwnerGone owner state as sa"; exit 1;; esac
echo "ok: OwnerGone owner after attach (sa, sys.databases) = $GONE"

# Proof 10: the reader login ran S33 (database owner): OwnerLogin (enabled non-sa owner)
# listed, and OwnerGone as 'owner has no login' when sa saw NOLOGIN; the disabled-owner,
# snapshot and sa-owned controls are not listed.
python3 "$HERE/assert-owner.py" "$OUT/results.json" "$GONE"
PASSED_ASSERTIONS+=("lab/assert-owner.py")

# Proof 11: the reader login ran S32 (Agent alerts) against the alerts seed-alerts.sql planted.
# This container is SQL Server on Linux, where Agent alerts are not supported, so S32 lists
# all ten conditions with that reason; the enabled-alert counts prove the msdb reads.
python3 "$HERE/assert-alerts.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-alerts.py")

# Read, as sa and independent of S35, the server's ProductVersion and its own date
# (YYYYMMDD, server clock, as S35 uses). S35 needs no seed: its only input is the version.
VER=$(echo "SET NOCOUNT ON; SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)) + '|' + CONVERT(char(8), GETDATE(), 112);" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || VER=""
case "$VER" in ''|*[!0-9.\|]*) echo "FAIL: could not read ProductVersion and date as sa"; exit 1;; esac
echo "ok: ProductVersion|date (sa, SERVERPROPERTY/GETDATE) = $VER"

# Proof 12: the reader login ran S35 (support dates) and its result is exactly what the date
# table predicts for sa's version and date (normally no row: the lab image is supported).
python3 "$HERE/assert-version.py" "$OUT/results.json" "$VER"
PASSED_ASSERTIONS+=("lab/assert-version.py")

# Read, as sa and independent of S36, how many sys.dm_server_services rows belong to this
# engine process and that row's instant_file_initialization_enabled ('<rows>|<Y|N|NULL>').
# S36 needs no seed: IFI is a service setting a lab seed cannot change.
IFI=$(echo "SET NOCOUNT ON; SELECT CAST(COUNT(*) AS varchar(3)) + '|' + CASE WHEN MAX(instant_file_initialization_enabled) IS NULL THEN 'NULL' ELSE CAST(MAX(instant_file_initialization_enabled) AS varchar(1)) END FROM sys.dm_server_services WHERE process_id = CAST(SERVERPROPERTY('ProcessID') AS int);" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || IFI=""
case "$IFI" in ''|*[!0-9NULY\|]*) echo "FAIL: could not read the engine service IFI value as sa"; exit 1;; esac
echo "ok: engine rows|IFI (sa, sys.dm_server_services) = $IFI"

# Proof 13: the reader login ran S36 (instant file initialization) and its result is exactly
# what sa's own read of the engine service row predicts.
python3 "$HERE/assert-ifi.py" "$OUT/results.json" "$IFI"
PASSED_ASSERTIONS+=("lab/assert-ifi.py")

# Read, as sa and independent of S37, the major version, MAXDOP in use and configured, and
# the online schedulers of each usable NUMA node ('<major>|<in use>|<configured>|<n1,n2,...>').
# S37 needs no seed: MAXDOP and the CPU layout belong to the server; the lab does not change them.
MAXDOP=$(echo "SET NOCOUNT ON; SELECT CAST(CAST(SERVERPROPERTY('ProductMajorVersion') AS int) AS varchar(3)) + '|' + (SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'max degree of parallelism') + '|' + STUFF((SELECT ',' + CAST(online_scheduler_count AS varchar(11)) FROM sys.dm_os_nodes WHERE node_state_desc NOT LIKE '%DAC%' AND node_state_desc NOT LIKE 'OFFLINE%' AND online_scheduler_count > 0 ORDER BY node_id FOR XML PATH('')), 1, 1, '');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || MAXDOP=""
case "$MAXDOP" in ''|*[!0-9,\|]*) echo "FAIL: could not read MAXDOP and the NUMA layout as sa"; exit 1;; esac
echo "ok: major|MAXDOP|schedulers per node (sa, sys.configurations/sys.dm_os_nodes) = $MAXDOP"

# Proof 14: the reader login ran S37 (MAXDOP vs CPU and NUMA layout) and its result is
# exactly what Microsoft's table predicts for sa's own read of the setting and layout.
python3 "$HERE/assert-maxdop.py" "$OUT/results.json" "$MAXDOP"
PASSED_ASSERTIONS+=("lab/assert-maxdop.py")

# Read, as sa and independent of S38, every tempdb data file in file_id order as
# '<name>:<size pages>:<growth>:<is_percent_growth>:<max_size>' joined by ';'.
# seed-tempdb.sql added lab_s38_pct (24 MB, 10% growth) before the reader's run.
TEMPDB=$(echo "SET NOCOUNT ON; SELECT STRING_AGG(CONCAT(name, ':', size, ':', growth, ':', CAST(is_percent_growth AS int), ':', max_size), ';') WITHIN GROUP (ORDER BY file_id) FROM tempdb.sys.database_files WHERE type = 0;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || TEMPDB=""
case "$TEMPDB" in ''|*[!A-Za-z0-9_:\;-]*) echo "FAIL: could not read the tempdb data files as sa"; exit 1;; esac
echo "ok: tempdb data files name:size:growth:pct:max (sa, tempdb.sys.database_files) = $TEMPDB"

# Proof 15: the reader login ran S38 (tempdb file size and growth) and listed every tempdb
# data file exactly as sa's own read predicts, with the seeded percent-growth file.
python3 "$HERE/assert-tempdb.py" "$OUT/results.json" "$TEMPDB"
PASSED_ASSERTIONS+=("lab/assert-tempdb.py")

# Read, as sa and independent of S39, the memory model, max server memory in use, physical
# memory in MB and the engine edition ('<model>|<max MB>|<physical MB>|<edition>').
# S39 needs no seed: the memory model belongs to the service; the lab does not change it.
LPIM=$(echo "SET NOCOUNT ON; SELECT COALESCE(CAST(sql_memory_model_desc AS varchar(60)), 'NULL') + '|' + COALESCE((SELECT CAST(CAST(value_in_use AS bigint) AS varchar(20)) FROM sys.configurations WHERE name = 'max server memory (MB)'), 'NULL') + '|' + CAST(physical_memory_kb / 1024 AS varchar(20)) + '|' + COALESCE(CAST(CAST(SERVERPROPERTY('EngineEdition') AS int) AS varchar(3)), 'NULL') FROM sys.dm_os_sys_info;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || LPIM=""
case "$LPIM" in ''|*[!A-Z0-9_\|]*) echo "FAIL: could not read the memory model and max server memory as sa"; exit 1;; esac
echo "ok: model|max server memory MB|physical MB|edition (sa, sys.dm_os_sys_info/sys.configurations) = $LPIM"

# Proof 16: the reader login ran S39 (lock pages in memory) and its result is exactly what
# sa's own read of the memory model, max server memory and engine edition predicts.
python3 "$HERE/assert-lpim.py" "$OUT/results.json" "$LPIM"
PASSED_ASSERTIONS+=("lab/assert-lpim.py")

# Read, as sa and independent of S40, cost threshold for parallelism in use and configured,
# MAXDOP in use, the visible online schedulers and the engine edition
# ('<ctfp>|<ctfp configured>|<maxdop>|<schedulers>|<edition>').
# S40 needs no seed: the cost threshold belongs to the server; the lab does not change it.
CTFP=$(echo "SET NOCOUNT ON; SELECT COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'cost threshold for parallelism'), 'NULL|NULL') + '|' + COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'max degree of parallelism'), 'NULL') + '|' + CAST((SELECT COUNT(*) FROM sys.dm_os_schedulers WHERE status = 'VISIBLE ONLINE') AS varchar(11)) + '|' + COALESCE(CAST(CAST(SERVERPROPERTY('EngineEdition') AS int) AS varchar(3)), 'NULL');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || CTFP=""
case "$CTFP" in ''|*[!0-9NUL\|]*) echo "FAIL: could not read the cost threshold, MAXDOP and schedulers as sa"; exit 1;; esac
echo "ok: ctfp|ctfp configured|maxdop|schedulers|edition (sa, sys.configurations/sys.dm_os_schedulers) = $CTFP"

# Proof 17: the reader login ran S40 (cost threshold for parallelism) and its result is exactly
# what sa's own read of the setting, MAXDOP, schedulers and engine edition predicts.
python3 "$HERE/assert-ctfp.py" "$OUT/results.json" "$CTFP"
PASSED_ASSERTIONS+=("lab/assert-ctfp.py")

# Proof 18: the reader login ran S41 (database state): StateSingle listed as ONLINE but
# SINGLE_USER, StateRestricted listed as ONLINE but RESTRICTED_USER (the reader's run still
# completed and never opened it), StateOffline listed as OFFLINE (or, if sys.databases hides
# that OFFLINE row from the reader, counted by the single fail-closed not-visible row),
# StateOnline not listed.
# seed-dbstate.sql already proved as sa that no other database is non-ONLINE or non-MULTI_USER.
python3 "$HERE/assert-dbstate.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-dbstate.py")

# Proof 19: the reader login ran S42 (server permissions on public): exactly the planted
# GRANT VIEW SERVER STATE TO public is listed; the default VIEW ANY DATABASE and endpoint
# CONNECT grants are not. seed-public.sql already proved as sa that nothing else is granted.
python3 "$HERE/assert-public.py" "$OUT/results.json"
PASSED_ASSERTIONS+=("lab/assert-public.py")

# Read, as sa and independent of S43, the server_id of the planted LabLinkFixed linked server.
LINKID=$(echo "SET NOCOUNT ON; SELECT COALESCE((SELECT CAST(server_id AS varchar(11)) FROM sys.servers WHERE name = N'LabLinkFixed'), 'NULL');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || LINKID=""
case "$LINKID" in ''|*[!0-9]*) echo "FAIL: could not read the LabLinkFixed server_id as sa"; exit 1;; esac
echo "ok: LabLinkFixed server_id (sa, sys.servers) = $LINKID"

# Proof 20: the reader login ran S43 (linked server login mappings): exactly the planted
# LabLinkFixed catch-all mapping to lab_link_remote is listed; the self-credential
# (LabLinkSelf) and per-login (LabLinkPerLogin) controls are not. seed-linked.sql already
# proved as sa that no other catch-all fixed mapping exists.
python3 "$HERE/assert-linked.py" "$OUT/results.json" "$LINKID"
PASSED_ASSERTIONS+=("lab/assert-linked.py")

# Read, as sa and independent of S44/S45, the planted triggers' object_id and dates
# ('object_id|create_date|modify_date', style 120). Only CR/LF are stripped: the dates hold a space.
trig_sa() {
  echo "SET NOCOUNT ON; SELECT COALESCE((SELECT CAST(object_id AS varchar(11)) + '|' + CONVERT(varchar(19), create_date, 120) + '|' + CONVERT(varchar(19), modify_date, 120) FROM sys.server_triggers WHERE name = N'$1'), 'NULL');" |
    SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
    $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n'
}
LOGONSA=$(trig_sa lab_logon_allow) || LOGONSA=""
DDLSA=$(trig_sa lab_ddl_createdb) || DDLSA=""
CDCTRIGSA=$(trig_sa tr_MScdc_db_ddl_event) || CDCTRIGSA=""
case "$LOGONSA" in ''|NULL|*[!0-9:\ \|-]*) echo "FAIL: could not read lab_logon_allow as sa"; exit 1;; esac
case "$DDLSA" in ''|NULL|*[!0-9:\ \|-]*) echo "FAIL: could not read lab_ddl_createdb as sa"; exit 1;; esac
case "$CDCTRIGSA" in ''|NULL|*[!0-9:\ \|-]*) echo "FAIL: could not read tr_MScdc_db_ddl_event as sa"; exit 1;; esac
echo "ok: lab_logon_allow (sa, sys.server_triggers) = $LOGONSA"
echo "ok: lab_ddl_createdb (sa, sys.server_triggers) = $DDLSA"
echo "ok: tr_MScdc_db_ddl_event (sa, sys.server_triggers) = $CDCTRIGSA"

# Proof 21: the reader login ran S44 (enabled logon triggers) and S45 (enabled server DDL
# triggers): S44 lists exactly lab_logon_allow; S45 exactly lab_ddl_createdb and the Microsoft
# trigger tr_MScdc_db_ddl_event that seed-cdc.sql's sys.sp_cdc_enable_db created (ALTER_DATABASE,
# DROP_DATABASE); the disabled lab_logon_disabled is listed by neither. Every sa and hc_reader
# login after seed-triggers.sql also passed through the enabled no-op logon trigger.
# seed-triggers.sql proved as sa that no other server trigger existed before it, and seed-cdc.sql
# that CDC added only tr_MScdc_db_ddl_event.
python3 "$HERE/assert-triggers.py" "$OUT/results.json" "$LOGONSA" "$DDLSA" "$CDCTRIGSA"
PASSED_ASSERTIONS+=("lab/assert-triggers.py")

# Read, as sa and independent of S48, every data and log file outside tempdb as
# '<db>|<file>|<type>|<size pages>|<max_size>|<growth>|<is_percent_growth>;'.
# seed-growth.sql planted GrowthSmall (three files S48 should list, six controls).
# One row per file (each ends in ';'), not STRING_AGG, which caps non-max text at 8000 bytes.
GROWTH=$(echo "SET NOCOUNT ON; SELECT CONCAT(DB_NAME(database_id), '|', name, '|', type, '|', size, '|', max_size, '|', growth, '|', CAST(is_percent_growth AS int), ';') FROM sys.master_files WHERE database_id <> 2 AND type IN (0, 1) ORDER BY database_id, file_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || GROWTH=""
case "$GROWTH" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read the data and log files as sa"; exit 1;; esac
echo "ok: data/log files outside tempdb (sa, sys.master_files): $(printf '%s' "$GROWTH" | tr -cd ';' | wc -c) file(s)"

# Proof 22: the reader login ran S48 (small fixed autogrowth on large files) and listed exactly
# the files sa's read predicts: GrowthSmall's 1 MB data, 63 MB data and 1 MB log files, and none
# of its 64 MB, 10%, 1023 MB, at-max data, at-max log or growth-0 controls.
python3 "$HERE/assert-growth.py" "$OUT/results.json" "$GROWTH"
PASSED_ASSERTIONS+=("lab/assert-growth.py")

# Read, as sa and independent of S49, 'proxy_id|user_sid|role_sid': the planted LabProxyCmd
# proxy_id, SUSER_SID('lab_s49_user') and lab_s49_role's msdb sid (CONVERT style 1, '0x...').
PROXYSA=$(echo "SET NOCOUNT ON; SELECT COALESCE((SELECT CAST(proxy_id AS varchar(11)) FROM msdb.dbo.sysproxies WHERE name = N'LabProxyCmd'), 'NULL') + '|' + COALESCE(CONVERT(varchar(200), SUSER_SID(N'lab_s49_user'), 1), 'NULL') + '|' + COALESCE((SELECT CONVERT(varchar(200), sid, 1) FROM msdb.sys.database_principals WHERE name = N'lab_s49_role' AND type = 'R'), 'NULL');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || PROXYSA=""
case "$PROXYSA" in ''|*NULL*|*[!0-9A-Fx\|]*) echo "FAIL: could not read the LabProxyCmd proxy_id and grantee sids as sa"; exit 1;; esac
echo "ok: LabProxyCmd proxy_id|lab_s49_user sid|lab_s49_role sid (sa) = $PROXYSA"

# Proof 23: the reader login ran S49 (Agent proxies for OS subsystems granted to non-sysadmins)
# with only its column-level msdb grants: exactly LabProxyCmd's grants to lab_s49_user (login)
# and lab_s49_role (msdb role) are listed, with the Linux note; its sysadmin role grant,
# LabProxyNoGrant, the disabled LabProxyOff and the Snapshot-only LabProxySnap are not.
# (No sa grant: SQL Server refuses to grant a proxy to a sysadmin member.)
# seed-proxies.sql already proved as sa that no other proxy, subsystem or grantee row exists.
python3 "$HERE/assert-proxies.py" "$OUT/results.json" "$PROXYSA"
PASSED_ASSERTIONS+=("lab/assert-proxies.py")

# Read, as sa and independent of S50, the contained database authentication option and every
# database's containment as 'CDA|<value_in_use>|<value>;' then 'DB|<name>|<containment>|<desc>;'.
# seed-contained.sql turned the option on and planted ContainPartial (PARTIAL) and ContainNone (NONE).
CONTAINED=$(echo "SET NOCOUNT ON; SELECT CONCAT('CDA|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'contained database authentication'), 'NULL|NULL'), ';'); SELECT CONCAT('DB|', name COLLATE DATABASE_DEFAULT, '|', containment, '|', containment_desc COLLATE DATABASE_DEFAULT, ';') FROM sys.databases ORDER BY database_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || CONTAINED=""
case "$CONTAINED" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read containment settings as sa"; exit 1;; esac
echo "ok: contained database authentication and containment (sa, sys.configurations/sys.databases): $(printf '%s' "$CONTAINED" | cut -d';' -f1); $(printf '%s' "$CONTAINED" | tr -cd ';' | wc -c) item(s)"

# Proof 24: the reader login ran S50 (contained database authentication) and listed exactly the
# items sa's read predicts: the server option (on) and ContainPartial (PARTIAL), not the
# ContainNone control.
python3 "$HERE/assert-contained.py" "$OUT/results.json" "$CONTAINED"
PASSED_ASSERTIONS+=("lab/assert-contained.py")

# Read, as sa and independent of S51, the default trace option as 'DT|<value_in_use>|<value>;'.
# seed-dtrace.sql turned it off (0 in use and configured).
DTRACE=$(echo "SET NOCOUNT ON; SELECT CONCAT('DT|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'default trace enabled'), 'NULL|NULL'), ';');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || DTRACE=""
case "$DTRACE" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read default trace enabled as sa"; exit 1;; esac
echo "ok: default trace enabled (sa, sys.configurations): $DTRACE"

# Proof 25: the reader login ran S51 (default trace turned off) and listed exactly the one row
# sa's read predicts: default trace enabled 0 in use and configured.
python3 "$HERE/assert-dtrace.py" "$OUT/results.json" "$DTRACE"
PASSED_ASSERTIONS+=("lab/assert-dtrace.py")

# Read, as sa and independent of S52, the cross db ownership chaining option and every
# database's chaining setting as 'XDB|<value_in_use>|<value>;' then
# 'DB|<database_id>|<name>|<is_db_chaining_on>;'. seed-xdbchain.sql left the option at 0 and
# planted ChainOn (DB_CHAINING ON) and ChainOff (OFF).
XDBCHAIN=$(echo "SET NOCOUNT ON; SELECT CONCAT('XDB|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'cross db ownership chaining'), 'NULL|NULL'), ';'); SELECT CONCAT('DB|', CAST(database_id AS varchar(11)), '|', name COLLATE DATABASE_DEFAULT, '|', CAST(CAST(is_db_chaining_on AS int) AS varchar(11)), ';') FROM sys.databases ORDER BY database_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || XDBCHAIN=""
case "$XDBCHAIN" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read cross db ownership chaining as sa"; exit 1;; esac
echo "ok: cross db ownership chaining and DB_CHAINING (sa, sys.configurations/sys.databases): $(printf '%s' "$XDBCHAIN" | cut -d';' -f1); $(printf '%s' "$XDBCHAIN" | tr -cd ';' | wc -c) item(s)"

# Proof 26: the reader login ran S52 (cross-database ownership chaining) and listed exactly the
# items sa's read predicts: ChainOn, not the ChainOff control, master, tempdb, msdb or the
# server option (left at 0).
python3 "$HERE/assert-xdbchain.py" "$OUT/results.json" "$XDBCHAIN"
PASSED_ASSERTIONS+=("lab/assert-xdbchain.py")

# Read, as sa and independent of S53, the scan for startup procs option and every startup
# procedure in master as 'SS|<value_in_use>|<value>;' then
# 'P|<schema>|<name>|<object_id>|<type_desc>|<create_date>|<modify_date>;' (dates in style 120).
# seed-startup.sql marked lab_s53_startup and left the control lab_s53_plain unmarked. Only
# CR/LF are stripped: the dates hold a space.
STARTUP=$(echo "SET NOCOUNT ON; SELECT CONCAT('SS|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'scan for startup procs'), 'NULL|NULL'), ';'); SELECT CONCAT('P|', s.name COLLATE DATABASE_DEFAULT, '|', p.name COLLATE DATABASE_DEFAULT, '|', CAST(p.object_id AS varchar(11)), '|', p.type_desc COLLATE DATABASE_DEFAULT, '|', CONVERT(varchar(19), p.create_date, 120), '|', CONVERT(varchar(19), p.modify_date, 120), ';') FROM master.sys.procedures p JOIN master.sys.schemas s ON s.schema_id = p.schema_id WHERE p.is_auto_executed = 1 ORDER BY s.name, p.name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || STARTUP=""
case "$STARTUP" in ''|*[!A-Za-z0-9_:\ \|\;-]*) echo "FAIL: could not read startup procedures as sa"; exit 1;; esac
echo "ok: scan for startup procs and startup procedures in master (sa, sys.configurations/master.sys.procedures): $(printf '%s' "$STARTUP" | cut -d';' -f1); $(printf '%s' "$STARTUP" | tr -cd ';' | wc -c) item(s)"

# Proof 27: the reader login ran S53 (startup procedures in master) and listed exactly the rows
# sa's read predicts: lab_s53_startup, every column compared, and not the unmarked
# lab_s53_plain control. seed-startup.sql already proved as sa that no other startup procedure
# exists. The lab never restarts, so the planted no-op procedure never runs.
python3 "$HERE/assert-startup.py" "$OUT/results.json" "$STARTUP"
PASSED_ASSERTIONS+=("lab/assert-startup.py")

# Read S54's own SQL with only its threshold line set to 0 (assert-plancache.py prints it), once
# as sa and once as hc_reader, one row each as '<in use>|<configured>|<single ad hoc MB>|
# <total MB>|<pct>|<plans>|<note>' (S54 counts Adhoc plans only). seed-plancache.sql cached 5,000
# distinct single-use ad hoc batches with optimize for ad hoc workloads at 0. Only CR/LF are
# stripped: the note holds spaces.
S54ZERO=$(python3 "$HERE/assert-plancache.py" --print-zero-sql) || { echo "FAIL: could not build the S54 zero-threshold SQL"; exit 1; }
PLANCACHE_SA=$(printf '%s\n' "$S54ZERO" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -s '|' -i /dev/stdin 2>/dev/null | tr -d '\r\n') || PLANCACHE_SA=""
PLANCACHE_RD=$(printf '%s\n' "$S54ZERO" |
  SQLCMDPASSWORD="$HC_PW" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U hc_reader -C -b -h -1 -W -s '|' -i /dev/stdin 2>/dev/null | tr -d '\r\n') || PLANCACHE_RD=""
for v in "$PLANCACHE_SA" "$PLANCACHE_RD"; do
  case "$v" in ''|*[!A-Za-z0-9.\ ,\;\|-]*) echo "FAIL: could not read the plan cache numbers (sa and hc_reader)"; exit 1;; esac
done
echo "ok: plan cache with S54 thresholds at 0 (sa): $(printf '%s' "$PLANCACHE_SA" | cut -d'|' -f1-6)"

# Proof 28: the reader login ran S54 (single-use plan cache) and its result is exactly what the
# shipped 512 MB / 25% thresholds predict from sa's numbers (a lab cache is far smaller, so no
# row), and with the thresholds at 0 the reader saw the same cache as sa, planted plans counted.
python3 "$HERE/assert-plancache.py" "$OUT/results.json" "$PLANCACHE_SA" "$PLANCACHE_RD"
PASSED_ASSERTIONS+=("lab/assert-plancache.py")

# Read, as sa and independent of S55, the backup checksum default option as
# 'BC|<value_in_use>|<value>;'. S55 needs no seed: the option belongs to the server, the lab never
# changes it, and a fresh container keeps the default 0 (off).
BCDEFAULT=$(echo "SET NOCOUNT ON; SELECT CONCAT('BC|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) FROM sys.configurations WHERE name = 'backup checksum default'), 'NULL|NULL'), ';');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || BCDEFAULT=""
case "$BCDEFAULT" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read backup checksum default as sa"; exit 1;; esac
echo "ok: backup checksum default (sa, sys.configurations): $BCDEFAULT"

# Proof 29: the reader login ran S55 (backup checksum default) and listed exactly the rows sa's
# read predicts: the one 'off' row on a fresh container (0 in use and configured).
python3 "$HERE/assert-bcdefault.py" "$OUT/results.json" "$BCDEFAULT"
PASSED_ASSERTIONS+=("lab/assert-bcdefault.py")

# Read, as sa and independent of S56, every S56 option in sys.configurations as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name). seed-workers.sql configured
# max worker threads 512 and left priority boost, lightweight pooling and the affinity masks at 0.
# Only CR/LF are stripped: option names hold spaces.
LEGACYOPTS=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS int) AS varchar(11)), '|', CAST(CAST(value AS int) AS varchar(11)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('priority boost', 'lightweight pooling', 'max worker threads', 'affinity mask', 'affinity I/O mask', 'affinity64 mask', 'affinity64 I/O mask') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || LEGACYOPTS=""
case "$LEGACYOPTS" in ''|*[!A-Za-z0-9/\ \|\;-]*) echo "FAIL: could not read the S56 engine options as sa"; exit 1;; esac
echo "ok: S56 engine options (sa, sys.configurations): $(printf '%s' "$LEGACYOPTS" | tr -cd ';' | wc -c) option(s); $(printf '%s' "$LEGACYOPTS" | tr ';' '\n' | grep '^O|max worker threads|')"

# Proof 30: the reader login ran S56 (risky legacy engine settings) and listed exactly the rows
# sa's read predicts, every column compared: the planted max worker threads row, and none of the
# controls left at 0 (priority boost, lightweight pooling, affinity masks).
python3 "$HERE/assert-legacyopts.py" "$OUT/results.json" "$LEGACYOPTS"
PASSED_ASSERTIONS+=("lab/assert-legacyopts.py")

# Read, as sa and independent of S57, every S57 option in sys.configurations as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name). seed-dbmailxps.sql turned
# Database Mail XPs on and left external scripts enabled and polybase enabled off; remote access
# stays as the container has it. Only CR/LF are stripped: option names hold spaces.
SURFACE2=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS int) AS varchar(11)), '|', CAST(CAST(value AS int) AS varchar(11)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('external scripts enabled', 'Database Mail XPs', 'remote access', 'polybase enabled') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || SURFACE2=""
case "$SURFACE2" in ''|*[!A-Za-z0-9\ \|\;-]*) echo "FAIL: could not read the S57 surface-area options as sa"; exit 1;; esac
echo "ok: S57 surface-area options (sa, sys.configurations): $(printf '%s' "$SURFACE2" | tr -cd ';' | wc -c) option(s); $(printf '%s' "$SURFACE2" | tr ';' '\n' | grep -E '^O\|(Database Mail XPs|remote access)\|' | tr '\n' ' ')"

# Proof 31: the reader login ran S57 (more surface-area options) and listed exactly the rows
# sa's read predicts, every column compared: the planted Database Mail XPs row, remote access as
# the container has it (default 1), and none of the controls left off (external scripts, PolyBase).
python3 "$HERE/assert-surface2.py" "$OUT/results.json" "$SURFACE2"
PASSED_ASSERTIONS+=("lab/assert-surface2.py")

# Read, as sa and independent of S58, the fill factor option as
# 'FF|<value_in_use>|<value>|<is_dynamic>;'. seed-fillfactor.sql configured 90; the option is
# static and the lab never restarts, so the default 0 stays in use.
FILLFACTOR=$(echo "SET NOCOUNT ON; SELECT CONCAT('FF|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) + '|' + CAST(CAST(is_dynamic AS int) AS varchar(1)) FROM sys.configurations WHERE name = 'fill factor (%)'), 'NULL|NULL|NULL'), ';');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || FILLFACTOR=""
case "$FILLFACTOR" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read fill factor as sa"; exit 1;; esac
echo "ok: fill factor (sa, sys.configurations): $FILLFACTOR"

# Proof 32: the reader login ran S58 (server default fill factor) and listed exactly the rows sa's
# read predicts, every column compared: the one row with 0 in use and 90 configured, waiting for a
# service restart (static option).
python3 "$HERE/assert-fillfactor.py" "$OUT/results.json" "$FILLFACTOR"
PASSED_ASSERTIONS+=("lab/assert-fillfactor.py")

# Read, as sa and independent of S59, every database's delayed durability and target recovery
# time as 'DB|<database_id>|<name>|<state>|<is_snapshot>|<delayed_durability>|<target_recovery_time>;'
# (NULL read as -1). seed-durability.sql planted DurForced (FORCED), DurAllowed (ALLOWED),
# LegacyCkpt (target 0) and the DurControl control (defaults).
DURABILITY=$(echo "SET NOCOUNT ON; SELECT CONCAT('DB|', CAST(database_id AS varchar(11)), '|', name COLLATE DATABASE_DEFAULT, '|', CAST(COALESCE(CAST(state AS int), -1) AS varchar(11)), '|', CASE WHEN source_database_id IS NULL THEN '0' ELSE '1' END, '|', CAST(COALESCE(delayed_durability, -1) AS varchar(11)), '|', CAST(COALESCE(target_recovery_time_in_seconds, -1) AS varchar(11)), ';') FROM sys.databases ORDER BY database_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || DURABILITY=""
case "$DURABILITY" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read delayed durability and target recovery time as sa"; exit 1;; esac
echo "ok: delayed durability and target recovery time (sa, sys.databases): $(printf '%s' "$DURABILITY" | tr -cd ';' | wc -c) database(s)"

# Proof 33: the reader login ran S59 (delayed durability and legacy checkpoints) and listed exactly
# the rows sa's read predicts, every column compared: DurForced (FORCED, medium), DurAllowed
# (ALLOWED, low) and LegacyCkpt (target recovery time 0, low); not the DurControl control or the
# system databases.
python3 "$HERE/assert-durability.py" "$OUT/results.json" "$DURABILITY"
PASSED_ASSERTIONS+=("lab/assert-durability.py")

# Read, as sa and independent of S60, every database's parameterization and row versioning
# settings as 'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_parameterization_forced>|<snapshot_isolation_state>|<is_read_committed_snapshot_on>;'
# (NULL read as -1). seed-versioning.sql planted ParamForced (FORCED), SnapAllow (ALLOW_SNAPSHOT_ISOLATION
# ON), RcsiOn (READ_COMMITTED_SNAPSHOT ON) and the VerControl control (defaults).
VERSIONING=$(echo "SET NOCOUNT ON; SELECT CONCAT('DB|', CAST(database_id AS varchar(11)), '|', name COLLATE DATABASE_DEFAULT, '|', CAST(COALESCE(CAST(state AS int), -1) AS varchar(11)), '|', CASE WHEN source_database_id IS NULL THEN '0' ELSE '1' END, '|', CAST(COALESCE(CAST(is_parameterization_forced AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(snapshot_isolation_state AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(is_read_committed_snapshot_on AS int), -1) AS varchar(11)), ';') FROM sys.databases ORDER BY database_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || VERSIONING=""
case "$VERSIONING" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read parameterization and row versioning settings as sa"; exit 1;; esac
echo "ok: parameterization and row versioning (sa, sys.databases): $(printf '%s' "$VERSIONING" | tr -cd ';' | wc -c) database(s)"

# Proof 34: the reader login ran S60 (forced parameterization and row versioning) and listed exactly
# the rows sa's read predicts, every column compared: ParamForced (parameterization FORCED),
# SnapAllow (allow snapshot isolation ON) and RcsiOn (read committed snapshot ON); not the
# VerControl control or the system databases.
python3 "$HERE/assert-versioning.py" "$OUT/results.json" "$VERSIONING"
PASSED_ASSERTIONS+=("lab/assert-versioning.py")

# Read, as sa and independent of S62, every database's statistics update settings as
# 'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_auto_update_stats_async_on>|<is_auto_update_stats_on>;'
# (NULL read as -1). seed-asyncstats.sql planted StatsAsync (ASYNC ON), AsyncNoEff
# (AUTO_UPDATE_STATISTICS OFF, ASYNC ON) and the AsyncControl control (async OFF).
ASYNCSTATS=$(echo "SET NOCOUNT ON; SELECT CONCAT('DB|', CAST(database_id AS varchar(11)), '|', name COLLATE DATABASE_DEFAULT, '|', CAST(COALESCE(CAST(state AS int), -1) AS varchar(11)), '|', CASE WHEN source_database_id IS NULL THEN '0' ELSE '1' END, '|', CAST(COALESCE(CAST(is_auto_update_stats_async_on AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(is_auto_update_stats_on AS int), -1) AS varchar(11)), ';') FROM sys.databases ORDER BY database_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || ASYNCSTATS=""
case "$ASYNCSTATS" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read statistics update settings as sa"; exit 1;; esac
echo "ok: statistics update settings (sa, sys.databases): $(printf '%s' "$ASYNCSTATS" | tr -cd ';' | wc -c) database(s)"

# Proof 35: the reader login ran S62 (asynchronous statistics update) and listed exactly the rows
# sa's read predicts, every column compared: StatsAsync (async statistics ON) and AsyncNoEff (async
# statistics ON (no effect)) only; not the AsyncControl control, other lab databases (the option is
# OFF by default) or the system databases.
python3 "$HERE/assert-asyncstats.py" "$OUT/results.json" "$ASYNCSTATS"
PASSED_ASSERTIONS+=("lab/assert-asyncstats.py")

# Read, as sa and independent of S63, every database's auto create statistics and recursive triggers
# settings as 'DB|<database_id>|<name>|<state>|<is_snapshot>|<is_auto_create_stats_on>|<is_recursive_triggers_on>;'
# (NULL read as -1). seed-autostats.sql planted NoAutoCreate (AUTO_CREATE_STATISTICS OFF), RecTrig
# (RECURSIVE_TRIGGERS ON) and the AcsControl control (defaults).
AUTOSTATS=$(echo "SET NOCOUNT ON; SELECT CONCAT('DB|', CAST(database_id AS varchar(11)), '|', name COLLATE DATABASE_DEFAULT, '|', CAST(COALESCE(CAST(state AS int), -1) AS varchar(11)), '|', CASE WHEN source_database_id IS NULL THEN '0' ELSE '1' END, '|', CAST(COALESCE(CAST(is_auto_create_stats_on AS int), -1) AS varchar(11)), '|', CAST(COALESCE(CAST(is_recursive_triggers_on AS int), -1) AS varchar(11)), ';') FROM sys.databases ORDER BY database_id;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || AUTOSTATS=""
case "$AUTOSTATS" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read auto create statistics and recursive triggers settings as sa"; exit 1;; esac
echo "ok: auto create statistics and recursive triggers settings (sa, sys.databases): $(printf '%s' "$AUTOSTATS" | tr -cd ';' | wc -c) database(s)"

# Proof 36: the reader login ran S63 (auto create statistics OFF, recursive triggers ON) and listed
# exactly the rows sa's read predicts, every column compared: NoAutoCreate (auto create statistics
# OFF) and RecTrig (recursive triggers ON) only; not the AcsControl control, other lab databases
# (both settings are at their defaults) or the system databases.
python3 "$HERE/assert-autostats.py" "$OUT/results.json" "$AUTOSTATS"
PASSED_ASSERTIONS+=("lab/assert-autostats.py")

# Read, as sa and independent of S64, every S64 option in sys.configurations as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name). seed-tuning.sql set network
# packet size 8192 and configured user connections 500 (static: 0 stays in use until a restart),
# and left query governor cost limit, query wait, min memory per query and index create memory at
# their defaults. Only CR/LF are stripped: option names hold spaces.
TUNING=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS int) AS varchar(11)), '|', CAST(CAST(value AS int) AS varchar(11)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('network packet size (B)', 'query governor cost limit', 'query wait (s)', 'min memory per query (KB)', 'index create memory (KB)', 'user connections') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || TUNING=""
case "$TUNING" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read the S64 tuning options as sa"; exit 1;; esac
echo "ok: S64 tuning options (sa, sys.configurations): $(printf '%s' "$TUNING" | tr -cd ';' | wc -c) option(s); $(printf '%s' "$TUNING" | tr ';' '\n' | grep -E '^O\|(network packet size \(B\)|user connections)\|' | tr '\n' ' ')"

# Proof 37: the reader login ran S64 (server tuning options away from their defaults) and listed
# exactly the rows sa's read predicts, every column compared: the planted network packet size row
# (8192 in use), the planted user connections row (500 configured, 0 in use until a restart), and
# none of the controls left at their defaults (query governor, query wait, min memory per query,
# index create memory).
python3 "$HERE/assert-tuning.py" "$OUT/results.json" "$TUNING"
PASSED_ASSERTIONS+=("lab/assert-tuning.py")

# Read, as sa and independent of S65, the blocked process threshold option as
# 'BPT|<value_in_use>|<value>|<is_dynamic>;'. seed-bpt.sql set it to 3 (dynamic, so in use).
BPT=$(echo "SET NOCOUNT ON; SELECT CONCAT('BPT|', COALESCE((SELECT CAST(CAST(value_in_use AS int) AS varchar(11)) + '|' + CAST(CAST(value AS int) AS varchar(11)) + '|' + CAST(CAST(is_dynamic AS int) AS varchar(1)) FROM sys.configurations WHERE name = 'blocked process threshold (s)'), 'NULL|NULL|NULL'), ';');" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '[:space:]') || BPT=""
case "$BPT" in ''|*[!A-Za-z0-9_\|\;-]*) echo "FAIL: could not read blocked process threshold as sa"; exit 1;; esac
echo "ok: blocked process threshold (sa, sys.configurations): $BPT"

# Proof 39: the reader login ran S65 (blocked process threshold) and listed exactly the rows sa's
# read predicts, every column compared: the one row with 3 seconds in use and configured, concern
# medium (under 5 seconds).
python3 "$HERE/assert-bpt.py" "$OUT/results.json" "$BPT"
PASSED_ASSERTIONS+=("lab/assert-bpt.py")

# Read, as sa and independent of S66, the three S66 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name). seed-minmem.sql set min server
# memory 512 and cursor threshold 1000 (dynamic, so in use) and left max server memory at the default.
MINMEM=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('min server memory (MB)', 'max server memory (MB)', 'cursor threshold') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || MINMEM=""
case "$MINMEM" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read min server memory, max server memory and cursor threshold as sa"; exit 1;; esac
echo "ok: S66 options (sa, sys.configurations): $MINMEM"

# Proof 40: the reader login ran S66 (min server memory, cursor threshold) and listed exactly the
# rows sa's read predicts, every column compared: the planted min server memory row (512 in use and
# configured, low, far below max server memory) and the planted cursor threshold row (1000, low).
python3 "$HERE/assert-minmem.py" "$OUT/results.json" "$MINMEM"
PASSED_ASSERTIONS+=("lab/assert-minmem.py")

# Read, as sa and independent of S67, both S67 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name). seed-useropts.sql set remote
# query timeout 0 (dynamic, so in use) and left user options at 0 (contained databases exist).
USEROPTS=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('user options', 'remote query timeout (s)') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || USEROPTS=""
case "$USEROPTS" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read user options and remote query timeout as sa"; exit 1;; esac
echo "ok: S67 options (sa, sys.configurations): $USEROPTS"

# Proof 41: the reader login ran S67 (user options, remote query timeout) and listed exactly the
# rows sa's read predicts, every column compared: the planted remote query timeout row (0, low) and
# no user options row (0, the control; the user options branch is proven offline only).
python3 "$HERE/assert-useropts.py" "$OUT/results.json" "$USEROPTS"
PASSED_ASSERTIONS+=("lab/assert-useropts.py")

# Read, as sa and independent of S68, the two S68 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name), then the sys.syslanguages row of
# each default language langid in use or configured as 'L|<langid>|<alias>|<dateformat>|<datefirst>;'.
# seed-datelang.sql set default language 23 (British English) and two digit year cutoff 2030 (dynamic).
DATELANG=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS int) AS varchar(11)), '|', CAST(CAST(value AS int) AS varchar(11)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('default language', 'two digit year cutoff') ORDER BY name; SELECT CONCAT('L|', CAST(langid AS varchar(11)), '|', alias COLLATE DATABASE_DEFAULT, '|', dateformat COLLATE DATABASE_DEFAULT, '|', CAST(datefirst AS varchar(11)), ';') FROM sys.syslanguages WHERE langid IN (SELECT CAST(value_in_use AS int) FROM sys.configurations WHERE name = 'default language' UNION SELECT CAST(value AS int) FROM sys.configurations WHERE name = 'default language') ORDER BY langid;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || DATELANG=""
case "$DATELANG" in ''|*[!A-Za-z0-9\ \|\;-]*) echo "FAIL: could not read default language, two digit year cutoff and languages as sa"; exit 1;; esac
echo "ok: S68 options (sa, sys.configurations, sys.syslanguages): $DATELANG"

# Proof 42: the reader login ran S68 (default language, two digit year cutoff) and listed exactly the
# rows sa's read predicts, every column compared: the planted default language row (23, British
# English, in use and configured) and the planted two digit year cutoff row (2030 in use and configured).
python3 "$HERE/assert-datelang.py" "$OUT/results.json" "$DATELANG"
PASSED_ASSERTIONS+=("lab/assert-datelang.py")

# Read, as sa and independent of S69, the three S69 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' (ordered by name). seed-loginacc.sql
# set remote login timeout 0 and access check cache bucket count 256 and quota 1024 (all dynamic, so in
# use). The assert takes each option's valid range from that row's own minimum and maximum.
LOGINACC=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), '|', CAST(CAST(minimum AS bigint) AS varchar(20)), '|', CAST(CAST(maximum AS bigint) AS varchar(20)), ';') FROM sys.configurations WHERE name IN ('remote login timeout (s)', 'access check cache bucket count', 'access check cache quota') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || LOGINACC=""
case "$LOGINACC" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read remote login timeout and access check cache options as sa"; exit 1;; esac
echo "ok: S69 options (sa, sys.configurations): $LOGINACC"

# Proof 43: the reader login ran S69 (remote login timeout, access check cache bucket count and
# quota) and listed exactly the rows sa's read predicts, every column compared: the planted rows
# (bucket count 256, quota 1024, remote login timeout 0, all in use and configured).
python3 "$HERE/assert-loginacc.py" "$OUT/results.json" "$LOGINACC"
PASSED_ASSERTIONS+=("lab/assert-loginacc.py")

# Read, as sa and independent of S70, the two S70 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' (ordered by name). seed-mediarepl.sql set max text
# repl size -1 and media retention 7 (both dynamic, so in use).
MEDIAREPL=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), ';') FROM sys.configurations WHERE name IN ('max text repl size (B)', 'media retention') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || MEDIAREPL=""
case "$MEDIAREPL" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read max text repl size and media retention as sa"; exit 1;; esac
echo "ok: S70 options (sa, sys.configurations): $MEDIAREPL"

# Proof 44: the reader login ran S70 (max text repl size, media retention) and listed exactly the rows
# sa's read predicts, every column compared: the planted rows (max text repl size -1, media retention
# 7, both in use and configured).
python3 "$HERE/assert-mediarepl.py" "$OUT/results.json" "$MEDIAREPL"
PASSED_ASSERTIONS+=("lab/assert-mediarepl.py")

# Read, as sa and independent of S71, the two S71 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' (ordered by name). seed-numaph.sql
# set PH timeout 120 (dynamic, so in use) and automatic soft-NUMA disabled 1 (static, so pending: the
# default 0 stays in use). The assert takes each option's valid range from that row's own minimum and
# maximum.
NUMAPH=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), '|', CAST(CAST(minimum AS bigint) AS varchar(20)), '|', CAST(CAST(maximum AS bigint) AS varchar(20)), ';') FROM sys.configurations WHERE name IN ('automatic soft-NUMA disabled', 'PH timeout (s)') ORDER BY name;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || NUMAPH=""
case "$NUMAPH" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read automatic soft-NUMA disabled and PH timeout as sa"; exit 1;; esac
echo "ok: S71 options (sa, sys.configurations): $NUMAPH"

# Proof 45: the reader login ran S71 (automatic soft-NUMA disabled, PH timeout) and listed exactly the
# rows sa's read predicts, every column compared: the planted rows (automatic soft-NUMA disabled 1
# configured with 0 in use, waiting for a service restart; PH timeout 120 in use and configured).
python3 "$HERE/assert-numaph.py" "$OUT/results.json" "$NUMAPH"
PASSED_ASSERTIONS+=("lab/assert-numaph.py")

# Read, as sa and independent of S72, the two S72 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' (ordered by name), then the count of
# databases with accelerated database recovery on as 'A|<count>;'. seed-adr.sql configured ADR Cleaner
# Thread Count 2 and ADR Preallocation Factor 8. The assert takes each option's valid range from that row's
# own minimum and maximum.
ADRREAD=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), '|', CAST(CAST(minimum AS bigint) AS varchar(20)), '|', CAST(CAST(maximum AS bigint) AS varchar(20)), ';') FROM sys.configurations WHERE name IN ('ADR Cleaner Thread Count', 'ADR Preallocation Factor') ORDER BY name; SELECT CONCAT('A|', CAST(COUNT(*) AS varchar(20)), ';') FROM sys.databases WHERE is_accelerated_database_recovery_on = 1;" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || ADRREAD=""
case "$ADRREAD" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read ADR Cleaner Thread Count, ADR Preallocation Factor and the ADR database count as sa"; exit 1;; esac
echo "ok: S72 options and ADR database count (sa, sys.configurations, sys.databases): $ADRREAD"

# Proof 46: the reader login ran S72 (ADR Cleaner Thread Count, ADR Preallocation Factor) and listed
# exactly the rows sa's read predicts, every column compared: the planted rows (cleaner threads 2,
# preallocation factor 8) with sa's ADR database count.
python3 "$HERE/assert-adr.py" "$OUT/results.json" "$ADRREAD"
PASSED_ASSERTIONS+=("lab/assert-adr.py")

# Read, as sa and independent of S73, the two S73 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' (ordered by name; hadoop connectivity
# may be absent on this build), then the end marker 'E;'. seed-polyexport.sql configured allow polybase
# export 1. The assert takes each option's valid range from that row's own minimum and maximum.
POLYREAD=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), '|', CAST(CAST(minimum AS bigint) AS varchar(20)), '|', CAST(CAST(maximum AS bigint) AS varchar(20)), ';') FROM sys.configurations WHERE name IN ('allow polybase export', 'hadoop connectivity') ORDER BY name; SELECT 'E;';" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || POLYREAD=""
case "$POLYREAD" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read allow polybase export and hadoop connectivity as sa"; exit 1;; esac
echo "ok: S73 options (sa, sys.configurations): $POLYREAD"

# Proof 47: the reader login ran S73 (allow polybase export, hadoop connectivity) and listed exactly the
# rows sa's read predicts, every column compared: the planted allow polybase export row; hadoop
# connectivity (absent or 0) is not listed.
python3 "$HERE/assert-polyexport.py" "$OUT/results.json" "$POLYREAD"
PASSED_ASSERTIONS+=("lab/assert-polyexport.py")

# Read the two S74 options independently as sa, retaining each row's actual range and is_dynamic.
TEMPBACKREAD=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(64)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), '|', CAST(CAST(minimum AS bigint) AS varchar(20)), '|', CAST(CAST(maximum AS bigint) AS varchar(20)), ';') FROM sys.configurations WHERE name IN ('tempdb metadata memory-optimized', 'backup compression algorithm') ORDER BY name; SELECT 'E;';" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || TEMPBACKREAD=""
case "$TEMPBACKREAD" in ''|*[!A-Za-z0-9\(\)\ \|\;-]*) echo "FAIL: could not read S74 options as sa"; exit 1;; esac
echo "ok: S74 options (sa, sys.configurations): $TEMPBACKREAD"
# Proof 48: require actual tempdb 1 configured, 0 in use, static; backup algorithm unchanged baseline
# 0 or 1. Compare every column. Nonbaseline algorithm and algorithm pending branches stay offline only.
python3 "$HERE/assert-tempbackup.py" "$OUT/results.json" "$TEMPBACKREAD"
PASSED_ASSERTIONS+=("lab/assert-tempbackup.py")

# Read, as sa and independent of S75, the two S75 options as
# 'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' (ordered by name; column encryption
# enclave type is Windows only, so it may be absent here), then the end marker 'E;'. seed-enclaveors.sql
# configured openrowset auto_create_statistics 0. The option name holds '_', so this read's allowed
# characters add '_' to the usual set.
ENCLAVEORSREAD=$(echo "SET NOCOUNT ON; SELECT CONCAT('O|', CAST(name AS nvarchar(35)) COLLATE DATABASE_DEFAULT, '|', CAST(CAST(value_in_use AS bigint) AS varchar(20)), '|', CAST(CAST(value AS bigint) AS varchar(20)), '|', CAST(CAST(is_dynamic AS int) AS varchar(1)), '|', CAST(CAST(minimum AS bigint) AS varchar(20)), '|', CAST(CAST(maximum AS bigint) AS varchar(20)), ';') FROM sys.configurations WHERE name IN ('column encryption enclave type', 'openrowset auto_create_statistics') ORDER BY name; SELECT 'E;';" |
  SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
  $SQLCMD -S localhost -U sa -C -b -h -1 -W -i /dev/stdin 2>/dev/null | tr -d '\r\n') || ENCLAVEORSREAD=""
case "$ENCLAVEORSREAD" in ''|*[!A-Za-z0-9_\(\)\ \|\;-]*) echo "FAIL: could not read column encryption enclave type and openrowset auto_create_statistics as sa"; exit 1;; esac
echo "ok: S75 options (sa, sys.configurations): $ENCLAVEORSREAD"

# Proof 49: the reader login ran S75 (column encryption enclave type, openrowset auto_create_statistics)
# and listed exactly the rows sa's read predicts, every column compared: the planted openrowset
# auto_create_statistics row; column encryption enclave type (absent or 0) is not listed.
python3 "$HERE/assert-enclaveors.py" "$OUT/results.json" "$ENCLAVEORSREAD"
PASSED_ASSERTIONS+=("lab/assert-enclaveors.py")

# seed-cdc.sql planted CdcOn (sys.sp_cdc_enable_db) and the CdcControl control (defaults).
CDCFLAGS=$(cdc_read) || exit 1
echo "ok: change data capture and replication flags (sa, sys.databases, before and after the reader's run): $(printf '%s' "$CDCFLAGS" | tr -cd ';' | wc -c) database(s)"

# Proof 38: the reader login ran S61 (change data capture and replication markers) and listed
# exactly the rows sa's read predicts, every column compared: CdcOn (change data capture, with its
# log_reuse_wait); not the CdcControl control or the system databases. Exit 4 = sa's two reads
# differ (a checkpoint moved log_reuse_wait_desc): inconclusive, not evidence; rerun the lab.
python3 "$HERE/assert-cdc.py" "$OUT/results.json" "$CDCFLAGS_PRE" "$CDCFLAGS"
PASSED_ASSERTIONS+=("lab/assert-cdc.py")

# All dedicated assertions returned zero; retain raw collection byte-for-byte.
# This separate artifact is not the redacted/synthetic docs sample.
python3 -m sqlhc.lab_proofs finalize "$OUT-proof/sources.json" \
  "$OUT/results.json" "$OUT-proof/raw-bound-results.json" "${PASSED_ASSERTIONS[@]}"
