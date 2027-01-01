# Checks

Every check the kit runs. The first tables list them by severity. Checks with more to say (what is read, the
limits, the fix and how it was tested) have their own section below, in ID order.

Back to the [README](../README.md). See also a [sample report](sample.md), and
[what to check first](inherited-sql-server.md) on a server that you took over, and
[what to check before you leave SQL Server 2017](sql-server-2017-end-of-support.md).

Missing settings do not by themselves prove that the login needs more rights. A missing or invalid
`sys.configurations` row stays not judged. S74 and S76 recognize one measured case only: SQL Server
Express 17.0.4025.3 (`EngineEdition` 4). When its `tempdb metadata memory-optimized` or
`common criteria compliance enabled` row is absent, the error says **not in this edition**. The other
option is still assessed when its row is valid. Missing rows on other builds or editions, unknown
server properties, duplicate rows and invalid values stay unknown. This does not measure feature use,
backup compression in actual backups, audit delivery or compliance. The edition-specific branches have
synthetic offline tests and ran once on that Express build ([what was tested](windows.md#what-was-tested)).

S59 names each database whose durability or recovery-target settings are NULL or invalid. If NULL
settings occur with `AUTO_CLOSE` on, it explains that this is consistent with a database closed by
`AUTO_CLOSE`, rather than blaming the login. It does not measure closure itself or open the database to
force settings to load. Other NULL causes and missing database coverage stay unknown. Valid findings
remain next to the error; no incomplete check becomes clean or fixed in a comparison.

Microsoft Learn: [edition features](https://learn.microsoft.com/en-us/sql/sql-server/editions-and-components-of-sql-server-2025?view=sql-server-ver17),
[`EngineEdition` and version properties](https://learn.microsoft.com/en-us/sql/t-sql/functions/serverproperty-transact-sql?view=sql-server-ver17),
and [`sys.databases` NULL values with `AUTO_CLOSE`](https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-databases-transact-sql?view=sql-server-ver17).

## High

| ID | Check | Severity | Details |
|---|---|---|---|
| S02 | Databases without a full backup in 7 days | high | - |
| S03 | FULL recovery databases without a log backup in 24 h | high | - |
| S04 | AUTO_SHRINK, AUTO_CLOSE, PAGE_VERIFY not CHECKSUM, TRUSTWORTHY | high | - |
| S22 | Suspect pages (823/824 errors, bad checksum, torn page) in `msdb.dbo.suspect_pages` | high | [S22](#s22-s23) |

## Medium

| ID | Check | Severity | Details |
|---|---|---|---|
| S05 | Old compatibility level | medium | - |
| S07 | Instance settings left at defaults (max memory, cost threshold, ...) | medium | - |
| S08 | Non-system sysadmin members | medium | - |
| S09 | SQL logins with password policy off | medium | - |
| S13 | Top missing-index requests | medium | - |
| S21 | Slow file I/O: average read or write latency >= 20 ms since startup (files with >= 1000 I/Os) | medium | [S21](#s21) |
| S23 | `DBCC CHECKDB` overdue or unverifiable (7 days) | medium | [S23](#s22-s23) |
| S24 | SQL Agent jobs with a failed run in the last 7 days (top 20) | medium | [S24](#s24-s25) |
| S47 | SQL Server Agent service not reported `Running`, or not set to start automatically (EngineEdition 2 and 3; not judged when the Agent row is missing) | medium | [S47](#s47) |
| S26 | Last full backup taken without CHECKSUM, flagged damaged, or only copy-only fulls on record | medium | [S26](#s26-s27) |
| S29 | Certificates protecting TDE or encrypted backups: private key export not recorded, or (backup encryption) expired or expiring within 30 days | medium | [S29](#s29) |
| S31 | Volumes holding data or log files with under 15% free space (one reading, top 20) | medium | [S31](#s31) |
| S32 | No enabled, unfiltered SQL Agent alert that notifies an enabled operator for severity 19-25 or errors 823/824/825 | medium | [S32](#s32) |
| S34 | Surface-area features on, or configured on and waiting for `RECONFIGURE`: `xp_cmdshell`, `Ole Automation Procedures`, `Ad Hoc Distributed Queries`, `clr enabled` with `clr strict security` off, `remote admin connections` | medium | [S34](#s34) |
| S35 | SQL Server version past Microsoft mainstream or extended support (fixed date table, no network) | medium | [S35](#s35) |
| S41 | Databases not `ONLINE` (`RESTORING` labelled as possibly normal), or `ONLINE` but `SINGLE_USER` / `RESTRICTED_USER` | medium | [S41](#s41) |
| S42 | Server permissions granted to the `public` server role beyond Microsoft's defaults (`VIEW ANY DATABASE`, `CONNECT` on the default TSQL endpoints) | medium | [S42](#s42) |
| S43 | Linked servers with a catch-all login mapping to one fixed remote login (logins without their own mapping share it) | medium | [S43](#s43) |
| S44 | Enabled server logon triggers (run at every login; a fault can block logins, sysadmin too) | medium | [S44](#s44-s45) |
| S49 | Enabled SQL Agent proxies for CmdExec, PowerShell or ActiveScripting with a recorded grant outside the `sysadmin` role and its direct members (credential name and identity only, never the secret) | medium | [S49](#s49) |
| S52 | Cross-database ownership chaining: the server option on (or configured on), and each user database with `DB_CHAINING` on (master, tempdb and msdb skipped) | medium | [S52](#s52) |
| S53 | Stored procedures in `master` marked to run at every service start (`sp_procoption` `startup`), with create/modify dates and the `scan for startup procs` setting; the body is never read | medium | [S53](#s53) |
| S56 | Legacy engine settings away from the default 0, or with a change waiting: `priority boost` and `lightweight pooling` (medium concern), `max worker threads` and the CPU / I/O `affinity` masks (low concern) | medium | [S56](#s56) |
| S64 | Server tuning options away from their defaults, or with a change waiting: `user connections` (medium concern), `network packet size`, `query governor cost limit`, `query wait`, `min memory per query` and `index create memory` (low concern); S56 and S58 options are not repeated | medium | [S64](#s64) |
| S65 | `blocked process threshold (s)` on, or configured on and waiting for `RECONFIGURE`: 1-4 seconds (medium concern; Microsoft recommends 0 or 5 or more) or 5 seconds or more (low concern; usually on purpose for monitoring) | medium | [S65](#s65) |
| S66 | `min server memory (MB)` set, or configured and waiting for `RECONFIGURE`: equal to or within 10% of `max server memory (MB)` (medium concern; Microsoft does not recommend the same or near the same) or lower (low concern; often deliberate); `cursor threshold` away from the default -1 (low concern) | medium | [S66](#s66) |
| S67 | `user options` not 0 (medium concern: default `SET` options changed for new connections; each documented bit is named) or `remote query timeout (s)` 0 (low concern: remote queries this server sends never time out unless a linked server sets its own), or a change waiting for `RECONFIGURE` | medium | [S67](#s67) |
| S76 | `c2 audit mode` configured or in use (medium concern: deprecated auditing can fill storage and stop the instance) or `common criteria compliance enabled` configured or in use (low informational concern: may be required by policy); both are static and a mismatch waits for a service restart | medium / low by option | [S76](#s76) |
| S73 | `allow polybase export` on (medium concern: PolyBase may write data out of this server; on SQL Server 2022 and later `CREATE EXTERNAL TABLE AS SELECT` needs it) or `hadoop connectivity` not 0 (low concern: a legacy PolyBase Hadoop setting; Hadoop is no longer supported in PolyBase from SQL Server 2022), or a change waiting; S57's `polybase enabled` is not repeated; may be deliberate | medium | [S73](#s73) |
| D01 | Large heaps | medium | - |
| D02 | Duplicate indexes | medium | - |
| D08 | `guest` user can connect (CONNECT granted) in a user database | medium | [D08](#d07-d08) |
| D10 | Log space held: `log_reuse_wait_desc` is not `NOTHING` or `CHECKPOINT` | medium | [D10](#d09-d10) |
| S59 | User databases with `DELAYED_DURABILITY` FORCED (medium concern) or ALLOWED, or target recovery time 0 (legacy automatic checkpoints) (low concern) | medium | [S59](#s59) |
| S63 | User databases with `AUTO_CREATE_STATISTICS` OFF (medium concern) or `RECURSIVE_TRIGGERS` ON (low concern); only non-default values are listed | medium | [S63](#s63) |

## Low

| ID | Check | Severity | Details |
|---|---|---|---|
| S46 | Server audit runtime and unfiltered failed-login specification gaps (metadata only) | low | [S46](#s46) |
| S50 | `contained database authentication` on (or configured on), and each database whose containment is not `NONE` | low | [S50](#s50) |
| S51 | `default trace enabled` off in use, or configured differently and waiting for `RECONFIGURE` | low | [S51](#s51) |
| S06 | Percent-based file growth | low | - |
| S48 | Fixed autogrowth under 64 MB on a data or log file of 1 GB or more (not tempdb) | low | [S48](#s48) |
| S10 | `sa` login enabled | low | - |
| S11 | tempdb data files vs CPUs | low | - |
| S25 | Enabled SQL Agent jobs with no enabled schedule (top 50) | low | [S25](#s24-s25) |
| S27 | Last full backup: native backup encryption not recorded in msdb (skipped on Express/Web) | low | [S27](#s26-s27) |
| S33 | Database owner has no login on this server, or is an enabled login other than `sa` | low | [S33](#s33) |
| S36 | Instant file initialization off or unconfirmed for the Database Engine service | low | [S36](#s36) |
| S37 | Max degree of parallelism (MAXDOP) above Microsoft's guidance for this CPU and NUMA layout | low | [S37](#s37) |
| S38 | tempdb data files differ in size or growth, or use percent growth or no autogrow | low | [S38](#s38) |
| S39 | Lock pages in memory in use with max server memory at the default (or memory model unknown) | low | [S39](#s39) |
| S40 | Cost threshold for parallelism at the default 5 where parallel plans are possible | low | [S40](#s40) |
| S54 | Single-use ad hoc plans hold at least 512 MB and 25% of the plan cache while `optimize for ad hoc workloads` is off | low | [S54](#s54) |
| S55 | `backup checksum default` off in use, or configured differently and waiting for `RECONFIGURE` | low | [S55](#s55) |
| S57 | More surface-area options on, or configured on: `external scripts enabled` (medium concern), `Database Mail XPs`, `remote access` (on by default; deprecated) and `polybase enabled` (low concern); S34's options are not repeated | low | [S57](#s57) |
| S58 | Server default `fill factor (%)` below 100 in use or configured (0 and 100 both mean full pages), with any change waiting for a service restart | low | [S58](#s58) |
| S60 | User databases with `PARAMETERIZATION FORCED`, `ALLOW_SNAPSHOT_ISOLATION` ON (or PENDING), or `READ_COMMITTED_SNAPSHOT` ON; often deliberate, listed so plan and version store effects are visible | low | [S60](#s60) |
| S61 | User databases with change data capture on, or marked as a transactional/snapshot publication, merge publication or distribution database, with `log_reuse_wait_desc`; usually deliberate; listed for owner review and monitoring of the relevant processes | low | [S61](#s61) |
| S62 | User databases with `AUTO_UPDATE_STATISTICS_ASYNC` ON (with or without effect); often deliberate, listed so stale-statistics plans are visible | low | [S62](#s62) |
| S69 | `remote login timeout (s)` 0 (logins this server makes to linked servers wait without a time-out unless a linked server sets its own connect timeout) or `access check cache bucket count` / `access check cache quota` not 0 (set by hand; Microsoft advises changing them only when support directs), or a change waiting for `RECONFIGURE`; may be deliberate | low | [S69](#s69) |
| S68 | `default language` away from the default 0 (us_english) or `two digit year cutoff` away from the default 2049, or configured and waiting for `RECONFIGURE`: the same date string can convert to another date or century than on a default server; may be deliberate | low | [S68](#s68) |
| S70 | `media retention` not 0 (a later `BACKUP ... WITH INIT` onto a reused file stops until older backup sets expire, unless it uses `SKIP` or `FORMAT`) or `max text repl size (B)` not 65536 (the LOB size limit for transactional replication and change data capture; `-1` = no limit), or a change waiting for `RECONFIGURE`; may be deliberate | low | [S70](#s70) |
| S71 | `automatic soft-NUMA disabled` not 0 (SQL Server does not split a NUMA node or socket with more than eight physical cores into soft-NUMA nodes at startup; static, so a change waits for a service restart) or `PH timeout (s)` not 60 (how long the full-text protocol handler waits to connect to a database), or a change waiting; may be deliberate | low | [S71](#s71) |
| S72 | `ADR Cleaner Thread Count` not 1 (more threads clean the persistent version store of accelerated database recovery faster but use more CPU; used from SQL Server 2022 and in Azure SQL Managed Instance, so it has no effect on SQL Server 2019) or `ADR Preallocation Factor` not 4 (how many chunks of version store pages are allocated ahead; 0 is a known SQL Server 2019 issue, too high can contend with other allocations), or a change waiting; shows how many databases have accelerated database recovery on; may be deliberate | low | [S72](#s72) |
| S74 | `tempdb metadata memory-optimized` or `backup compression algorithm` nonzero configured or in use; advisory includes default MS_XPRESS (1), not just nondefault selections; may be deliberate or pending | low | [S74](#s74) |
| S75 | `column encryption enclave type` not 0 (informational: an Always Encrypted secure enclave is requested at startup; a restart is needed for a change) or `openrowset auto_create_statistics` 0 (no Microsoft Learn page; `OPENROWSET` queries may run without automatically created statistics), or a change waiting; may be deliberate | low | [S75](#s75) |
| D03 | Left-prefix overlapping indexes | low | - |
| D04 | Untrusted foreign keys / check constraints | low | - |
| D05 | Write-only indexes | low | - |
| D07 | Orphaned database users: login-based users with no matching login (top 50) | low | [D07](#d07-d08) |
| D09 | More than 1,000 virtual log files (VLFs) in the transaction log | low | [D09](#d09-d10) |
| D11 | Query Store OFF, READ_ONLY or ERROR, or not in the requested mode (SQL Server 2016+) | low | [D11](#d11) |
| D12 | `AUTO_UPDATE_STATISTICS` OFF, or user-table statistics older than 7 days and past the auto-update threshold (top 50) | low | [D12](#d12) |

## Context (no action implied)

| ID | Check | Severity | Details |
|---|---|---|---|
| S01, S12, S14, S45, D06 | Inventory, top waits, top queries by CPU (redacted), enabled server-level DDL triggers, file sizes | context | [S45](#s44-s45) |
| S77 | Whether this SQL Server version or platform rules out hybrid post-quantum TLS: `NOT POSSIBLE` or `UNKNOWN` | context | [S77](#post-quantum) |
| S78 | Current T-SQL connections by stored `protocol_version` value, encryption and transport | context | [S78](#post-quantum) |
| S79 | Certificates and asymmetric keys in `master`, for a cryptography inventory | context | [S79](#post-quantum) |
| D13 | Certificates and asymmetric keys in each user database | context | [D13](#post-quantum) |

## Good to know

The report also warns when uptime is under 7 days (DMV stats reset at restart) and when AUTO_CLOSE
is on (it empties DMV stats for that database).

## Details

<a id="s21"></a>

### S21: Slow file I/O (avg latency >= 20 ms since startup)

S21 reads `sys.dm_io_virtual_file_stats` joined to `sys.master_files` (`VIEW SERVER STATE` + `VIEW
ANY DEFINITION`) and shows logical file names only, never physical paths. Its numbers are averages
since each file came online, so they hide short spikes; Microsoft puts the point where users start
to notice at about 10-15 ms per transfer ([Troubleshoot slow SQL Server performance caused by I/O
issues](https://learn.microsoft.com/troubleshoot/sql/database-engine/performance/troubleshoot-sql-io-performance)).
The lab container's fast disk produces no S21 rows, so this is what a finding looks like
(illustrative values, not lab output):

| database | file | type | reads | avg_read_ms | writes | avg_write_ms |
|---|---|---|---|---|---|---|
| Sales | Sales_log | LOG | 12 | 0.4 | 48210 | 27.3 |

<a id="s22-s23"></a>

### S22 and S23: Suspect pages (823/824 errors) in msdb.dbo.suspect_pages; DBCC CHECKDB overdue or unverifiable (7 days)

S22 and S23 look for corruption without running `DBCC`. S22 reads
[`msdb.dbo.suspect_pages`](https://learn.microsoft.com/sql/relational-databases/system-tables/suspect-pages-transact-sql):
one row per page that failed with a minor 823 or an 824 error. S22 shows the 20 most recent open
rows (event types 1-3), ordered by last update, and skips pages already restored, repaired or
deallocated. A listed page can still be fine, and the table keeps at most 1,000 rows, so treat a row
as a reason to run `DBCC CHECKDB` now, not as proof of damage.

S23 reads [`DATABASEPROPERTYEX(name,
'LastGoodCheckDbTime')`](https://learn.microsoft.com/sql/t-sql/functions/databasepropertyex-transact-sql)
for each online database except tempdb and snapshots. `NEVER` means the server returned 1900-01-01
(no successful CHECKDB on record). `UNKNOWN` means it returned NULL, so the date could not be read;
one cause is a server older than SQL Server 2016 SP2 / 2017 CU9, which lack the property. In an
availability group the date is the last good CHECKDB on the primary replica.

<a id="s24-s25"></a>

### S24 and S25: SQL Agent jobs that failed in the last 7 days; Enabled SQL Agent jobs with no enabled schedule

S24 and S25 read `msdb.dbo.sysjobs`, `sysjobhistory`, `sysjobschedules` and `sysschedules`
([sysjobhistory](https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysjobhistory-transact-sql):
`step_id` 0 is the job outcome, `run_status` 0 is Failed). The reader login gets column-level
`SELECT` on those tables only, not `SQLAgentReaderRole`: members of that role are also members of
`SQLAgentUserRole` and can create and run their own jobs ([SQL Server Agent fixed database
roles](https://learn.microsoft.com/ssms/agent/sql-server-agent-fixed-database-roles)).

The report never reads the history `message` column (job step output can hold paths or data) or the
job owner. Times are the server's local time. S24 covers 7 server-local calendar days back from the
current time of day, not exactly 168 hours across daylight-saving changes. `last_failed_run_start`
is the start time of the latest failed run, not its completion time.

SQL Server Agent keeps 1,000 history rows in total and 100 per job by default ([Job automation with
SQL Agent
jobs](https://learn.microsoft.com/azure/azure-sql/managed-instance/job-automation-managed-instance#job-history)),
so on a busy server an empty S24 can mean the failures were already purged. S25 does not detect a
schedule that is enabled but already ended. Express edition has no Agent: both checks then return
nothing.

<a id="s26-s27"></a>

### S26 and S27: Last full backup without CHECKSUM, damaged, or copy-only only; Last full backup: native backup encryption not recorded

S26 and S27 judge the most recent full backup (copy-only included) of each online database from
[`msdb.dbo.backupset`](https://learn.microsoft.com/sql/relational-databases/system-tables/backupset-transact-sql),
which the reader login can already read. Databases with no full backup on record at all are S02's
job.

S26 lists `no CHECKSUM` when `has_backup_checksums` is 0: `BACKUP` defaults to `NO_CHECKSUM`, except
for compressed backups or when the `backup checksum default` server option is on
([BACKUP](https://learn.microsoft.com/sql/t-sql/statements/backup-transact-sql), [Enable or disable
backup
checksums](https://learn.microsoft.com/sql/relational-databases/backup-restore/enable-or-disable-backup-checksums-during-backup-or-restore-sql-server)).

With `CHECKSUM` the backup verifies page checksums and records a backup checksum; under the default
`STOP_ON_ERROR` a bad page stops it, but `CONTINUE_AFTER_ERROR` lets it finish and marks it damaged.
Neither proves the backup restores, so test a restore. It lists `DAMAGED` when `is_damaged` is 1
(the backup continued despite errors), and `copy-only fulls only` when no regular full is on record:
a copy-only full cannot be a differential base ([Copy-only
backups](https://learn.microsoft.com/sql/relational-databases/backup-restore/copy-only-backups-sql-server)).

That is a question for the backup owner, not an order to add a full: another tool may take the
regular fulls, and a new regular full resets the differential base for later differentials. S27
lists databases whose last full has no native backup encryption recorded (`encryptor_type` is NULL
and `key_algorithm` is NULL or `NO_Encryption`). It uses only these backup-bound columns: msdb
records no TDE state per backup, and the database's current TDE setting says nothing about an older
backup, so TDE, encrypted storage or a third-party tool may still protect a listed backup. Verify
that before changing anything.

Express and Web editions cannot encrypt backups ([Backup
encryption](https://learn.microsoft.com/sql/relational-databases/backup-restore/backup-encryption)),
so S27 returns nothing there. Only retained full backups that match the database's current name and
`database_guid`
([sys.database_recovery_status](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-database-recovery-status-transact-sql))
count, so a dropped and recreated database never inherits an old namesake's backups; a restore that
changes that GUID excludes earlier history.

S02 matches by name only, so when every full on record belongs to an older copy (another non-NULL
GUID), S26 lists the database as `no full since recreated or restored`. A full with a NULL
`database_guid` has unknown provenance, not an older copy: when no full matches the current copy and
any such full is on record (alone or next to older-copy fulls), S26 lists `history unknown` with
`last_full` `UNKNOWN`. msdb history covers only backups this instance took and keeps; a backup tool
that writes elsewhere, or a history cleanup, hides them from both checks.

For the same reason, `sqlhc.compare` reports an S26/S27 row that disappears as unknown, not fixed.

<a id="s29"></a>

### S29: Certificates protecting TDE or backups: key export not recorded, or expiring

S29 lists certificates in `master` that a restore depends on: the certificate protecting a
database's TDE key
([sys.dm_database_encryption_keys](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-database-encryption-keys-transact-sql)
`encryptor_thumbprint`; tempdb is not counted) or one that encrypted a native backup still in
`msdb.dbo.backupset` (`encryptor_thumbprint`).

It lists `private key export not recorded` when
[sys.certificates](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-certificates-transact-sql)
`pvt_key_last_backup_date` is NULL: this server has no record of [BACKUP
CERTIFICATE](https://learn.microsoft.com/sql/t-sql/statements/backup-certificate-transact-sql) ...
`WITH PRIVATE KEY` for it. That is not proof no copy exists (a certificate created from backup files
also reads NULL), so ask the owner first.

Without the certificate and its private key a TDE database or encrypted backup cannot be restored on
another server
([TDE](https://learn.microsoft.com/sql/relational-databases/security/encryption/transparent-data-encryption)).

It lists `EXPIRED` or `expires within 30 days` only for a certificate that encrypted a backup in the
last 30 days: TDE does not enforce the expiry date, but a new encrypted backup with an expired
certificate fails (Msg 3096, see [Database Engine
errors](https://learn.microsoft.com/sql/relational-databases/errors-events/database-engine-events-and-errors));
restores still work ([CREATE CERTIFICATE,
EXPIRY_DATE](https://learn.microsoft.com/sql/t-sql/statements/create-certificate-transact-sql)).

`expiry_date` is UTC, so S29 compares it with `GETUTCDATE()` and reports it as `expiry_utc` ([Backup
encryption](https://learn.microsoft.com/sql/relational-databases/backup-restore/backup-encryption)).
The advice never drops or renews a listed certificate in place: old backups need that exact
certificate (matched by thumbprint) to restore. Certificates that protect nothing, TDE keys
protected by an EKM asymmetric key, and certificates in user databases are out of scope. On SQL
Server 2022 the DMV needs `VIEW SERVER SECURITY STATE`, which the granted `VIEW SERVER STATE`
covers.

`sqlhc.compare` reports an S29 row that disappears as unknown, not fixed: history may have been
purged or the last encrypted backup may have left the 30-day window.

<a id="s31"></a>

### S31: Volumes holding data or log files with under 15% free space

S31 reads `sys.dm_os_volume_stats` for each data and log file in `sys.master_files` (`VIEW SERVER
STATE`; on SQL Server 2022 and later the DMV needs `VIEW SERVER PERFORMANCE STATE`, which `VIEW
SERVER STATE` covers) and lists each volume once, with its mount point, never file paths
([sys.dm_os_volume_stats](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-volume-stats-transact-sql)).
It is one reading at one moment: free space moves with growth, backups and other files on the
volume, so `sqlhc.compare` reports a row that disappears as unknown, not fixed.

On Linux the DMV returns no mount point or volume id, so a volume shows as `(not reported, <size>
GB, <exact size> bytes)`. Volumes of the same size then share one row, which shows the lowest free
space among them and their combined file counts: a low reading is never hidden, but check each
volume's free space on the host. Volumes that hold only FILESTREAM or full-text files are not
checked. S31 has been run in the lab container; the sample report shows its real result (no
low-space volume found).

<a id="s32"></a>

### S32: No SQL Agent alert with an operator for severity 19-25 or errors 823/824/825

S32 lists each of ten conditions (severity 19 to 25, errors 823, 824 and 825) that has no enabled
SQL Agent alert without a database or keyword filter that notifies at least one enabled operator by
at least one method (a notification with `notification_method` 0 has every method turned off and
does not count)
([dbo.sysalerts](https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysalerts-transact-sql),
[dbo.sysnotifications](https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysnotifications-transact-sql),
[error
severities](https://learn.microsoft.com/sql/relational-databases/errors-events/database-engine-error-severities)).

The reader gets column-level `SELECT` on `sysalerts` (id, message_id, severity, enabled,
database_name, event_description_keyword), `sysnotifications` (alert_id, operator_id,
notification_method) and `sysoperators` (id, enabled) only: the report never reads alert or operator
names or e-mail addresses. If those grants are missing the check fails and the report lists it as
not run, never as clean.

S32 checks alert definitions, not delivery: on Windows, Agent fires an event alert only for messages
written to the Windows application log (severity 19 to 25 are written by default; [Monitor and
respond to events](https://learn.microsoft.com/ssms/agent/monitor-and-respond-to-events)), and S32
does not verify that logging, Database Mail, the operator's address or that any alert fires.

Each condition is listed on its own, so a server with only severity alerts still shows errors 823,
824 and 825 (a severity 24 alert also fires for error 824); filtered alerts, alerts that only start
a job and outside monitoring may still reach a person, which the owner should confirm. Express
edition has no Agent, so S32 returns nothing there. SQL Server on Linux does not support Agent
alerts ([Linux unsupported
features](https://learn.microsoft.com/sql/linux/sql-server-linux-editions-and-components-2022#unsupported-features-and-services)),
so on Linux every condition is listed with that reason.

S32 has run in the Linux lab (see [lab.md](lab.md)) and the sample report shows that Linux result. The Windows
issue labels and the coverage logic (enabled alert, filters, enabled operator, notification method)
are tested offline only, because Linux lists every condition whatever msdb holds.

<a id="s33"></a>

### S33: Database owner has no login, or is an enabled login other than sa

S33 reads each user database's `owner_sid` from
[sys.databases](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
and matches it by SID to `sys.server_principals` (visible to the reader through `VIEW ANY
DEFINITION`). It lists `owner has no login on this server` when no login has that SID (common after
a restore or attach from another server, or when the owner's account was removed), and `owned by an
enabled login other than sa` otherwise. `sa` is matched by `principal_id` 1, so a renamed `sa` still
counts.

A disabled owner login is not listed: Microsoft shows a disabled SQL login as a database owner on
the [ALTER
AUTHORIZATION](https://learn.microsoft.com/sql/t-sql/statements/alter-authorization-transact-sql)
page. Database snapshots are skipped. A listed owner may be intended (a dedicated owner login), so
the advice starts with the database owner's agreement and records the current `owner_sid` and a
rollback plan first. A Windows owner may authenticate through a group login, so `no login` does not
prove the owner account is gone.

Changing the owner can change what `EXECUTE AS OWNER`/`dbo` code may do, and can enable or break
cross-database ownership chaining, so review those together with
[TRUSTWORTHY](https://learn.microsoft.com/sql/relational-databases/security/trustworthy-database-property)
and test with the proposed owner before production. The fix is `ALTER AUTHORIZATION ON
DATABASE::<database> TO <login>` in a change window; the old owner loses its `dbo` mapping, and if
the new owner already has a user in the database the change fails with Msg 15110. The advice never
drops that user to make the change work.

`TRUSTWORTHY` is reported by S04.

<a id="s34"></a>

### S34: Surface-area features on or configured on (xp_cmdshell, OLE Automation, CLR, ad hoc queries, remote DAC)

S34 reads `sys.configurations` (public role; on SQL Server 2022 and later it needs `VIEW SERVER
PERFORMANCE STATE`, which `VIEW SERVER STATE` in `sql/grant-reader.sql` covers) and lists
surface-area features that are on, or configured on and waiting for `RECONFIGURE`:
[xp_cmdshell](https://learn.microsoft.com/sql/database-engine/configure-windows/xp-cmdshell-server-configuration-option),
[Ole Automation
Procedures](https://learn.microsoft.com/sql/database-engine/configure-windows/ole-automation-procedures-server-configuration-option),
[Ad Hoc Distributed
Queries](https://learn.microsoft.com/sql/database-engine/configure-windows/ad-hoc-distributed-queries-server-configuration-option),
[clr
enabled](https://learn.microsoft.com/sql/database-engine/configure-windows/clr-enabled-server-configuration-option)
when [clr strict
security](https://learn.microsoft.com/sql/database-engine/configure-windows/clr-strict-security) is
off (or does not exist, before SQL Server 2017), and [remote admin
connections](https://learn.microsoft.com/sql/database-engine/configure-windows/remote-admin-connections-server-configuration-option),
which is often on by design (the DAC is for sysadmins only).

A `state` column says whether each row is on now or only after `RECONFIGURE`; the `clr enabled` note
also shows `clr strict security` value_in_use and configured, and says when they differ. It shows
settings only, not whether anything uses them or who may call them (`xp_cmdshell` runs as the
service account for sysadmins and through the proxy credential for others), so find the callers and
ask their owners before turning a feature off. S34 has offline tests only so far; the sample report
shows it as not run until the lab sample is regenerated.

<a id="s35"></a>

### S35: SQL Server version past Microsoft mainstream or extended support

S35 reads `SERVERPROPERTY('ProductVersion')` and `SERVERPROPERTY('EngineEdition')` only and compares
the major version with a fixed table of Microsoft Lifecycle support dates kept in the kit, so it
needs no network at run time. It judges SQL Server itself (Standard, Enterprise/Developer, Express)
and returns nothing on Azure SQL Database or Managed Instance, which follow other policies.

Dates come from the Microsoft Lifecycle pages for
[2005](https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2005),
[2008](https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2008), [2008
R2](https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2008-r2) (same major version
as 2008, same dates),
[2012](https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2012),
[2014](https://learn.microsoft.com/lifecycle/products/sql-server-2014),
[2016](https://learn.microsoft.com/lifecycle/products/sql-server-2016),
[2017](https://learn.microsoft.com/lifecycle/products/sql-server-2017),
[2019](https://learn.microsoft.com/lifecycle/products/sql-server-2019),
[2022](https://learn.microsoft.com/lifecycle/products/sql-server-2022) and
[2025](https://learn.microsoft.com/lifecycle/products/sql-server-2025).

A Lifecycle end date is read as the last supported day, so a row appears from the day after it, by
the server's own clock (not Pacific Time, so up to a day early or late). Past the mainstream end
date Microsoft ships no new non-security fixes; past the extended end date the published support
period has ended and security updates come only with [Extended Security
Updates](https://learn.microsoft.com/sql/sql-server/end-of-support/sql-server-extended-security-updates)
(bought, or included on some Azure deployments), which no query can see, so confirm ESU coverage
separately.

A major version the date table does not hold (older than 2005, newer than this kit version, or an
unreadable version string) is not judged: instead of silence, the collector records S35 as a check
error starting `not judged:`, so the report says the assessment is incomplete (never clean, and not
a finding), and the re-check comparison treats S35 as unknown, never fixed, new or unchanged, for
that run. Look that release up on the Microsoft Lifecycle site. The lab release is in mainstream
support, so the lab proves only the no-finding branch; the other branches have offline tests only.

<a id="s36"></a>

### S36: Instant file initialization off or unconfirmed (Database Engine service)

S36 reads `instant_file_initialization_enabled` from
[`sys.dm_server_services`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-server-services-transact-sql)
for the Database Engine service only (matched by process ID, so SQL Server Agent and Full-text rows
are not judged). The column exists from SQL Server 2012 SP4, 2014 SP3 and 2016 SP1; on an older
build the query fails and S36 is listed under Check errors, so the run is never reported clean. A
missing engine row or a NULL value shows as `unknown`, not as a pass.

The DMV needs `VIEW SERVER STATE` (2019 and earlier) or `VIEW SERVER SECURITY STATE` (2022 and
later), which the granted `VIEW SERVER STATE` covers. Without [instant file
initialization](https://learn.microsoft.com/sql/relational-databases/databases/database-instant-file-initialization),
SQL Server writes zeros before it uses new data-file space (create, grow, restore). It is a security
trade-off: deleted disk content can stay readable inside a data file until it is overwritten, so the
Fix asks the server owner to decide first. TDE databases cannot use it for data files, and log files
are zeroed except growths up to 64 MB from SQL Server 2022.

The Fix steps (Local Security Policy, service restart) are for Windows.

S36 needs no lab seed (the setting belongs to the service); the lab compares the reader's S36 result
with what `sa` reads from the same DMV, which proves only the branch the lab server is on. In the
lab the engine row was not found, so the sample report shows S36 as unknown; the other branches have
offline tests only.

<a id="s37"></a>

### S37: Max degree of parallelism (MAXDOP) above Microsoft's guidance for this CPU and NUMA layout

S37 compares `max degree of parallelism` in `sys.configurations` with Microsoft's [MAXDOP
recommendations](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-max-degree-of-parallelism-server-configuration-option)
for the CPU and NUMA layout that SQL Server reports in
[`sys.dm_os_nodes`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-nodes-transact-sql)
(soft-NUMA nodes on SQL Server 2016 and later). Processors per node are the node's online
schedulers, so an affinity mask is respected; the DAC node and offline nodes are left out.

The recommended value is: one node, the schedulers up to 8; several nodes, the schedulers per node
up to 16, else half of them with a maximum of 16 (SQL Server 2014 and earlier, or an unknown
version: 8 per node at most). When nodes differ in size, the guidance is applied to each node and
the smallest result is used, so a parallel query fits inside every node. A value of 0 counts as
every scheduler up to 64; a value above the scheduler count counts as the scheduler count. A missing
setting or no usable node row shows as `unknown`, not as a pass.

S07 still lists MAXDOP 0 on more than 8 CPUs as a default left in place; S37 is the layout-aware
check. Overrides (database scoped configuration, Resource Governor, query and Query Store hints) are
not read.

The DMV needs `VIEW SERVER STATE` (2019 and earlier) or `VIEW SERVER PERFORMANCE STATE` (2022 and
later), which the granted `VIEW SERVER STATE` covers.

S37 needs no lab seed (MAXDOP and the CPU layout belong to the server); lab proof 14 compares the
reader's S37 result with what Microsoft's table predicts for `sa`'s own read of the setting and the
usable NUMA nodes, which proves only the branch the lab server is on (the lab container has 2 NUMA
nodes, 16 schedulers and MAXDOP 0, so the sample report lists one row with a recommended 8). The
other branches, uneven nodes and the 64-scheduler cap have offline tests only.

<a id="s38"></a>

### S38: tempdb data files differ in size or growth (or use percent growth / no autogrow)

S38 reads
[`tempdb.sys.database_files`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-database-files-transact-sql)
(public; every login can use `tempdb`) and lists every tempdb data file when their current sizes
differ, their growth settings (increment, percent or MB, and max size) differ, any file uses percent
growth, or any file cannot grow (growth 0 or max size 0). Sizes are shown in KB so a one-page
difference is visible. The log file is not judged.

Microsoft's [tempdb
guidance](https://learn.microsoft.com/sql/relational-databases/databases/tempdb-database) says all
tempdb data files should have the same initial size and growth parameters, because proportional fill
favours files with more free space. S06 skips tempdb, so percent growth on tempdb shows here. Sizes
are current sizes, which can include autogrowth since the last start.

The sample report shows S38 from the lab run, including the seeded file.

For lab proof 15, `lab/seed-tempdb.sql` adds one 24 MB tempdb data file with 10% growth to the
throwaway container, and `lab/assert-tempdb.py` checks that the reader's S38 rows match, column by
column, what `sa`'s own read of `tempdb.sys.database_files` predicts. That proves only the
percent-growth branch (plus the size and growth mismatch the container's own files give); the
no-growth, max-size and clean branches have offline tests only.

<a id="s39"></a>

### S39: Lock pages in memory in use with max server memory at the default (or memory model unknown)

S39 reads `sql_memory_model_desc` and `physical_memory_kb` from
[`sys.dm_os_sys_info`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-sys-info-transact-sql)
and `max server memory (MB)` from `sys.configurations`. `LOCK_PAGES` or `LARGE_PAGES` means the
service account had the Windows [Lock pages in
memory](https://learn.microsoft.com/sql/database-engine/configure-windows/enable-the-lock-pages-in-memory-option-windows)
right at startup; `CONVENTIONAL` means it did not.

S39 lists one row when locked pages are in use and max server memory is still the default
(2147483647 MB) or cannot be read, because Microsoft's [server memory
guidance](https://learn.microsoft.com/sql/database-engine/configure-windows/server-memory-server-configuration-options)
strongly recommends a specific max server memory with locked pages.

The Fix also warns against a cap that is too low. `CONVENTIONAL` is never listed: Microsoft says to
use locked pages when there are signs that the SQL Server process is paged out (error 17890 in the
error log), which S39 cannot read, so a server without locked pages is not a finding. A NULL or
unexpected model shows as `unknown`, not as a pass. Only boxed SQL Server is judged (`EngineEdition`
2, 3 or 4); Azure SQL Database and Managed Instance are managed by the provider and return no row.
The column exists from SQL Server 2012 SP4 and 2016 SP1; on an older build the query fails and S39
is listed under Check errors, so the run is never reported clean.

The DMV needs `VIEW SERVER STATE` (2019 and earlier) or `VIEW SERVER PERFORMANCE STATE` (2022 and
later), which the granted `VIEW SERVER STATE` covers. The companion Windows right, Perform volume
maintenance tasks, is instant file initialization (S36).

S39 needs no lab seed: lab proof 16 compares the reader's S39 result, column by column, with what
`sa` reads from the same DMV and setting. The lab container runs `CONVENTIONAL`, so that proves only
the no-row branch; the locked-pages and unknown branches have offline tests only.

The sample report shows the lab result: no S39 row.

<a id="s40"></a>

### S40: Cost threshold for parallelism at the default 5 where parallel plans are possible

S40 reads `cost threshold for parallelism` and `max degree of parallelism` from `sys.configurations`
and counts the `VISIBLE ONLINE` schedulers in
[`sys.dm_os_schedulers`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-schedulers-transact-sql)
(the user-query schedulers the affinity mask leaves online). It lists one row when the value in use,
or the configured value waiting for `RECONFIGURE`, is still the default 5.

Microsoft's [cost threshold
guidance](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-cost-threshold-for-parallelism-server-configuration-option)
says the default 5 is a starting point, not a recommendation: on modern systems a higher value can
keep smaller OLTP queries on serial plans, changed in small steps and watched for a full business
cycle. There is no single right value, so S40 suggests none. SQL Server ignores the setting when
only one logical processor is available (also through the affinity mask) or when MAXDOP is 1, so S40
lists nothing then.

A missing setting shows as `unknown`, not as a pass; so does no visible online scheduler when either
value is 5 (a raised value is not listed whatever the scheduler count). Boxed SQL Server and Managed
Instance are judged (`EngineEdition` 2, 3, 4 or 8); Azure SQL Database cannot set it and returns no
row.

The Fix notes that `RECONFIGURE` of this option clears the plan cache ([DBCC
FREEPROCCACHE](https://learn.microsoft.com/sql/t-sql/database-console-commands/dbcc-freeproccache-transact-sql)
lists it). S07 still lists cost threshold 5 among other defaults; S40 is the context-aware check.
Database scoped MAXDOP, Resource Governor and query hints are not read.

The DMV needs `VIEW SERVER STATE` (2019 and earlier) or `VIEW SERVER PERFORMANCE STATE` (2022 and
later), which the granted `VIEW SERVER STATE` covers.

S40 needs no lab seed (the setting belongs to the server): lab proof 17 (`lab/assert-ctfp.py`)
compares the reader's S40 result, column by column, with what `sa` reads from the same settings, DMV
and engine edition. A fresh lab container keeps the default 5 with MAXDOP 0 on several schedulers,
so it proves the `default 5 in use` row; the raised-value, ignored (one scheduler, MAXDOP 1),
pending `RECONFIGURE`, unknown and edition branches have offline tests only.

<a id="s41"></a>

### S41: Databases not ONLINE, or not open to all users (SINGLE_USER or RESTRICTED_USER)

S41 reads `state` and `user_access` from
[`sys.databases`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
and lists every database, system databases included, that is not `ONLINE`, or is `ONLINE` but
`SINGLE_USER` or `RESTRICTED_USER`. Each state gets a note based on Microsoft's [database
states](https://learn.microsoft.com/sql/relational-databases/databases/database-states) page.
`RESTORING` is not called broken: it is normal on a log shipping secondary, a mirroring mirror or
during a restore `WITH NORECOVERY`, and an availability group database (`replica_id` set) points to
`sys.dm_hadr_database_replica_states`. A state the note list does not describe is still listed (`not
ONLINE`).

The Fix never suggests `DBCC CHECKDB` `REPAIR_ALLOW_DATA_LOSS` or `EMERGENCY` as a first step (the
[DBCC
CHECKDB](https://learn.microsoft.com/sql/t-sql/database-console-commands/dbcc-checkdb-transact-sql)
page calls repair a last resort after restoring from a backup), and starts from the owner and the
error log, which S41 does not read.

`sys.databases` can hide a row from a login without `VIEW ANY DATABASE`, and Microsoft says an
`OFFLINE` row can be hidden from low-privileged users, so S41 fails closed: databases that have
files in `sys.master_files` (visible through the granted `VIEW ANY DEFINITION`) but no visible
`sys.databases` row are counted in one `(not visible to this login)` row with state `unknown`, never
reported clean.

The per-database checks (D01-D13) skip every database that is not `ONLINE` or that the reader cannot
open; S41 shows the ones that are not `ONLINE` or not `MULTI_USER` (an `ONLINE` `MULTI_USER`
database the reader is denied gets no S41 row). A `RESTRICTED_USER` database admits only `db_owner`,
`dbcreator` and `sysadmin`, so the server refuses to open it for the reader (error 4060, `Cannot
open database ... requested by the login`) and its per-database privilege probe never runs there.

The run still refuses on any other failed probe (SQL errors, timeouts, unusable output); it skips
only a user database whose connection was refused that way AND that a read from `master` made after
the failure still shows as `ONLINE` and `RESTRICTED_USER`. A login that can open such a database
answers the probe and is judged as usual, and `dbcreator`/`sysadmin` are refused by the server-level
probe. The report names each skipped database (`restricted_dbs` in `results.json`) and marks the
assessment `INCOMPLETE`, with or without findings.

Lab proof 18 (`lab/seed-dbstate.sql`, `lab/assert-dbstate.py`) plants an `OFFLINE` database, a
`SINGLE_USER` database, a `RESTRICTED_USER` database and an `ONLINE` `MULTI_USER` control, and
checks that the reader's run completes without opening the `RESTRICTED_USER` database and that its
S41 rows match column by column. `RESTORING`, `RECOVERING`, `RECOVERY_PENDING`, `SUSPECT`,
`EMERGENCY`, availability group and unknown branches have offline tests only.

The sample report shows the lab result: the `OFFLINE`, `SINGLE_USER` and `RESTRICTED_USER` databases
are listed and the control is not.

<a id="s42"></a>

### S42: Server permissions granted to the public server role beyond Microsoft's defaults

S42 reads
[`sys.server_permissions`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-permissions-transact-sql)
for the `public` server role. Every login is a member of `public` and cannot be removed from it, so
every login, including logins created later, holds what `public` holds. Microsoft's [server public
permissions](https://learn.microsoft.com/sql/relational-databases/policy-based-management/server-public-permissions)
rule says not to grant server permissions to `public`, and that `CONNECT` on the endpoints (other
than the dedicated admin connection) is normal.

S42 leaves out the defaults: `GRANT` of `VIEW ANY DATABASE` on the server and `GRANT` of `CONNECT`
on the default TSQL endpoints (`endpoint_id` 2 to 5). It lists every other `GRANT` or
`GRANT_WITH_GRANT_OPTION` row (a default held with the grant option is listed too) with the
securable's numeric id and name. `DENY` rows restrict access and are not listed; database-level
grants to the `public` database role are not read. A row states what the catalog grants to `public`,
not each login's effective permissions: a `DENY` to a login still wins over what it inherits from
`public`.

If the `public` role is not visible in `sys.server_principals`, S42 is stored as a check error (not
judged), never a pass, and compare reads that run as unknown.

The Fix never revokes at once: it records the current rows, grants each extra permission to the
logins or a user-defined server role that need it, then revokes it from `public` in an agreed
window. For a default held `WITH GRANT OPTION` it keeps the plain grant and reviews removing only
the grant option. It warns that revoking a grant option with `CASCADE` also removes grants made from
it.

Lab proof 19 (`lab/seed-public.sql`, `lab/assert-public.py`) grants `VIEW SERVER STATE` to `public`
on the throwaway container and checks that the reader's S42 result is exactly that one row (the
defaults are not listed). The reader login already holds `VIEW SERVER STATE`, so the seed does not
widen what the reader can do, and the reader's privilege guard still passes. The grant-option, other
class, unnamed securable and not-judged branches have offline tests only.

The sample report shows the lab result: that one row.

<a id="s43"></a>

### S43: Linked servers with a catch-all mapping to one fixed remote login

S43 reads
[`sys.servers`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-servers-transact-sql)
and
[`sys.linked_logins`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-linked-logins-transact-sql)
and lists each linked server (`is_linked` = 1) whose catch-all login mapping (`local_principal_id`
0, what
[`sp_addlinkedsrvlogin`](https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-addlinkedsrvlogin-transact-sql)
writes when `@locallogin` is NULL) uses one fixed remote login (`uses_self_credential` 0 and a
`remote_name`).

Every local login that has no mapping of its own is then mapped to that remote login: if the link
connects, those logins share its remote identity. Each row shows the remote login name and whether
`rpc out` and data access are on; a row is listed even when both are off. It never reads the stored
password (the catalog view does not expose it). Per-login mappings, a catch-all that uses each
login's own credentials (the default), and a catch-all with no remote login are not listed.

The reader must hold `VIEW ANY DEFINITION`, and `VIEW SERVER SECURITY STATE` on SQL Server 2022 and
later; otherwise S43 is stored as a check error (not judged), never a pass, and compare reads that
run as unknown. S43 does not connect to the remote server, so it cannot see whether the remote login
works or what it may do there.

The Fix never drops anything at once: it records the current mappings, finds the jobs and code that
use the link with their owners, cuts the remote login down to what it needs, then in an agreed
window either gives the logins that need the link their own mapping and removes the fixed catch-all
(per-login mappings alone leave every other login on it), or switches the catch-all to each login's
own credentials, and confirms that a login with no mapping of its own no longer reaches the link as
the fixed remote login.

Lab proof 20 (`lab/seed-linked.sql`, `lab/assert-linked.py`) creates three loopback linked servers
on the throwaway container (no query runs through them): `LabLinkFixed` with a catch-all mapping to
the disabled, permissionless login `lab_link_remote` and `rpc out` on, `LabLinkSelf` with the
default self-credential mapping, and `LabLinkPerLogin` with only a per-login mapping. The assert
checks that the reader's S43 result is exactly the `LabLinkFixed` row, with the `server_id` sa read.
The seed grants the reader nothing, so the reader's privilege guard still passes. The `rpc out`/data
access off, no-remote-login and not-judged branches have offline tests only.

The sample report shows the lab result: only the catch-all `LabLinkFixed` mapping is listed.

<a id="s44-s45"></a>

### S44 and S45: Enabled logon triggers (run at every login); Enabled server-level DDL triggers (context)

S44 and S45 read
[`sys.server_triggers`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-triggers-transact-sql)
and
[`sys.server_trigger_events`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-trigger-events-transact-sql).
S44 lists each enabled server trigger that fires on the `LOGON` event.

A [logon trigger](https://learn.microsoft.com/sql/relational-databases/triggers/logon-triggers) runs
at every login after authentication; a `ROLLBACK`, or an error that dooms its transaction, rejects
the login (error 17892), for `sysadmin` members too, and its messages go to the error log, not the
user. S45 lists each other enabled server-level [DDL
trigger](https://learn.microsoft.com/sql/relational-databases/triggers/ddl-triggers) with its count
of event rows, as context only (no finding). Both show name, `object_id`, type (T-SQL or CLR) and
the created and modified dates.

Neither reads the trigger body, so neither can tell whether a trigger blocks anyone or how long it
runs. Disabled triggers are not listed. Without `VIEW ANY DEFINITION` the catalog view hides server
triggers, so each check is stored as a check error (not judged), never a pass, and compare reads S44
as unknown.

The S44 Fix never drops or disables a trigger at once: it records the definition, finds the owner,
reviews the code for anything that can fail a login, confirms the dedicated administrator connection
(DAC) works first (DAC or minimal configuration `-f` is the documented way back in), and tests any
change with an administrator session kept open.

Lab proof 21 (`lab/seed-triggers.sql`, `lab/assert-triggers.py`) plants an enabled logon trigger
`lab_logon_allow` whose body only sets `NOCOUNT` (it cannot block a login; every later lab login
passes through it), an enabled DDL trigger `lab_ddl_createdb` on `CREATE_DATABASE`, and a disabled
logon trigger `lab_logon_disabled` as the control. The assert checks that the reader's S44 result is
exactly `lab_logon_allow` and S45 exactly `lab_ddl_createdb` plus `tr_MScdc_db_ddl_event`, with the
`object_id` and dates sa read.

`tr_MScdc_db_ddl_event` is a server trigger that, in the lab container,
[`sys.sp_cdc_enable_db`](https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sys-sp-cdc-enable-db-transact-sql)
created when the S61 seed (`lab/seed-cdc.sql`, which runs after `lab/seed-triggers.sql`) turns on
change data capture; it fires on `ALTER_DATABASE` and `DROP_DATABASE` (two event rows). S45 does not
hide Microsoft-created triggers: it lists every enabled server-level DDL trigger as context, so on a
server that uses change data capture this trigger is expected there.

The not-judged and CLR branches have offline tests only.

The sample report shows the lab result: S44 lists `lab_logon_allow`, S45 lists `lab_ddl_createdb`,
and the disabled trigger is in neither.

<a id="s46"></a>

### S46: Server audit and failed-login capture gaps

S46 (low) reports no enabled audit in runtime `STARTED` state, no started unfiltered audit with an
enabled `FAILED_LOGIN_GROUP` server specification, and each enabled audit whose runtime state is
absent or not `STARTED`. It reads
[`sys.server_audits`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-audits-transact-sql),
[`sys.dm_server_audit_status`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-server-audit-status-transact-sql),
`sys.server_audit_specifications` and `sys.server_audit_specification_details` only.

An audit predicate can exclude events, so a filtered audit does not satisfy the failed-login
coverage test. Predicate text, audit paths and audit files are never returned or read. Catalog
visibility needs `VIEW ANY DEFINITION`; if it is absent the check is not judged. A DMV permission
error is also not judged (SQL Server 2022+ documents `VIEW SERVER SECURITY STATE`; older versions
use `VIEW SERVER STATE`). No new reader grants are made by this check. `CONTINUE` allows operations
to continue when writes fail; `RUNTIME_FAIL` and `TARGET_CREATION_FAILED` are current states, not a
last-failure history.

Do not switch failure policy to `SHUTDOWN` or `FAIL_OPERATION` automatically. Review policy, target
access, space, bounded storage, retention and failure monitoring with the security owner. Other
logging may meet local requirements. No rows does not prove events were written, retained or
reviewed, nor compliance. Offline relational controls cover disabled, filtered, failed and
missing-runtime cases. The prepared lab first asserts both missing-audit findings, then creates a
bounded file audit with an enabled failed-login specification and expects no S46 rows.

In the lab run both missing-audit findings matched before the seed, and S46 listed no rows after it;
the sample report shows that seeded result. This does not prove that audit events are written to the
file.

<a id="s47"></a>

### S47: SQL Server Agent service not running or not set to start automatically

S47 (medium) reads the SQL Server Agent row of
[`sys.dm_server_services`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-server-services-transact-sql)
(`VIEW SERVER STATE`, which the reader already holds). S24, S25 and S32 read Agent jobs and alerts,
but if Agent itself is stopped none of them run. S47 lists the Agent service when `status_desc` is
not `Running`, or when `startup_type_desc` is not `Automatic` on a non-clustered instance (a
clustered Agent is a cluster resource and its Windows start mode is Manual by design).

The row is matched by the `SQLAGENT.EXE` executable or the `SQL Server Agent` service name; the
executable path and service account are never returned. Only `SERVERPROPERTY('EngineEdition')` 2
(Standard, Web, Business Intelligence) and 3 (Enterprise, Developer, Evaluation) are judged: Express
has no Agent. An Agent row may be absent on SQL Server on Linux, where Agent is turned on with
[`mssql-conf`](https://learn.microsoft.com/sql/linux/sql-server-linux-setup-sql-agent); a missing
Agent row or status is not judged, never clean.

A pending state (starting, stopping) is listed as reported; the check does not see whether jobs ran.
Fix advice uses SQL Server Configuration Manager ([Start, stop, pause, resume, and restart SQL
Server
services](https://learn.microsoft.com/sql/database-engine/configure-windows/start-stop-pause-resume-restart-sql-server-services)),
confirms with the owner that Agent is meant to run, and checks for missed jobs and backups
afterwards.

The sample report shows the lab result: in the Linux container Agent is not started, so S47 lists it
as `Stopped`.

<a id="s48"></a>

### S48: Small fixed autogrowth on large data or log files

S48 (low) reads
[`sys.master_files`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-master-files-transact-sql)
and lists data (`ROWS`) and log files, outside tempdb, that are 1 GB or larger and grow by a fixed
step above 0 and under 64 MB, unless the file has already reached its maximum size (for a log file,
also the 2 TB log limit, even when `max_size` shows unlimited). 64 MB is the documented `FILEGROWTH`
default since SQL Server 2016.

Microsoft's [autogrow
guidance](https://learn.microsoft.com/troubleshoot/sql/database-engine/database-file-operations/considerations-autogrow-autoshrink)
says small growth increments can fragment the disk and reduce performance, each growth can make the
waiting transaction slower, and many log growths can leave many virtual log files. It gives about
one-eighth of the file size as a rule of thumb to test, not a fixed value. Percent growth is S06's
job and tempdb is S38's; growth 0 (no autogrow) is not judged here.

S48 reads settings only: it does not measure how often a file actually grew, so a pre-sized or idle
file can be listed. Log files are zero-filled when they grow, except that SQL Server 2022 and later
can use instant file initialization for log growths of up to 64 MB, so the advice asks for a tested
log step rather than assuming larger is better. Sizes are current sizes, read whatever the database
state. Like S06, it relies on `VIEW ANY DEFINITION` to see every database's files.

Lab proof 22 (`lab/seed-growth.sql`, `lab/assert-growth.py`) plants a database with 1 GB files: a
data file with 1 MB growth, a data file with 63 MB growth and a log with 1 MB growth, plus controls
with 64 MB growth, 10% growth, a 1023 MB size, growth 0, and data and log files already at their max
size. The assert reads `sys.master_files` as sa and checks that the reader's S48 rows are exactly
what the rule predicts, every column compared. The 2 TB log limit branch has offline tests only.

The sample report shows the lab result: S48 lists exactly the 1 MB data file, the 63 MB data file
and the 1 MB log in `GrowthSmall`, and none of the controls.

<a id="s49"></a>

### S49: SQL Agent proxies for CmdExec, PowerShell or ActiveScripting granted outside sysadmin

S49 (medium) reads the SQL Agent proxy tables in `msdb`
([`sysproxies`](https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysproxies-transact-sql),
[`sysproxysubsystem`](https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysproxysubsystem-transact-sql),
[`sysproxylogin`](https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysproxylogin-transact-sql))
plus
[`sys.credentials`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-credentials-transact-sql)
and lists each enabled proxy that may run Operating System (CmdExec), PowerShell or ActiveScripting
job steps (subsystem ids 3, 12 and 2 in
[`sp_grant_proxy_to_subsystem`](https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-grant-proxy-to-subsystem-transact-sql)),
one row per recorded grantee other than the `sysadmin` role and logins that are its direct members:
other logins, other fixed server roles and any `msdb` role (`public` included).

Only direct members are excluded, so a login that is sysadmin through a Windows group or a nested
server role is still listed. A listed principal also needs an Agent role in `msdb`
(`SQLAgentUserRole` or higher) to create a job step that uses the proxy ([Create a SQL Server Agent
proxy](https://learn.microsoft.com/ssms/agent/create-a-sql-server-agent-proxy)); S49 does not read
that membership, so a row is a recorded grant, not proof that the principal can run a step.

Each row shows the grantee's exact SID in `grantee_sid` (compare keys on it, never on the name), and
a grantee whose principal no longer exists is shown as `(principal not found)`, never dropped. Each
row shows the credential name and identity only: no secret is readable from any catalog view. The
proxy tables are readable only by sysadmin, so `sql/grant-reader.sql` grants column-level `SELECT`
on exactly the columns S49 reads (never `description` or `user_sid`); without those grants S49
errors and is listed as not run, never clean.

Without `VIEW ANY DEFINITION` logins and credentials are hidden, so S49 is stored as not judged. On
Linux these Agent subsystems are not supported, so every row says so. S49 does not read job steps or
test the credential.

Lab proof 23 (`lab/seed-proxies.sql`, `lab/assert-proxies.py`) plants a credential and an enabled
CmdExec and PowerShell proxy granted to a disabled low-privilege login and an `msdb` role (both must
be listed), and to the `sysadmin` role (not listed), plus controls: a proxy with no grantee, a
disabled proxy and a Snapshot-only proxy, both granted to the same login. The seed checks the exact
(proxy, type, SID) grantee set in both directions, so each control rests on its own row.

It plants no grant to `sa`: SQL Server refuses to grant a proxy to a sysadmin member (members of
sysadmin can use any proxy anyway), so the direct-member exclusion is tested offline only. The Linux
container may not register these subsystems, so the seed writes the subsystem rows directly when
`sp_grant_proxy_to_subsystem` refuses (lab only; it proves the metadata read, not that a step can
run).

The sample report shows the lab result: S49 lists the two `LabProxyCmd` grants (the `msdb` role and
the login), with the Linux note.

<a id="s50"></a>

### S50: Contained database authentication on, or partially contained databases

S50 (low) reads the [`contained database
authentication`](https://learn.microsoft.com/sql/database-engine/configure-windows/contained-database-authentication-server-configuration-option)
server option in `sys.configurations` and `containment` in `sys.databases`. It lists one `(server
option)` row when the option is on in use or configured on (a `note` says when the two differ and
the change waits for `RECONFIGURE`), and one row per database whose containment is not `NONE`. In a
contained database, users with passwords sign in at the database, without a server login.

Microsoft's [security best practices for contained
databases](https://learn.microsoft.com/sql/relational-databases/databases/security-best-practices-with-contained-databases)
say users with `ALTER ANY USER` there (for example `db_owner` and `db_accessadmin` members) can
grant access to the instance without the server administrators. A database row with the option off
in use says contained users cannot connect now but can once it is turned on. S50 reads settings
only: it does not list contained users or prove that anyone uses them.

If the option has no `sys.configurations` row, or a database has files in `sys.master_files` but no
`sys.databases` row the reader can see, S50 returns an `unknown` row and is stored as a check error
(not judged), never a pass.

The Fix changes nothing until the owners decide: it warns that turning the option off disables
contained authentication in every contained database, records the contained users and `ALTER ANY
USER` holders first, suggests turning the option off only when no database is contained (while one
is, Microsoft documents `RECONFIGURE WITH OVERRIDE`, which the Fix treats as a separate
owner-approved, instance-wide authentication change, never routine cleanup), and lists Microsoft's
mitigations (Windows authentication, no contained user named like a login, guest disabled elsewhere,
`AUTO_CLOSE` off, protected database and backup files, the contained database authentication audit
action groups).

Lab proof 24 (`lab/seed-contained.sql`, `lab/assert-contained.py`) turns the option on in the
throwaway container and creates `ContainPartial` (`PARTIAL`) and the control `ContainNone` (`NONE`).
The assert reads the option and every database's containment as sa and checks that the reader's S50
rows are exactly what the rule predicts, every column compared. The pending-`RECONFIGURE` and
not-judged branches have offline tests only.

The sample report shows the lab result: S50 lists the `(server option)` row (on) and
`ContainPartial` (`PARTIAL`); the `ContainNone` control is not listed.

<a id="s51"></a>

### S51: Default trace turned off, or waiting for RECONFIGURE

S51 (low) reads the [`default trace
enabled`](https://learn.microsoft.com/sql/database-engine/configure-windows/default-trace-enabled-server-configuration-option)
server option in `sys.configurations` (which the reader already reads; no new grant). It returns at
most one row: when the option is `0` in use, or when the configured value differs from the value in
use (a `note` says whether the change turns the trace on or stops it at the next `RECONFIGURE`). The
default is `1`. The default trace is SQL Server's built-in log of configuration changes, object
creates and drops, file growth and similar events, which many DBA tools and incident reviews read.

If the option has no `sys.configurations` row, S51 returns an `unknown` row and is stored as a check
error (not judged), never a pass. Microsoft marks the default trace as deprecated and recommends
Extended Events, so the Fix first asks the owner why it is off and accepts an Extended Events
replacement as a valid reason; to turn it back on, it records the current values, uses
`sp_configure` (an advanced option) and `RECONFIGURE` in an agreed window (no restart needed) and
sets `show advanced options` back. S51 reads settings only: it does not read `sys.traces` (that
needs `ALTER TRACE`), so it does not prove the trace is running, and it does not read the trace
files.

Lab proof 25 (`lab/seed-dtrace.sql`, `lab/assert-dtrace.py`) turns the option off in the throwaway
container; the assert reads the option as sa and checks that the reader's S51 row is exactly what
the rule predicts, every column compared. The pending-`RECONFIGURE` and not-judged branches have
offline tests only.

The sample report shows the lab result: with the default trace turned off, S51 lists one row (0 in
use and configured).

<a id="s52"></a>

### S52: Cross-database ownership chaining on for the instance, or for user databases

S52 (medium) reads the [`cross db ownership
chaining`](https://learn.microsoft.com/sql/database-engine/configure-windows/cross-db-ownership-chaining-server-configuration-option)
server option in `sys.configurations` and `is_db_chaining_on` in `sys.databases` (both already read
by the reader; no new grant).

It lists one `(server option)` row when the option is on in use or configured on (a `note` says when
the two differ and the change waits for `RECONFIGURE`), and one row per user database with
[`DB_CHAINING`](https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options)
on. master, tempdb and msdb (database ids 1, 2 and 4) have it on by design and are skipped.

Microsoft says that with the server option on, every user database can take part whatever its own
setting, and that a local database user with elevated privileges can exploit ownership chaining to
escalate permissions and potentially gain `sysadmin`; it recommends keeping the option off for the
instance and turning chaining on only for the trusted, related databases that need it.

If the option has no `sys.configurations` row, or a database has files in `sys.master_files` but no
`sys.databases` row the reader can see, S52 returns an `unknown` row and is stored as a check error
(not judged), never a pass.

The Fix changes nothing until the owners decide: it warns that turning chaining off can break
procedures, views and functions that read another database through a chain, follows Microsoft's
advice to test every application first, records the current values, asks who owns each listed
database (S33) and who can create objects in it, reviews it with `TRUSTWORTHY` (S04), and only then
turns the server option or a database's `DB_CHAINING` off in an agreed window. S52 reads settings
only: it does not list the objects or chains that use them.

Lab proof 26 (`lab/seed-xdbchain.sql`, `lab/assert-xdbchain.py`) creates `ChainOn` (`DB_CHAINING
ON`) and the control `ChainOff` (`OFF`) in the throwaway container and leaves the server option at
its default `0`. The assert reads the option and every database's chaining setting as sa and checks
that the reader's S52 rows are exactly what the rule predicts, every column compared: `ChainOn`
listed, `ChainOff`, master, tempdb and msdb not. The server-option and not-judged branches have
offline tests only.

The sample report shows the lab result: S52 lists `ChainOn` only.

<a id="s53"></a>

### S53: Stored procedures in master marked to run at every service start

S53 (medium) lists every stored procedure in `master` marked to run at every service start with
[`sp_procoption`](https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-procoption-transact-sql)
(`is_auto_executed = 1` in `master.sys.procedures`), with its schema, object id and create/modify
dates, plus the [`scan for startup
procs`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-scan-for-startup-procs-server-configuration-option)
option in use and configured.

It reads only catalog metadata the reader already sees (no new grant) and never reads the procedure
body. Microsoft says such a procedure runs every time the instance starts with the same permissions
as `sysadmin` members, and only `sysadmin` members can mark one, so a startup procedure nobody can
explain is a common place to hide persistence. The `note` says whether the procedure runs at the
next start (option configured `1`) or stays dormant while the option is `0`; marking the first
procedure sets the option to `1` on its own, and it takes effect at the next service start.

Catalog views hide what a login cannot see, so S53 returns an `unknown` row, stored as a check error
(not judged) and never a pass, when the reader lacks effective `VIEW ANY DEFINITION`, lacks `VIEW
DEFINITION` on `master` or its `dbo` schema, when `master.sys.database_permissions` shows any `VIEW
DEFINITION` or `CONTROL` deny on the database, a schema or an object (any grantee, to stay on the
safe side), or when the option has no `sys.configurations` row. An object-level deny whose
permission row is also hidden from the reader cannot be detected.

The Fix changes nothing at once: it asks for the owner and purpose, keeps the evidence (an
administrator scripts the definition; the report never reads it), compares the dates with change
records and the error log, reviews `sysadmin` membership, and only after the owners agree unmarks
the procedure with `sp_procoption ... 'off'` before changing or dropping it. Setting the option to
`0` alone leaves the mark in place.

Lab proof 27 (`lab/seed-startup.sql`, `lab/assert-startup.py`) creates the no-op
`master.dbo.lab_s53_startup` marked `startup` and the unmarked control `lab_s53_plain` in the
throwaway container, which never restarts, so the procedure never runs. The assert reads the option
and every startup procedure in `master` as sa and checks that the reader's S53 rows are exactly what
the rule predicts, every column compared: `lab_s53_startup` listed, `lab_s53_plain` not. The
not-judged branches have offline tests only.

The sample report shows the lab result: S53 lists `dbo.lab_s53_startup` only.

<a id="s54"></a>

### S54: Single-use plans fill the plan cache while optimize for ad hoc workloads is off

S54 (low) reads the [`optimize for ad hoc
workloads`](https://learn.microsoft.com/sql/database-engine/configure-windows/optimize-for-ad-hoc-workloads-server-configuration-option)
option and
[`sys.dm_exec_cached_plans`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-exec-cached-plans-transact-sql)
once. It lists one row when the option is `0` in use and single-use ad hoc compiled plans
(`usecounts = 1`, `objtype` `Adhoc`, `cacheobjtype` `Compiled Plan`) hold at least 512 MB and at
least 25% of all plan cache bytes in that view.

Exact bytes decide; the row shows the option in use and configured, single-use MB, total plan cache
MB, the percent and the plan count. Prepared plans are not counted: `usecounts = 1` on a prepared
plan does not show that the statement ran only once, and Microsoft describes the option for
workloads with many single-use ad hoc batches. It is a point-in-time read (the cache changes all the
time and empties at restart).

Permissions: SQL Server 2019 and earlier need `VIEW SERVER STATE` for `sys.dm_exec_cached_plans`;
SQL Server 2022 and later need `VIEW SERVER PERFORMANCE STATE`, which `VIEW SERVER STATE` implies
([GRANT Server
Permissions](https://learn.microsoft.com/sql/t-sql/statements/grant-server-permissions-transact-sql)).
The reader already holds `VIEW SERVER STATE`, so S54 needs no new grant. With no
`sys.configurations` row for the option, S54 returns an `unknown` row, stored as a check error (not
judged), never a pass.

The Fix is conditional: read again at a busy time, agree any change with the workload owner, record
the current value, and note that the option affects only new plans and hides the cached plan of
single-use queries; it never advises clearing the plan cache.

Lab proof 28 (`lab/seed-plancache.sql`, `lab/assert-plancache.py`) runs 5,000 distinct single-use ad
hoc batches in the throwaway container. The lab's single-use ad hoc plans stay far below 512 MB, so
the assert does not expect a row: it runs S54's own SQL as sa with both thresholds set to 0 (the
only text change), checks that the planted batches are counted, and checks that the reader's S54
result is exactly what sa's numbers predict under the shipped thresholds (no row here). The
threshold logic itself has offline tests only (both boundaries to the byte).

The sample report shows the lab result: S54 lists no row (single-use plans were 282 MB, 41% of a 682
MB cache, below the 512 MB floor).

<a id="s55"></a>

### S55: Backup checksum default off, or waiting for RECONFIGURE

S55 (low) reads the [`backup checksum
default`](https://learn.microsoft.com/sql/database-engine/configure-windows/backup-checksum-default)
server option in `sys.configurations` (which the reader already reads; no new grant). It returns at
most one row: when the option is `0` in use (the default), or when the configured value differs from
the value in use (a `note` says whether the change turns the default on or off at the next
`RECONFIGURE`).

With the option off, a `BACKUP` that says neither `CHECKSUM` nor `NO_CHECKSUM` may skip
page-checksum verification: compressed backups use `CHECKSUM` by default, and trace flag 3023, which
S55 does not read, also turns backup checksums on
([BACKUP](https://learn.microsoft.com/sql/t-sql/statements/backup-transact-sql), [Enable or disable
backup
checksums](https://learn.microsoft.com/sql/relational-databases/backup-restore/enable-or-disable-backup-checksums-during-backup-or-restore-sql-server)).

Microsoft names log shipping and maintenance-plan backups as tools that do not expose the option, so
the server default gives them a checksum default. An explicit `NO_CHECKSUM` overrides the option,
and a job that already says `WITH CHECKSUM` does not need it: the row is a server default, not proof
that any backup lacks a checksum (S26 reads `has_backup_checksums` for the last full backup of each
database).

If the option has no `sys.configurations` row, S55 returns an `unknown` row, stored as a check error
(not judged), never a pass.

The Fix asks the backup owner first, notes the cost (Microsoft says checksums can affect workload
and backup throughput) and the error 3043 stop on a bad page, records the current value, then uses
`sp_configure` and `RECONFIGURE` in an agreed window (the setting takes effect immediately); it says
a backup checksum does not replace a restore test or `DBCC CHECKDB`.

Lab proof 29 (`lab/assert-bcdefault.py`) needs no seed, because the option belongs to the server and
the lab never changes it: on a fresh container the option is `0`, so the reader must list the one
`off` row, and the assert reads the option as sa and checks that every column of the reader's row
matches. The pending-`RECONFIGURE` and not-judged branches have offline tests only.

The sample report shows the lab result: S55 lists one row (0 in use, 0 configured).

<a id="s56"></a>

### S56: Risky legacy engine settings (priority boost, fiber mode, worker threads, affinity)

S56 (medium) reads seven server options in `sys.configurations` (which the reader already reads; no
new grant): [`priority
boost`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-priority-boost-server-configuration-option),
[`lightweight
pooling`](https://learn.microsoft.com/sql/database-engine/configure-windows/lightweight-pooling-server-configuration-option)
(fiber mode), [`max worker
threads`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-max-worker-threads-server-configuration-option),
[`affinity
mask`](https://learn.microsoft.com/sql/database-engine/configure-windows/affinity-mask-server-configuration-option),
[`affinity I/O
mask`](https://learn.microsoft.com/sql/database-engine/configure-windows/affinity-input-output-mask-server-configuration-option)
and, where present, the two `affinity64` masks.

All default to `0`. It lists one row per option whose value in use is not `0`, or whose configured
value differs from the value in use, with the value in use, the configured value, the default and a
`pending` column that says whether the change waits for `RECONFIGURE` or, for a static option
(`is_dynamic` = 0), a service restart.

The check is medium, and a `concern` column ranks each row: medium for `priority boost` (Microsoft
says it can interfere with smooth server functioning and is deprecated) and `lightweight pooling`
(Microsoft recommends avoiding fiber mode in any version because of known stability and
compatibility issues), low for `max worker threads` and the affinity masks (Microsoft says the
defaults are best for most systems and calls affinity a specialized setting).

If one of the five core options has no `sys.configurations` row, S56 returns an `unknown` row,
stored as a check error (not judged), never a pass. S56 does not read the schedulers or process
affinity set by `ALTER SERVER CONFIGURATION`.

The Fix asks the server owner why each option was set first (some are set on Microsoft Support
advice or to share a host), records the current values, changes one option at a time in an agreed
window, and plans the restart a static option needs.

Lab proof 30 (`lab/seed-workers.sql`, `lab/assert-legacyopts.py`) configures `max worker threads` to
512 on the throwaway container, reads all seven options as sa and checks that every column of the
reader's rows matches; the lab never sets `priority boost` or `lightweight pooling`, so those and
the affinity rows stay at `0` as controls and their branches have offline tests only.

The sample report shows the lab result: S56 lists `max worker threads` only (512 in use and
configured).

<a id="s57"></a>

### S57: More surface-area options on (external scripts, Database Mail, remote access, PolyBase)

S57 (low) reads four more surface-area options in `sys.configurations` (which the reader already
reads; no new grant) that S34 does not cover: [`external scripts
enabled`](https://learn.microsoft.com/sql/database-engine/configure-windows/external-scripts-enabled-server-configuration-option),
[`Database Mail
XPs`](https://learn.microsoft.com/sql/database-engine/configure-windows/database-mail-xps-server-configuration-option),
[`remote
access`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-remote-access-server-configuration-option)
and, where present, [`polybase
enabled`](https://learn.microsoft.com/sql/relational-databases/polybase/polybase-installation).

It lists one row per option that is on in use or configured on, with the value in use, the
configured value, the default (`1` for `remote access`, `0` for the others) and a `pending` column
that says whether a change waits for `RECONFIGURE` or, for a static option (`is_dynamic` = 0, such
as `remote access`), a service restart. Each option may be on by design, so the notes and the Fix
are conditional.

The check is low, and a `concern` column ranks each row: medium for `external scripts enabled`
(callers with permission can run R, Python or other language scripts from T-SQL when Machine
Learning Services or Language Extensions is installed), low for the others.

Most servers list `remote access`, because it is on by default; Microsoft says it is deprecated and
will be removed in a future version; it also affects linked servers (`sp_addlinkedserver`), so the
Fix keeps it on while linked servers, log shipping status reports or the LSAlert job use it, and
treats turning it off as an owner-reviewed, tested change that needs a restart.

If `Database Mail XPs` or `remote access` has no `sys.configurations` row, S57 returns an `unknown`
row, stored as a check error (not judged), never a pass; `external scripts enabled` (SQL Server
2016+) and `polybase enabled` (SQL Server 2019+) are optional. S57 does not read who calls these
features, the mail configuration, linked servers or external data sources.

Lab proof 31 (`lab/seed-dbmailxps.sql`, `lab/assert-surface2.py`) turns `Database Mail XPs` on in
the throwaway container (no mail profile or message is created), reads all four options as sa and
checks that every column of the reader's rows matches; `remote access` is listed as the container
has it, and the lab never turns on `external scripts enabled` or `polybase enabled`, so those stay
off as controls and their branches have offline tests only.

The sample report shows the lab result: S57 lists `Database Mail XPs` and `remote access` only.

<a id="s58"></a>

### S58: Server default fill factor below 100, or a change waiting for a restart

S58 (low) reads the [`fill factor
(%)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-fill-factor-server-configuration-option)
server option in `sys.configurations` (which the reader already reads; no new grant). It returns at
most one row: when the value in use or the configured value is not `0` or `100`. Microsoft says the
default `0` and `100` are the same in all respects (leaf pages filled to capacity; [Specify fill
factor for an
index](https://learn.microsoft.com/sql/relational-databases/indexes/specify-fill-factor-for-an-index)),
so a `0`/`100` swap is not listed.

The row shows the value in use, the configured value, the default `0`, a `pending` column read from
`is_dynamic` (the option is static: Microsoft says the server must be restarted before a new value
takes effect) and a `note`. A lower server default applies to each new index created without its own
`FILLFACTOR`, so it can leave free space on each leaf page and need more pages, reads and memory; it
may be set on purpose, so the wording is conditional.

A rebuild that does not name `FILLFACTOR` keeps the index's stored fill factor ([ALTER
INDEX](https://learn.microsoft.com/sql/t-sql/statements/alter-index-transact-sql)), so the default
does not change existing indexes.

The Fix asks the owner first, names per-index `FILLFACTOR` as the usual tool, reads
`sys.indexes.fill_factor` before a change, records the current value, and plans the restart with the
owner; it says the change does not rewrite existing pages or change existing indexes, and that
changing an index's fill factor is a separate, owner-approved rebuild.

If the option has no `sys.configurations` row, S58 returns an `unknown` row, stored as a check error
(not judged), never a pass. S58 does not read per-index fill factors, page splits or page density.

Lab proof 32 (`lab/seed-fillfactor.sql`, `lab/assert-fillfactor.py`) configures `90` in the
throwaway container; the lab never restarts, so `0` stays in use and the reader must list one row
waiting for a service restart. The assert reads the option as sa and checks that every column of the
reader's row matches. The below-100-in-use branches need a restart and have offline tests only.

The sample report shows the lab result: S58 lists one row (0 in use, 90 configured, waiting for a
restart).

<a id="s59"></a>

### S59: Delayed durability forced or allowed, or legacy automatic checkpoints, in user databases

S59 (medium) reads `delayed_durability` and `target_recovery_time_in_seconds` in
[`sys.databases`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
(which the reader already reads; no new grant) for each ONLINE user database (`database_id` above 4,
database snapshots skipped). It returns one row per database and setting: `DELAYED_DURABILITY =
FORCED` (concern medium), `ALLOWED` (concern low; only transactions that ask for it are delayed
durable) and target recovery time `0` (concern low). The default `DISABLED` and any target above 0
are not listed.

[Control transaction
durability](https://learn.microsoft.com/sql/relational-databases/logs/control-transaction-durability)
says delayed durable commits that are not yet written to disk are lost on a crash and on a planned
shutdown or restart (cross-database and distributed transactions and writes to change-tracked tables
stay fully durable even under `FORCED`), that availability group and mirroring secondaries get no
durability guarantee for them, and that log backups and log shipping carry only transactions already
written to disk.

[Database
checkpoints](https://learn.microsoft.com/sql/relational-databases/logs/database-checkpoints-sql-server)
says indirect checkpoints are the default for databases created on SQL Server 2016 and later ([60
seconds](https://learn.microsoft.com/sql/relational-databases/logs/change-the-target-recovery-time-of-a-database-sql-server));
target `0` means automatic checkpoints paced by the server `recovery interval` option, which
databases from older versions keep. Both may be deliberate, so the wording is conditional.

The Fix asks the owner first, records the current value, tests with the owner, and only then changes
it in an agreed window; it says full durability can slow a write-heavy workload, that `ALLOWED` code
must be found first, that a scheduled `sys.sp_flush_log` hardens only the commits made before each
call if the owner keeps delayed durability, and that Microsoft warns indirect checkpoints can add
write load.

Databases that are not ONLINE are not judged (S41 lists them). An ONLINE user database with a NULL
or undocumented value (for example closed by `AUTO_CLOSE`), or databases with files in
`sys.master_files` but no `sys.databases` row the reader can see, give an `unknown` row, stored as a
check error (not judged), never a pass. S59 does not read which transactions use delayed durability,
the `recovery interval` option or actual recovery times.

Lab proof 33 (`lab/seed-durability.sql`, `lab/assert-durability.py`) plants DurForced (FORCED),
DurAllowed (ALLOWED), LegacyCkpt (target `0`) and the DurControl control (defaults) in the throwaway
container, with no server option change and no `RECONFIGURE`. The assert reads every database's
settings as sa and checks that every column of the reader's rows matches; it does not cover the
not-judged branches. On 2027-01-01 two of these gave the expected answers in one lab run each on SQL
Server 2017, 2019, 2022 and 2025 (Linux containers): a database closed by `AUTO_CLOSE`, and databases
that the login cannot see. That run has no recorded lab proof. Undocumented values have offline tests
only.

The sample report shows the lab result: S59 lists `DurAllowed`, `DurForced` and `LegacyCkpt` only.

<a id="s60"></a>

### S60: Forced parameterization or row versioning (snapshot isolation, read committed snapshot) in user databases

S60 (low) reads `is_parameterization_forced`, `snapshot_isolation_state` and
`is_read_committed_snapshot_on` in
[`sys.databases`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
(which the reader already reads; no new grant) for each ONLINE user database (`database_id` above 4,
database snapshots skipped). It returns one row per database and setting: `PARAMETERIZATION FORCED`,
`ALLOW_SNAPSHOT_ISOLATION` ON, PENDING_ON or PENDING_OFF, and `READ_COMMITTED_SNAPSHOT` ON. The
defaults (`SIMPLE`, OFF, OFF) are not listed.

All three are often deliberate, so the wording is conditional and every row is low: the row makes
the setting visible, it is not a defect. [Forced
parameterization](https://learn.microsoft.com/sql/relational-databases/query-processing-architecture-guide#forced-parameterization)
can cut compilations, but eligible literals become parameters (Microsoft lists exceptions), so the
optimizer can pick plans that suit some values badly and is less likely to use indexed views or
indexes on computed columns.

[Row
versioning](https://learn.microsoft.com/sql/relational-databases/sql-server-transaction-locking-and-row-versioning-guide)
keeps row versions in the version store in `tempdb`, or in the database itself when accelerated
database recovery (ADR) is on, so the Fix says to watch that space and long-running transactions.

The Fix asks the owner first, never turns a setting off as routine cleanup, names a `TEMPLATE` plan
guide as a per-query alternative, and says that turning snapshot isolation off makes `SNAPSHOT`
transactions fail and that turning read committed snapshot off brings back shared-lock blocking and
[needs the only connection in the
database](https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options).

Databases that are not ONLINE are not judged (S41 lists them). An ONLINE user database with a NULL
or undocumented value (for example closed by `AUTO_CLOSE`), or databases with files in
`sys.master_files` but no `sys.databases` row the reader can see, give an `unknown` row, stored as a
check error (not judged), never a pass. S60 does not read which sessions use these isolation levels,
plan quality or version store size.

Lab proof 34 (`lab/seed-versioning.sql`, `lab/assert-versioning.py`) plants ParamForced (`FORCED`),
SnapAllow (`ALLOW_SNAPSHOT_ISOLATION` ON), RcsiOn (`READ_COMMITTED_SNAPSHOT` ON) and the VerControl
control (defaults) in the throwaway container, with no server option change and no `RECONFIGURE`.
The assert reads every database's settings as sa and checks that every column of the reader's rows
matches; the PENDING states and not-judged branches have offline tests only.

The sample report shows the lab result: S60 lists `ParamForced`, `RcsiOn` and `SnapAllow` only.

<a id="s61"></a>

### S61: Change data capture or replication (publication, merge publication, distribution) in user databases

S61 (low) reads `is_cdc_enabled`, `is_published`, `is_merge_published`, `is_distributor` and
`log_reuse_wait_desc` in
[`sys.databases`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
(which the reader already reads; no new grant) for each ONLINE user database (`database_id` above 4,
database snapshots skipped). It returns one row per database and feature: `change data capture`,
`publication` (transactional or snapshot), `merge publication` and `distribution database`, each
with the database's `log_reuse_wait_desc`.

`is_subscribed` is not read: Microsoft documents that the column is not used and always returns 0,
so S61 does not list subscriber databases. These features are usually deliberate, so the wording is
conditional and every row is low: the row makes the feature visible, it is not a defect. [Change
data
capture](https://learn.microsoft.com/sql/relational-databases/track-changes/about-change-data-capture-sql-server)
keeps the log truncation point from advancing until the capture process has read the changes marked
for capture, even in SIMPLE recovery.

That process is the CDC capture job, or the Log Reader Agent when transactional replication also
runs; enabling CDC on the database alone, with no captured table, need not create a capture job.
Transactional replication holds log records until the Log Reader Agent reads them; merge and
snapshot replication do not hold the log this way. If the capture process stops, the log can keep
growing and `log_reuse_wait_desc` shows `REPLICATION`. `log_reuse_wait_desc` is the reason recorded
at the last checkpoint, not current pressure (D10 flags log space held per database).

The Fix asks the owner first, says to confirm the capture process (CDC capture job or Log Reader
Agent), the Log Reader Agent or the distribution cleanup job are running (`sys.sp_cdc_help_jobs`
lists job configuration only, needs db_owner in that database, and does not show whether a job is
running), and never to disable CDC (which drops its change tables), remove replication, mark
transactions as replicated (`sp_repldone`) or switch the recovery model just to free log space.

Databases that are not ONLINE are not judged (S41 lists them). An ONLINE user database with a NULL
or undocumented flag (for example closed by `AUTO_CLOSE`), or databases with files in
`sys.master_files` but no `sys.databases` row the reader can see, give an `unknown` row, stored as a
check error (not judged), never a pass. S61 does not read job status, agent history, latency or log
size.

Lab proof 38 (`lab/seed-cdc.sql`, `lab/assert-cdc.py`) plants CdcOn (`sys.sp_cdc_enable_db`, no
table enabled, so no Agent job is needed) and the CdcControl control in the throwaway container; the
seed fails loudly if `sys.sp_cdc_enable_db` does not take effect. sa reads every database's flags
just before and just after the reader's run; if any flag or `log_reuse_wait_desc` of a listed
database differs between the two reads, the assert reports INCONCLUSIVE (exit 4, not evidence)
instead of comparing, otherwise it checks that every column of the reader's rows matches.
Publication, merge publication and distribution database flags need a configured distributor, so
they and the not-judged branches have offline tests only.

The sample report shows the lab result: S61 lists `CdcOn` only.

<a id="s62"></a>

### S62: Asynchronous statistics update (AUTO_UPDATE_STATISTICS_ASYNC) on in user databases

S62 (low) reads `is_auto_update_stats_async_on` and `is_auto_update_stats_on` in
[`sys.databases`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
(which the reader already reads; no new grant) for each ONLINE user database (`database_id` above 4,
database snapshots skipped). It returns one row per database with `AUTO_UPDATE_STATISTICS_ASYNC` ON:
value ON, or ON (no effect) when `AUTO_UPDATE_STATISTICS` is OFF (Microsoft says the async option
then does nothing; D12 lists that database).

The option is OFF by default and is often deliberate, so the wording is conditional and every row is
low: the row makes the setting visible, it is not a defect. With [asynchronous statistics
update](https://learn.microsoft.com/sql/relational-databases/statistics/statistics) queries can
compile with out-of-date statistics while a background request updates them.

The Fix asks the owner first, never turns the setting off as routine cleanup, suggests updating
statistics after large data changes before changing the option, and repeats Microsoft's advice to
set the async option OFF before using `SINGLE_USER` ([ALTER DATABASE SET
options](https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options)).

Databases that are not ONLINE are not judged (S41 lists them). An ONLINE user database with a NULL
or undocumented value, or databases with files in `sys.master_files` but no `sys.databases` row the
reader can see, give an `unknown` row, stored as a check error (not judged), never a pass. S62 does
not read statistics or their age.

Lab proof 35 (`lab/seed-asyncstats.sql`, `lab/assert-asyncstats.py`) plants StatsAsync (async ON),
AsyncNoEff (`AUTO_UPDATE_STATISTICS` OFF, async ON) and the AsyncControl control (async OFF) in the
throwaway container, with no server option change and no `RECONFIGURE`. The assert reads every
database's settings as sa, requires that only the two seeded databases have the option ON, and
checks that every column of the reader's rows matches; the not-judged branches have offline tests
only.

The sample report shows the lab result: S62 lists `AsyncNoEff` and `StatsAsync` only.

<a id="s63"></a>

### S63: AUTO_CREATE_STATISTICS OFF or RECURSIVE_TRIGGERS ON in user databases

S63 (medium) reads `is_auto_create_stats_on` and `is_recursive_triggers_on` in
[`sys.databases`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql)
(which the reader already reads; no new grant) for each ONLINE user database (`database_id` above 4,
database snapshots skipped). It lists only values that differ from the defaults, so a clean server
lists nothing.

One row per database and setting: `AUTO_CREATE_STATISTICS` OFF (concern medium; the default is ON,
and [ALTER DATABASE SET
options](https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options)
says OFF can cause suboptimal query plans and degraded query performance) and `RECURSIVE_TRIGGERS`
ON (concern low; the default is OFF, and an AFTER trigger can then fire itself again through its own
changes, which some designs rely on). One check has one severity, so the low rows sit under a medium
check and the concern column ranks each row.

The Fix asks the owner first and never turns either setting off or on as routine cleanup. It notes
that some vendors manage statistics themselves, and that turning `RECURSIVE_TRIGGERS` off prevents
only direct recursion of AFTER triggers ([Create nested
triggers](https://learn.microsoft.com/sql/relational-databases/triggers/create-nested-triggers)).

Databases that are not ONLINE are not judged (S41 lists them). An ONLINE user database with a NULL
or undocumented value, or databases with files in `sys.master_files` but no `sys.databases` row the
reader can see, give an `unknown` row, stored as a check error (not judged), never a pass. S63 does
not read statistics, triggers or the server `nested triggers` option.

Lab proof 36 (`lab/seed-autostats.sql`, `lab/assert-autostats.py`) plants NoAutoCreate
(`AUTO_CREATE_STATISTICS` OFF), RecTrig (`RECURSIVE_TRIGGERS` ON) and the AcsControl control
(defaults) in the throwaway container, with no server option change, no trigger and no
`RECONFIGURE`. The assert reads every database's settings as sa, requires that only the two seeded
databases differ from the defaults, and checks that every column of the reader's rows matches; the
not-judged branches have offline tests only.

The sample report shows the lab result: S63 lists `NoAutoCreate` and `RecTrig` only.

<a id="s64"></a>

### S64: Server tuning options away from their defaults (packet size, query governor, memory, connections)

S64 (medium) reads six server options in `sys.configurations` (which the reader already reads; no
new grant) and lists each one whose value in use differs from its documented default ([Server
configuration
options](https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server)),
or whose configured value differs from the value in use: [`network packet size
(B)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-network-packet-size-server-configuration-option)
(default `4096`), [`query governor cost
limit`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-query-governor-cost-limit-server-configuration-option)
(default `0`, off), [`query wait
(s)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-query-wait-server-configuration-option)
(default `-1`, 25 times the estimated query cost), [`min memory per query
(KB)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-min-memory-per-query-server-configuration-option)
(default `1024`), [`index create memory
(KB)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-index-create-memory-server-configuration-option)
(default `0`, self-configuring) and [`user
connections`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-user-connections-server-configuration-option)
(default `0`, the maximum 32,767).

Each row shows the value in use, the configured value, the default and a `pending` column that says
whether a change waits for `RECONFIGURE` or, for a static option such as `user connections`, a
service restart. These options are usually changed on purpose, so the note and Fix are conditional.
The `concern` column ranks each row: medium for `user connections` (at the cap, new connections get
an error until one closes), low for the rest. S56 (`priority boost`, `lightweight pooling`, `max
worker threads`, affinity) and S58 (`fill factor`) are not repeated.

If one of the six options has no `sys.configurations` row, S64 returns an `unknown` row, stored as a
check error (not judged), never a pass. S64 does not read the workload, connection counts, memory
grant waits or client packet sizes.

The Fix asks the owner why each option was set first, records the current values, tests against the
real workload, changes one option at a time in an agreed window, and plans the restart a static
option needs.

Lab proof 37 (`lab/seed-tuning.sql`, `lab/assert-tuning.py`) sets `network packet size` to 8192 and
configures `user connections` 500 on the throwaway container (static, and the lab never restarts, so
the default `0` stays in use and the row waits for a restart), reads all six options as sa and
checks that every column of the reader's rows matches. Query governor cost limit, query wait, min
memory per query and index create memory stay at their defaults as controls, so their branches and
an in-use `user connections` cap have offline tests only.

The sample report shows the lab result: S64 lists `network packet size (B)` and `user connections`
only.

<a id="s65"></a>

### S65: Blocked process threshold on (under 5 seconds is not recommended), or a change waiting

S65 (medium) reads the server option [`blocked process threshold
(s)`](https://learn.microsoft.com/sql/database-engine/configure-windows/blocked-process-threshold-server-configuration-option)
in `sys.configurations` (which the reader already reads; no new grant). The option accepts 0 to
86,400 seconds; the default `0` produces no blocked process reports. S65 lists one row when the
value in use or the configured value is not `0`, with the value in use, the configured value, the
default and a `pending` column that says whether a change waits for `RECONFIGURE` (the option is
dynamic).

The `concern` column ranks the row: medium when either value is 1 to 4 seconds, because Microsoft's
best-practice rule ([Increase or disable blocked process
threshold](https://learn.microsoft.com/sql/relational-databases/policy-based-management/increase-or-disable-blocked-process-threshold))
asks for `0` or 5 seconds or more and low values can greatly increase the number of reports; low
when neither value is 1 to 4 seconds (5 seconds or more, or `0` with the other value 5 or more).

Reports are on only when the value in use is not `0`, and are then usually wanted, for example by an
Extended Events session, a trace or an alert that collects the [blocked process
report](https://learn.microsoft.com/sql/relational-databases/event-classes/blocked-process-report-event-class).
The note and Fix are conditional: the Fix asks the owner what collects the reports before any
change, records the current values, and never turns reporting off unless the owner confirms nothing
uses it. S56, S58 and S64 options are not repeated.

If the option has no `sys.configurations` row, or a value outside 0 to 86,400, S65 returns an
`unknown` row, stored as a check error (not judged), never a pass. S65 does not read Extended Events
sessions, traces, alerts or current blocking.

Lab proof 39 (`lab/seed-bpt.sql`, `lab/assert-bpt.py`) sets the threshold to 3 seconds on the
throwaway container, reads the option as sa and checks that every column of the reader's row
matches; the 5-or-more, pending and not-judged branches have offline tests only.

The sample report shows the lab result: S65 lists one row (3 seconds in use and configured).

<a id="s66"></a>

### S66: Min server memory set (near max server memory is not recommended), or cursor threshold changed

S66 (medium) reads the server options [`min server memory (MB)` and `max server memory
(MB)`](https://learn.microsoft.com/sql/database-engine/configure-windows/server-memory-server-configuration-options)
and [`cursor
threshold`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-cursor-threshold-server-configuration-option)
in `sys.configurations` (which the reader already reads; no new grant).

It lists one row per option that is away from its default or has a change waiting for `RECONFIGURE`
(both options are dynamic), with the value in use, the configured value, the default and a `pending`
column. The min server memory default is `0`; Microsoft notes that the value in use may show `8` or
`16` for it, so S66 treats a configured `0` with `0`, `8` or `16` in use as the default (any other
configured value is judged as set, even when `8` or `16` is in use). The min server memory row also
shows max server memory in use and configured (a configured `0` there means the default).

The `concern` column ranks the row: medium when the minimum in use or configured is equal to or
within 10% of max server memory in use or configured, because Microsoft does not recommend setting
the two the same or near the same: if applied and reached, SQL Server does not free memory below the
minimum unless the value is lowered, so it can give back little memory (S66 does not measure memory
pressure); low otherwise, since a minimum well below the maximum is often deliberate (for example on
a virtual machine or with several instances). The 10% margin is this kit's reading of "near", not a
Microsoft number.

Cursor threshold rows are low: the option affects API server cursors only (SQL Server does not build
Transact-SQL cursors asynchronously), `0` builds every keyset asynchronously, and Microsoft says not
to set it too low. The note and Fix are conditional and ask the owner first; they never set an
option without recording its current value. S39 (max server memory with locked pages), S56, S58, S64
and S65 options are not repeated.

If one of the three options has no `sys.configurations` row, or a value outside its documented
range, S66 returns an `unknown` row, stored as a check error (not judged), never a pass. S66 does
not read memory use, memory pressure, the virtualization host or cursor workloads.

Lab proof 40 (`lab/seed-minmem.sql`, `lab/assert-minmem.py`) sets min server memory to 512 MB and
cursor threshold to 1000 on the throwaway container (max server memory stays at the default), reads
the three options as sa and checks that every column of the reader's rows matches; the near-max
(medium), pending, cursor threshold 0 and not-judged branches have offline tests only.

The sample report shows the lab result: S66 lists `cursor threshold` and `min server memory (MB)`
only.

<a id="s67"></a>

### S67: User options set (default SET options changed), or remote query timeout off (0)

S67 (medium) reads the server options [`user
options`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-user-options-server-configuration-option)
and [`remote query timeout
(s)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-remote-query-timeout-server-configuration-option)
in `sys.configurations` (which the reader already reads; no new grant).

It lists `user options` when the value in use or the configured value is not the default `0`, and
`remote query timeout (s)` when either is `0` (the default is `600` seconds), with the value in use,
the configured value, the default and a `pending` column (both options are dynamic). The `concern`
column ranks the row. User options rows are medium: the option sets default `SET` options for new
connections, so query results, plan reuse and use of indexed views or filtered indexes can differ
from what applications expect, although a client driver or a `SET` statement can override each
default.

Microsoft notes that `IMPLICIT_TRANSACTIONS` in `user options` affects dblib connections only and
has no effect on ODBC or OLE DB connections. The `options_in_use` and `options_configured` columns
name every documented bit (Microsoft's table covers bits 1 to 16,384, and the documented range 0 to
32,767 holds only those bits). Remote query timeout rows are low: `0` means remote queries and
remote procedure calls this server sends never time out, unless a linked server sets its own `query
timeout` (`sp_serveroption`); it has no effect on queries the server receives.

The note and Fix are conditional and ask the owner first; they never set an option without recording
its current value. S56, S57, S58, S64, S65 and S66 options are not repeated.

If either option has no `sys.configurations` row, more than one row, or a value outside its
documented range, S67 returns an `unknown` row, stored as a check error (not judged), never a pass.
S67 does not read sessions, client drivers, linked server settings or remote query workloads. A
server whose `user options` include `NOCOUNT` (512) also turns off sqlcmd's `(N rows affected)` line
for this tool's own connection, so the row-count cross-check described under the report-escaping
safeguard is not available (see [safety.md](safety.md)) there. Rows are still parsed, and one
line with the wrong column count refuses the whole result as a check error. Without the count a line
break in a name cannot be seen in a result with one column (S10, S25 and the database list), when it is
the last character of the last row, when the name also holds the column separator (U+001F) and so
forms a complete fake row, or when the last name ends with a line that looks like the count line. SQL Server refuses to set `user options` other than `0` while the instance has
contained databases (Msg 12830), so this row is not expected on such a server.

Lab proof 41 (`lab/seed-useropts.sql`, `lab/assert-useropts.py`) sets remote query timeout to 0 on
the throwaway container, reads both options as sa and checks that every column of the reader's rows
matches, and that S67 lists no `user options` row (the control, left at `0`). The lab cannot set
`user options`: it holds a contained database for S50, so SQL Server requires `user options` 0
there. The whole user options branch, the pending and the not-judged branches have offline tests
only.

The sample report shows the lab result: S67 lists `remote query timeout (s)` only (user options must
stay 0 while contained databases exist).

<a id="s68"></a>

### S68: Default language or two digit year cutoff changed (date strings can convert differently), or a change waiting

S68 (low) reads the server options [`default
language`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-default-language-server-configuration-option)
and [`two digit year
cutoff`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-two-digit-year-cutoff-server-configuration-option)
in `sys.configurations`, and names the language from
[`sys.syslanguages`](https://learn.microsoft.com/sql/relational-databases/system-compatibility-views/sys-syslanguages-transact-sql)
(alias, date format, first day of the week), both of which the reader already reads; no new grant.

It lists one row per option that is away from its default (`0` = us_english; `2049`) or has a change
waiting for `RECONFIGURE` (both options are dynamic), with the value in use, the configured value,
the default and a `pending` column. If no `sys.syslanguages` row is visible for a langid, the
language column shows the bare langid. The default language applies only to logins created
afterwards without `DEFAULT_LANGUAGE`; it sets their date format, first day of the week and the
language of system messages, so a date string such as `01/02/2026` can convert to another date than
on a us_english server.

Existing logins keep their own language, and a client can set another per session. The two digit
year cutoff decides the century of two-digit years in date strings (the default reads `50` as 1950
and `49` as 2049); Microsoft says leave it at the default and use four-digit years. Both rows are
low concern, since either setting may be deliberate. The note and Fix are conditional and ask the
owner first; they never set an option without recording its current value. S56, S58, S64, S65, S66
and S67 options are not repeated.

If either option has no single `sys.configurations` row, or a value outside its documented range,
S68 returns an `unknown` row, stored as a check error (not judged), never a pass. S68 does not read
logins' own default languages, contained database languages, client session settings or application
date handling.

Lab proof 42 (`lab/seed-datelang.sql`, `lab/assert-datelang.py`) sets default language 23 (British
English: `dmy`, Monday first, English messages) and two digit year cutoff 2030 on the throwaway
container before the reader login is created, so the reader runs every check under a `dmy` language;
it reads both options and the language row as sa and checks that every column of the reader's rows
matches. British English keeps English server messages, which the kit matches in its own error
handling. The pending, us_english in use, language-not-visible and not-judged branches have offline
tests only.

The sample report shows the lab result: S68 lists `default language` (British English) and `two
digit year cutoff` (2030).

<a id="s69"></a>

### S69: Remote login timeout off (0), or access check cache sizes set by hand, or a change waiting

S69 (low) reads the server options [`remote login timeout
(s)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-remote-login-timeout-server-configuration-option),
[`access check cache bucket count` and `access check cache
quota`](https://learn.microsoft.com/sql/database-engine/configure-windows/access-check-cache-server-configuration-options)
in `sys.configurations`, which the reader already reads; no new grant. It lists one row per option
with the value in use, the configured value, the default and a `pending` column (all three options
are dynamic).

Remote login timeout is listed when it is `0` in use or configured: logins this server makes to
linked servers then wait without a time-out, unless a linked server sets its own [`connect
timeout`](https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-serveroption-transact-sql),
so an unreachable remote server can hold the session; the default is 10 seconds.

Each access check cache option is listed when it is not `0` in use or configured: `0` lets SQL
Server size the cache itself (on SQL Server 2016 and later, 256 buckets and 1,024 entries), and
Microsoft recommends changing these options only when Microsoft support directs, with bucket count
to quota at 1:4. All rows are low concern, since each setting may be deliberate. The note and Fix
are conditional and ask the owner first; they never set an option without recording its current
value. S56, S58, S64, S65, S66, S67 and S68 options are not repeated.

If any of the three options has no single `sys.configurations` row, or a value in use or configured
outside the `minimum` and `maximum` on that option's own row (no maximum is hard-coded, since
published maximums differ between sources and versions), S69 returns an `unknown` row, stored as a
check error (not judged), never a pass. S69 does not read linked server settings, the access check
cache's actual size or memory use, or remote login workloads.

Lab proof 43 (`lab/seed-loginacc.sql`, `lab/assert-loginacc.py`) sets remote login timeout 0 and
access check cache bucket count 256 and quota 1024 on the throwaway container (the lab never logs in
to a linked server), reads the three options as sa and checks that every column of the reader's rows
matches. The pending and not-judged branches have offline tests only.

The sample report shows the lab result: S69 lists `remote login timeout (s)` and both access check
cache options.

<a id="s70"></a>

### S70: Media retention set, or max text repl size changed (LOB replication limit), or a change waiting

S70 (low) reads the server options [`media
retention`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-media-retention-server-configuration-option)
and [`max text repl size
(B)`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-max-text-repl-size-server-configuration-option)
in `sys.configurations`, which the reader already reads; no new grant. It lists one row per option
with the value in use, the configured value, the default and a `pending` column (both options are
dynamic).

Media retention is listed when it is not `0` in use or configured: a backup set written without
`RETAINDAYS` or `EXPIREDATE` then expires that many days after the backup, and until then a [`BACKUP
... WITH INIT`](https://learn.microsoft.com/sql/t-sql/statements/backup-transact-sql) onto the same
media stops instead of overwriting it unless it uses `SKIP` or `FORMAT`, so a scheduled job that
reuses a backup file can fail.

Max text repl size is listed when it is not `65536` in use or configured: it caps the LOB data one
`INSERT`, `UPDATE`, `WRITETEXT` or `UPDATETEXT` can add to a column published for transactional
replication or captured by change data capture (snapshot and merge replication ignore it); a larger
change fails with Msg 7139, and `-1` means no limit other than the data type's. All rows are low
concern, since each setting may be deliberate (for example on a replication server).

The note and Fix are conditional and ask the owner first; the Fix never suggests adding `SKIP` or
`FORMAT` just to get past the stop, and never sets an option without recording its current value.
S56, S58, S64, S65, S66, S67, S68 and S69 options are not repeated.

If either option has no single `sys.configurations` row, or a value outside its documented range,
S70 returns an `unknown` row, stored as a check error (not judged), never a pass. S70 does not read
backup history, backup files or their expiration dates, publications, capture instances or LOB
sizes.

Lab proof 44 (`lab/seed-mediarepl.sql`, `lab/assert-mediarepl.py`) sets media retention 7 and max
text repl size `-1` on the throwaway container after every lab backup has been written, reads the
two options as sa and checks that every column of the reader's rows matches. The pending and
not-judged branches have offline tests only.

The sample report shows the lab result: S70 lists `max text repl size (B)` and `media retention`.

<a id="s71"></a>

### S71: Automatic soft-NUMA turned off, or PH timeout (full-text) changed, or a change waiting

S71 (low) reads the server options [`automatic soft-NUMA
disabled`](https://learn.microsoft.com/sql/database-engine/configure-windows/soft-numa-sql-server)
and [`PH timeout
(s)`](https://learn.microsoft.com/sql/database-engine/configure-windows/ph-timeout-server-configuration-option)
in `sys.configurations`, which the reader already reads; no new grant. It lists one row per option
with the value in use, the configured value, the default and a `pending` column that follows
`is_dynamic` (automatic soft-NUMA disabled is static, so a configured value waits for a service
restart).

Automatic soft-NUMA disabled is listed when it is not `0` in use or configured: with `1`, SQL Server
2016 and later do not split a hardware NUMA node or socket with more than eight physical cores into
smaller soft-NUMA nodes at startup, which can concentrate scheduler and memory contention on that
node; it has no effect with eight or fewer cores per node, and manual soft-NUMA set in the registry
needs it off, so it can be deliberate.

PH timeout is listed when it is not `60` in use or configured: it is how long the full-text protocol
handler waits to connect to a database before it reports a time-out for a row (the full-text
gatherer retries the row later), and Microsoft suggests a higher value when connections time out
because of temporary network issues. All rows are low concern.

The note and Fix are conditional and ask the owner first; the Fix follows Microsoft's order for a
soft-NUMA change ([`ALTER SERVER CONFIGURATION SET
SOFTNUMA`](https://learn.microsoft.com/sql/t-sql/statements/alter-server-configuration-transact-sql):
stop SQL Server Agent, change, restart the service, start Agent), warns that a pending value is
applied at the next service start, and never sets an option without recording its current value.
S56, S58, S64, S65, S66, S67, S68, S69 and S70 options are not repeated.

The valid range is read from the `minimum` and `maximum` columns of each option's own
`sys.configurations` row, never hard-coded.

If either option has no single row, or a value outside that range (or a NULL minimum or maximum),
S71 returns an `unknown` row, stored as a check error (not judged), never a pass. S71 does not read
core counts, NUMA nodes, schedulers, the error log, full-text catalogs or crawl logs.

Lab proof 45 (`lab/seed-numaph.sql`, `lab/assert-numaph.py`) sets PH timeout 120 and then configures
automatic soft-NUMA disabled 1 on the throwaway container after the last other `RECONFIGURE` seed;
the lab never restarts, so the soft-NUMA row stays pending with the default 0 in use. It reads the
two options as sa and checks that every column of the reader's rows matches. The not-judged branch,
soft-NUMA off in use, PH timeout below the default and a pending PH timeout have offline tests only.

The sample report shows the lab result: S71 lists `automatic soft-NUMA disabled` (waiting for a
restart) and `PH timeout (s)`.

<a id="s72"></a>

### S72: ADR cleaner thread count or ADR preallocation factor changed, or a change waiting

S72 (low) reads the server options [`ADR Cleaner Thread
Count`](https://learn.microsoft.com/sql/database-engine/configure-windows/adr-cleaner-thread-count-configuration-option)
and [`ADR Preallocation
Factor`](https://learn.microsoft.com/sql/database-engine/configure-windows/adr-preallocation-factor-server-configuration-option)
in `sys.configurations`, and counts the databases with `is_accelerated_database_recovery_on = 1` in
`sys.databases`; the reader already reads both, so no new grant. Both options serve accelerated
database recovery (ADR) and matter only for databases that have it on.

It lists one row per option with the value in use, the configured value, the default, a `pending`
column that follows `is_dynamic`, and `adr_databases` (the count of ADR databases this login can
see; names are not listed). ADR Cleaner Thread Count is listed when it is not `1` in use or
configured: more cleaner threads can remove unneeded page versions from the persistent version store
faster but use more CPU, and Microsoft advises raising it only in small steps after checking that
cleanup is not slowed or blocked by the workload.

Microsoft documents this setting for SQL Server 2022 and later and Azure SQL Managed Instance: on
a SQL Server 2019 build that has the option row, the cleaner stays single-threaded whatever the value,
and the note and Fix say so. ADR Preallocation Factor is listed when it is not `4` in use or configured:
it sets how many chunks of version store pages (commonly 512 pages each) a background thread
allocates ahead of user DML; Microsoft documents `0` as a known issue on SQL Server 2019 CU12 and
earlier and warns that a value set too high can contend with other allocations. All rows are low
concern and may be deliberate.

The note and Fix are conditional and ask the owner first, ask for a performance baseline, record the
current value before any change, and change one option at a time. S56, S58 and S64 to S71 options
are not repeated, and `ADR cleaner retry timeout (min)` is not read. The valid range is read from
the `minimum` and `maximum` columns of each option's own `sys.configurations` row, never hard-coded.

If either option has no single row, or a value outside that range (or a NULL minimum or maximum), or
an `is_dynamic` other than 0 or 1, S72 returns an `unknown` row, stored as a check error (not
judged), never a pass. There is one exception. On major version 15 (SQL Server 2019) a build can
have no `ADR Cleaner Thread Count` row. S72 then judges `ADR Preallocation Factor` alone and also
stores a check error that says the cleaner setting is not on this version, so the result is never
clean and a re-check reads it as unknown. Before SQL Server 2019 the options and the `sys.databases`
column do not exist. On SQL Server 2016 and 2017 the tool does not send the query and reports `not
on this version`; on a still older version the server's own error is reported. On 2026-12-28 these
rules gave the expected answers in one lab run each on SQL Server 2017 and 2019 (Linux containers).
That run has no recorded lab proof, and the rules for SQL Server 2016 and older have offline tests
only. S72 does not read persistent version store size, cleaner activity, Extended Events or CPU use.

Lab proof 46 (`lab/seed-adr.sql`, `lab/assert-adr.py`) configures ADR Cleaner Thread Count 2 and ADR
Preallocation Factor 8 on the throwaway container, reads the two options and the ADR database count
as sa, and checks that every column of the reader's rows matches. The not-judged branch, values at
or below the defaults, a pending value and a nonzero ADR database count have offline tests only.

The sample report shows the lab result: S72 lists `ADR Cleaner Thread Count` and `ADR Preallocation
Factor`.

<a id="s73"></a>

### S73: PolyBase export allowed (data can be written out of the server), or legacy Hadoop connectivity set

S73 (medium) reads the server options [`allow polybase
export`](https://learn.microsoft.com/sql/database-engine/configure-windows/allow-polybase-export)
and [`hadoop
connectivity`](https://learn.microsoft.com/sql/database-engine/configure-windows/polybase-connectivity-configuration-transact-sql)
in `sys.configurations` (which the reader already reads; no new grant). Both default to `0`. It
lists one row per option that is not `0` in use or configured, with the value in use, the configured
value, the default, a `concern` column, a `pending` column that follows `is_dynamic` and a note.

`allow polybase export` is a path for data to leave the server, so its row is medium concern: on SQL
Server 2022 and later [`CREATE EXTERNAL TABLE AS
SELECT`](https://learn.microsoft.com/sql/t-sql/statements/create-external-table-as-select-transact-sql)
(CETAS) needs it to write query results to CSV or Parquet files at an external data source, and on
SQL Server 2019 and earlier it lets data be exported to Hadoop or Azure Blob Storage through
external tables. Callers also need the CETAS permissions Microsoft documents, which S73 does not
read.

`hadoop connectivity` is low concern: the value selects which Hadoop or Azure Blob Storage data
source types PolyBase may connect to, Microsoft says Hadoop is no longer supported in PolyBase from
SQL Server 2022, and a change needs `RECONFIGURE` and then a service restart. S73 differs from S57,
which lists `polybase enabled` (whether PolyBase can query external data at all): neither check
reads the other's options. Both may be on by design, so the notes and the Fix are conditional, ask
the owner first, list the external data sources and tables to review, and change one option at a
time.

The valid range is read from the `minimum` and `maximum` columns of each option's own
`sys.configurations` row, never hard-coded. If `allow polybase export` has no single row, `hadoop
connectivity` has more than one, a value is outside its row's range (or a NULL minimum or maximum),
or an `is_dynamic` is not 0 or 1, S73 returns an `unknown` row, stored as a check error (not
judged), never a pass. `hadoop connectivity` is optional: a build without that row lists nothing for
it. Before SQL Server 2016 neither option exists, so S73 is not judged there.

S73 does not read external data sources, external tables, file formats, permissions or exported
data.

Lab proof 47 (`lab/seed-polyexport.sql`, `lab/assert-polyexport.py`) configures `allow polybase
export` 1 on the throwaway container (no PolyBase feature or external data source exists there, so
nothing can be exported), leaves `hadoop connectivity` absent or 0 as the control, reads both
options as sa and checks that every column of the reader's rows matches. A listed `hadoop
connectivity` row, a pending value and the not-judged branch have offline tests only.

The sample report shows the lab result: S73 lists `allow polybase export` only.

<a id="s74"></a>

### S74: Tempdb memory-optimized metadata or backup compression algorithm advisory

S74 (low) reads only `tempdb metadata memory-optimized` and `backup compression algorithm` in
`sys.configurations`, which the reader already reads (no new grant). It lists each option whose
configured OR in-use value is nonzero, with both raw values, decoded details, a `pending` column
based on `is_dynamic`, and an advisory note. This is not a list of faults or solely nondefault
values: 1 is default MS_XPRESS for the backup algorithm and is still listed. The check maps 0 to the
MS_XPRESS baseline with no explicit algorithm selection, not evidence that backups are compressed or
uncompressed.

Microsoft Learn describes 0 in terms of `backup compression default`; individual backup commands can
override compression and algorithm choices, and neither those commands nor backup history are read
here. 2 identifies Intel QAT (`QAT_DEFLATE`), 3 identifies ZSTD (SQL Server 2025+), and other
in-range numbers are unassessed, never assumed to be QAT. See [backup compression
algorithm](https://learn.microsoft.com/sql/database-engine/configure-windows/view-or-configure-the-backup-compression-algorithm-server-configuration-option).

Memory-optimized [tempdb
metadata](https://learn.microsoft.com/sql/relational-databases/databases/tempdb-database#memory-optimized-tempdb-metadata)
can reduce metadata latch contention but has memory costs and version-specific feature limits. Ask
the owner before any change; do not disable solely because it is listed. Monitor workload, memory
and backup CPU/duration, and test restore compatibility on the intended restore targets. A static
change requires an owner-planned service restart, not an immediate restart. Each option name
requires exactly one row, with one exception. On major version 15 (SQL Server 2019) a build with no
`backup compression algorithm` row has the tempdb setting judged alone, and S74 also stores a check
error that says the other setting is not on this version, so the result is never clean and a
re-check reads it as unknown. On SQL Server 2016 and 2017 the tool does not send the query and
reports `not on this version`. On 2026-12-28 these rules gave the expected answers in one lab run
each on SQL Server 2017 and 2019 (Linux containers). That run has no recorded lab proof, and the
rules for SQL Server 2016 have offline tests only.

Missing, duplicate, NULL, out-of-own-row-range values (including NULL `minimum`/`maximum`) or
`is_dynamic` not 0 or 1 produce an `unknown` sentinel, stored as a check error (not judged), never a
pass. No maximum is guessed; any other build without both rows is not judged. No feature-use,
memory-pressure, hardware-capability or actual backup compression claim is made.

Lab proof 48 (`lab/seed-tempbackup.sql`, `lab/assert-tempbackup.py`) ran on 2026-12-07 and exercised
only the pending-tempdb fixture below. The seed configures tempdb metadata 1 with 0 still in use,
static, pending restart; no restart occurs. It runs before `seed-numaph.sql` and
`seed-plancache.sql`, does not run `RECONFIGURE`, requires advanced options 1 configured and in use,
and refuses pending dynamic changes except the documented min-server-memory baseline. The backup
algorithm is left untouched at the image's equal configured and in-use baseline 0 or 1.

No QAT or other algorithm is tried on Linux without real capability evidence. The assertion requires
the actual planted tempdb pending shape and compares every reader output column with sa's
independent read; baseline 1 correctly adds a default-MS_XPRESS advisory.

The sample report shows the lab result: S74 lists `tempdb metadata memory-optimized` (waiting for a
restart). Nonbaseline algorithm, algorithm-pending and not-judged branches are offline only until
separately exercised. Adding these shared sources invalidated all older sample proof bindings; they
were not backfilled. The Lead lab run for proof 48 rebound only the exact matching scopes using the
[refresh workflow](lab.md#lab-proofs-and-keeping-them-fresh).

<a id="s75"></a>

### S75: Always Encrypted enclave type set, or OPENROWSET automatic statistics turned off

S75 (low) reads the server options [`column encryption enclave
type`](https://learn.microsoft.com/sql/database-engine/configure-windows/configure-column-encryption-enclave-type)
and `openrowset auto_create_statistics` in `sys.configurations` (which the reader already reads; no
new grant). It lists one row per option that is away from its default in use or configured (enclave
type not `0`, openrowset auto_create_statistics not `1`), with the value in use, the configured
value, the default, decoded details, a `pending` column that follows `is_dynamic` and a note.

`column encryption enclave type` is informational: Microsoft says it is SQL Server 2019 and later on
Windows only, `0` means no secure enclave and `1` asks for a virtualization-based security (VBS)
enclave for [Always Encrypted with secure
enclaves](https://learn.microsoft.com/sql/relational-databases/security/encryption/always-encrypted-enclaves),
and a change takes effect only after a restart. SQL Server does not support Intel SGX enclaves, so
any other in-range value is shown as unassessed.

A listed value does not prove the enclave started (Microsoft says `sys.dm_column_encryption_enclave`
then has exactly one row, which S75 does not read) or that any column uses it; the note also says
client drivers must turn on enclave computations. `openrowset auto_create_statistics` has no
Microsoft Learn page, so S75 treats its exact scope as undocumented.

New installs report `1`, and the [PolyBase performance
page](https://learn.microsoft.com/sql/relational-databases/polybase/polybase-performance) says SQL
Server 2022 and later create missing column statistics for `OPENROWSET` queries automatically and
synchronously. With `0`, `OPENROWSET` queries over external files may run without those statistics,
which can give poorer estimates; an owner may have turned it off to avoid the synchronous delay.
Both may be deliberate, so the notes and the Fix are conditional, ask the owner first, and change
one option at a time.

The valid range is read from the `minimum` and `maximum` columns of each option's own
`sys.configurations` row, never hard-coded. If `openrowset auto_create_statistics` has no single
row, `column encryption enclave type` has more than one, a value is outside its row's range (or a
NULL minimum or maximum), or an `is_dynamic` is not 0 or 1, S75 returns an `unknown` row, stored as
a check error (not judged), never a pass. `column encryption enclave type` is optional: a build
without that row (for example SQL Server on Linux) lists nothing for it.

Builds before SQL Server 2022 have no `openrowset auto_create_statistics` row, so S75 is not judged
there. S75 does not read the enclave DMV, column encryption keys, attestation settings, `OPENROWSET`
queries or statistics. S75 is proven offline only, and it has no lab proof. The lab cannot plant the
`openrowset auto_create_statistics` row: the SQL Server 2022 Linux container image refuses
`sp_configure` for that option (Msg 15392), and `column encryption enclave type` is Windows only.

The shipped SQL text runs unchanged on SQLite against a fake `sys.configurations` table in the
offline tests; no live SQL Server run is claimed. The sample report marks S75 as not run on a lab
server.

<a id="s76"></a>

### S76: C2 audit mode or Common Criteria enabled or pending

S76 (medium C2 / low Common Criteria) reads only `sys.configurations` for [`c2 audit
mode`](https://learn.microsoft.com/sql/database-engine/configure-windows/c2-audit-mode-server-configuration-option)
and [`common criteria compliance
enabled`](https://learn.microsoft.com/sql/database-engine/configure-windows/common-criteria-compliance-enabled-server-configuration-option).
Both default to 0. A nonzero configured OR in-use value is listed. C2 has medium concern; Common
Criteria has low informational concern, not `info` (which would hide it from findings).

Reports split S76 into severity groups by exact option name: C2 is medium and Common Criteria is low
in Markdown, HTML, counts and comparisons, including either pending direction. Mixed results show
both groups; the executive summary selects the higher-severity group once. The `concern` text does
not control classification. Other checks keep their catalog severity. Both options are static:
`value != value_in_use` means a configured change waits for a service restart, in either direction,
not that it is active.

C2 is deprecated and writes audit records to trace files in the instance's default data directory.
It can consume storage quickly; SQL Server can shut down if it cannot write audit records, including
when that volume fills. Review performance, storage capacity, monitoring and retention with the
owner; do not delete audit evidence or automatically disable an option. Plan an owner-approved
migration to SQL Server Audit, or policy-required Common Criteria, testing event coverage and
retention rather than assuming a drop-in replacement.

Common Criteria may be required by policy: it enables residual information protection (memory
overwrite before reuse, with a performance cost), login statistics and table-level `DENY` taking
precedence over column-level `GRANT` (the reverse when off). Review application permissions,
workload impact, edition/platform and Microsoft's additional certification scripts with the policy
owner. This setting alone does not prove compliance or security.

Missing or duplicate rows, NULL values or bounds, values outside their own row's `minimum` and
`maximum`, reversed bounds, or invalid static metadata (`is_dynamic` not 0, including NULL) produce
an `unknown` sentinel stored as a check error (not judged), never a pass. Missing options on an
unsupported build are not judged, not silently skipped. The reader already reads this view; no
grants are added. S76 does not read trace files, audit delivery or retention, login statistics,
effective permissions or certification requirements, and it does not duplicate S46's Server Audit
metadata check.

Lab proof 49 (`lab/seed-c2criteria.sql`, `lab/assert-c2criteria.py`) is baseline-only: the seed
changes nothing and refuses any baseline other than one valid unchanged off row for each option. It
runs before `seed-plancache.sql`. The driver independently reads both controls as sa; the assertion
predicts and compares every reader output column (including concern, pending and note), rejecting
malformed JSON, duplicate keys, nonfinite numbers and noncanonical numeric input. Neither option is
ever enabled by the seed; enabled and pending branches have offline tests only, as does the
not-judged branch.

The sample report shows the lab result: S76 ran with both options off and lists nothing. No lab run
has enabled either option.

<a id="d07-d08"></a>

### D07 and D08: Orphaned database users (no matching login); guest user can connect (CONNECT granted)

D07 and D08 run in each user database and read catalog views only (`VIEW ANY DEFINITION`). D07 uses
Microsoft's own orphan test: a user with `authentication_type_desc = 'INSTANCE'` whose SID has no
row in `sys.server_principals` ([Troubleshoot orphaned
users](https://learn.microsoft.com/sql/sql-server/failover-clusters/troubleshoot-orphaned-users-sql-server)).
Contained users and users without a login are not orphans and are skipped.

Built-in users (`dbo`, `guest`, `INFORMATION_SCHEMA`, `sys`; principal ids 1-4) are skipped as well:
a stale `dbo` SID after a restore is a database-owner question, so compare `sys.databases.owner_sid`
before changing anything. Windows users are skipped too, as in Microsoft's query: they can still
connect through a Windows group login. Fix with `ALTER USER ... WITH LOGIN`, not the deprecated
`sp_change_users_login`. D07 detects orphan candidates, not whether they are safe to remove.

Before considering a drop, check schemas and all other owned securables (including roles,
certificates and keys), permissions for which the user is the grantor, and `EXECUTE AS` use. If any
exist, or you cannot verify these dependencies and application use, leave the user unchanged. Only
drop a verified unused user with no ownership or dependencies as a separately approved, tested
change.

If it owns a schema, leave it in place: changing a schema owner drops every permission on the schema
and on objects in it without an explicit owner, including denies and grant options ([ALTER
AUTHORIZATION](https://learn.microsoft.com/sql/t-sql/statements/alter-authorization-transact-sql#remarks)).
Treat that as a separate, tested change: record the permissions from `sys.database_permissions`,
restore them after, and check application access. Never drop its schemas or objects. D08 lists a
database-level `CONNECT` grant to `guest` (principal id 2).

Microsoft's best-practice rule is to revoke it in user databases unless it is needed ([Guest
permissions on user
databases](https://learn.microsoft.com/sql/relational-databases/policy-based-management/guest-permissions-on-user-databases)).
`master`, `msdb` and `tempdb` need guest, so the kit does not check system databases here.

<a id="d09-d10"></a>

### D09 and D10: Too many virtual log files (VLFs > 1000); Log space held (log_reuse_wait_desc not NOTHING/CHECKPOINT)

D09 and D10 look at each user database's transaction log. D09 counts rows of
[`sys.dm_db_log_info`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-db-log-info-transact-sql)
(one row per VLF; SQL Server 2016 SP2 and later; `VIEW SERVER STATE`, or `VIEW DATABASE PERFORMANCE
STATE` on SQL Server 2022 and later) and flags more than 1,000. Many VLFs come from many small log
growths and can slow startup, restore and backup.

SQL Server itself only logs [error
9017](https://learn.microsoft.com/sql/relational-databases/errors-events/mssqlserver-9017-database-engine-error)
at 10,000 VLFs (2012 and later), so 1,000 is this kit's earlier warning, not a Microsoft limit. D10
reads `log_reuse_wait_desc` from `sys.databases` and flags any value other than `NOTHING` or
`CHECKPOINT`, which Microsoft describes as routine ([Factors that can delay log
truncation](https://learn.microsoft.com/sql/relational-databases/logs/the-transaction-log-sql-server#factors-that-can-delay-log-truncation)).

It is the reason recorded at the last checkpoint, not current pressure: a short `ACTIVE_TRANSACTION`
or `LOG_SCAN` can be normal, so run it again before acting. A FULL-recovery database with no full
backup yet reuses log like SIMPLE; D10 and S03 need not coincide. After the first data backup starts
the log-backup chain, missing log backups can cause `LOG_BACKUP`, but S03 only checks retained
log-backup history.

<a id="d11"></a>

### D11: Query Store OFF, READ_ONLY, ERROR or actual mode differs from requested

D11 reads
[`sys.database_query_store_options`](https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-database-query-store-options-transact-sql)
in each user database (SQL Server 2016 and later; `VIEW DATABASE STATE` up to 2019, `VIEW DATABASE
PERFORMANCE STATE` from 2022; the reader's `VIEW SERVER STATE` covers both). It lists a database
whose Query Store is `OFF`, `READ_ONLY` or `ERROR`, or whose actual mode differs from the requested
one.

Microsoft notes that Query Store can switch to read-only on its own, most often at its size limit
(`readonly_reason` 65536), and says to compare `actual_state_desc` with `desired_state_desc`
regularly ([Verify that Query Store collects query data
continuously](https://learn.microsoft.com/sql/relational-databases/performance/best-practice-with-the-query-store#Verify)).
`readonly_reason` is a bitmap and bits can combine (65537 = size limit + database read-only).

Bits 1, 2, 4 and 8 (database read-only, single-user, emergency, secondary replica) can be expected;
raising `MAX_STORAGE_SIZE_MB` clears only the size-limit cause, not the others. Query Store is off
by default before SQL Server 2022, and restored or upgraded databases keep their old setting
([Enable the Query
Store](https://learn.microsoft.com/sql/relational-databases/performance/monitoring-performance-by-using-the-query-store#enable-the-query-store)),
so `OFF` is a choice to confirm with the owner, not a fault. The advice never suggests `SET
QUERY_STORE CLEAR`: it deletes the captured history.

<a id="d12"></a>

### D12: Stale statistics (7 days, past auto-update threshold) or AUTO_UPDATE_STATISTICS OFF

D12 reads `sys.databases.is_auto_update_stats_on` and, for each user table that is not
memory-optimized,
[`sys.dm_db_stats_properties`](https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-db-stats-properties-transact-sql).

It lists a database with `AUTO_UPDATE_STATISTICS OFF` (plans keep using out-of-date statistics;
Microsoft recommends ON), and statistics last updated more than 7 days ago whose
`modification_counter` has reached Microsoft's SQL Server 2016+ auto-update threshold for the row
count at that update: 500 for up to 500 rows, else `MIN(500 + 0.20 * n, SQRT(1000 * n))`
([AUTO_UPDATE_STATISTICS
option](https://learn.microsoft.com/sql/relational-databases/statistics/statistics#auto_update_statistics-option)).
Below compatibility level 130 the engine waits for `500 + 0.20 * n`, so D12 uses that there.

Trace flag 2371 lowers the old threshold; D12 does not read trace flags, so on such a database it
can miss a statistic but never flags one early. With automatic updates ON such statistics are
refreshed only when a query compiles against them, so a row is a lead to check, not proof of a slow
query. Statistics set `NORECOMPUTE` are labelled so, because someone chose that. The function
returns no row (not an error) when the login may not view a statistic, so D12 counts those as
`statistics not readable by this login`, unknown rather than clean; the reader login is not given
more rights for this check.

The executive summary then names each such database and how many statistics were skipped, and the
run is never reported as clean.

<a id="post-quantum"></a>

### S77, S78, S79 and D13: post-quantum context

These four are context, never findings. The kit never says a server is quantum-safe, ready or
compliant, because T-SQL cannot show that. No new grants are needed.

Hybrid ML-KEM key exchange needs TLS 1.3. SQL Server uses TLS 1.3 only with TDS 8.0
(`Encrypt=Strict`), from SQL Server 2022 on Windows and from SQL Server 2025 on Linux
([TLS 1.3](https://learn.microsoft.com/sql/relational-databases/security/networking/tls-1-3),
[TDS 8.0](https://learn.microsoft.com/sql/relational-databases/security/networking/tds-8)). TDS 8.0
can also run on TLS 1.2. Windows Server 2025 has the hybrid groups only after an update, and they are
off by default ([TLS 1.3 foundations](https://learn.microsoft.com/security/saf/foundations/tls-1-3)).
The client must support and enable a matching group too.

S77 has two verdicts. `NOT POSSIBLE`: SQL Server older than 2022, or SQL Server 2022 on Linux.
`UNKNOWN`: everything else, including Azure SQL platforms and a missing edition or version. It shows
the Windows build from the `@@VERSION` banner so a person can confirm it on the host. The build never
gives `NOT POSSIBLE`, because the banner may differ from the operating system.

S78 groups `sys.dm_exec_connections` rows for T-SQL. It is a snapshot and includes the collector's
own connections. `protocol_version` is shown as stored: Microsoft does not document which value means
TDS 8.0. `encrypt_option` does not say which TLS version or key exchange group a connection used.

S79 (`master`) and D13 (each user database) list certificates and asymmetric keys with their key
length. System objects (`##...`) are left out, and `msdb` and `model` are not covered.
`sys.certificates` has no algorithm column. RSA of any length is not post-quantum. Do not drop or
replace a certificate or key because of this list: TDE databases and encrypted backups need it to
restore. When the login has no `VIEW DEFINITION` in a database, the catalog views can hide objects
without an error, so the check is stored as not judged instead of an empty list. A `DENY` on one
certificate or key hides that object, and the check cannot see that.

Not covered: the TLS version and group of any connection, which groups Windows or OpenSSL have
enabled, the TLS server certificate, availability group and mirroring endpoints, linked servers and
other outbound connections.

Tests: the shipped SQL text runs on SQLite with stand-ins for the T-SQL functions. Lab proof 50
(`lab/assert-pqc.py`) covers SQL Server 2022 on Linux only; Windows banners, strict connections and
asymmetric keys have offline tests only. The lab ran S77, S78, S79 and D13 as the reader login on
2026-12-27, and the sample report shows the lab's S77, S78 and S79 results with their proofs.
