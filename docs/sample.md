# SQL Server Health Check (sample, demo data)

- Run: 2026-01-15T09:00:00, 2.3 s, 71 instance checks + 13 per-database checks over 1 user database(s).
- Server: SQL Server 16.0.4305.5 RTM, Developer Edition \(64\-bit\), 4 CPUs, 16384 MB RAM, up 0 h.
- Access: catalog views and DMVs only, sent as SELECT statements. No user table rows read; no data or settings changed.
- Query text: literals redacted (strings, numbers, hex replaced with ?).
- NOTE: uptime is 0 h (< 7 days). Wait, index-usage and query stats reset at restart, so performance sections may be incomplete.

## Executive summary

**The assessment is INCOMPLETE: 2 check(s) could not run, so this summary may miss risks.** See Check errors at the end.

Top 3 category-prioritized findings (data loss before security, then configuration, then speed):

1. **Databases without a recent full backup (7 days)** (Recoverability, high, \(instance\)): For the listed databases, this server's backup history shows no full backup in the last 7 days, so a disk failure or mistake could lose data unless backups are kept another way; confirm coverage with a test restore.
2. **FULL recovery databases without log backups (24 h)** (Recoverability, high, \(instance\)): For the listed databases, this server's backup history shows no log backup in the last 24 hours, so a failure could lose recent work and the log file may keep growing; confirm actual backup coverage.
3. **Suspect pages (823/824 errors) in msdb.dbo.suspect_pages** (Integrity, high, \(instance\)): A recorded suspect_pages entry flags possible page damage, but is not proof of a read-error event or current corruption; have a DBA run DBCC CHECKDB, check SQL Server and storage logs, and confirm good backups.

## Summary

**4 high, 28 medium, 26 low** findings.

- **HIGH** S02 Databases without a recent full backup (7 days) - \(instance\): 1 item(s)
- **HIGH** S03 FULL recovery databases without log backups (24 h) - \(instance\): 1 item(s)
- **HIGH** S04 Risky database options - \(instance\): 1 item(s)
- **HIGH** S22 Suspect pages (823/824 errors) in msdb.dbo.suspect_pages - \(instance\): 1 item(s)
- **MEDIUM** D01 Large heaps (tables without a clustered index) - DemoShop: 1 item(s)
- **MEDIUM** D02 Duplicate indexes (same key columns) - DemoShop: 1 item(s)
- **MEDIUM** D08 guest user can connect (CONNECT granted) - DemoShop: 1 item(s)
- **MEDIUM** D10 Log space held (log_reuse_wait_desc not NOTHING/CHECKPOINT) - DemoShop: 1 item(s)
- **MEDIUM** S05 Old compatibility level - \(instance\): 1 item(s)
- **MEDIUM** S07 Instance settings left at defaults - \(instance\): 5 item(s)
- **MEDIUM** S08 Sysadmin members (non-system) - \(instance\): 4 item(s)
- **MEDIUM** S09 SQL logins with password policy off - \(instance\): 1 item(s)
- **MEDIUM** S13 Top missing-index requests - \(instance\): 1 item(s)
- **MEDIUM** S23 DBCC CHECKDB overdue or unverifiable (7 days) - \(instance\): 3 item(s)
- **MEDIUM** S26 Last full backup without CHECKSUM, damaged, or copy-only only - \(instance\): 2 item(s)
- **MEDIUM** S32 No SQL Agent alert with an operator for severity 19-25 or errors 823/824/825 - \(instance\): 10 item(s)
- **MEDIUM** S41 Databases not ONLINE, or not open to all users (SINGLE_USER or RESTRICTED_USER) - \(instance\): 3 item(s)
- **MEDIUM** S42 Server permissions granted to the public server role beyond Microsoft's defaults - \(instance\): 1 item(s)
- **MEDIUM** S43 Linked servers with a catch-all mapping to one fixed remote login - \(instance\): 1 item(s)
- **MEDIUM** S44 Enabled logon triggers (run at every login) - \(instance\): 1 item(s)
- **MEDIUM** S47 SQL Server Agent service not running or not set to start automatically - \(instance\): 1 item(s)
- **MEDIUM** S49 SQL Agent proxies for CmdExec, PowerShell or ActiveScripting granted outside sysadmin - \(instance\): 2 item(s)
- **MEDIUM** S52 Cross-database ownership chaining on for the instance, or for user databases - \(instance\): 1 item(s)
- **MEDIUM** S53 Stored procedures in master marked to run at every service start - \(instance\): 1 item(s)
- **MEDIUM** S56 Risky legacy engine settings (priority boost, fiber mode, worker threads, affinity) - \(instance\): 1 item(s)
- **MEDIUM** S59 Delayed durability forced or allowed, or legacy automatic checkpoints, in user databases - \(instance\): 3 item(s)
- **MEDIUM** S63 AUTO_CREATE_STATISTICS OFF or RECURSIVE_TRIGGERS ON in user databases - \(instance\): 2 item(s)
- **MEDIUM** S64 Server tuning options away from their defaults (packet size, query governor, memory, connections) - \(instance\): 2 item(s)
- **MEDIUM** S65 Blocked process threshold on (under 5 seconds is not recommended), or a change waiting - \(instance\): 1 item(s)
- **MEDIUM** S66 Min server memory set (near max server memory is not recommended), or cursor threshold changed - \(instance\): 2 item(s)
- **MEDIUM** S67 User options set (default SET options changed), or remote query timeout off (0) - \(instance\): 1 item(s)
- **MEDIUM** S73 PolyBase export allowed (data can be written out of the server), or legacy Hadoop connectivity set - \(instance\): 1 item(s)
- **LOW** D03 Left-prefix overlapping indexes - DemoShop: 2 item(s)
- **LOW** D04 Untrusted foreign keys / check constraints - DemoShop: 1 item(s)
- **LOW** D05 Write-only indexes (writes, no reads since startup) - DemoShop: 2 item(s)
- **LOW** D07 Orphaned database users (no matching login) - DemoShop: 1 item(s)
- **LOW** S06 Percent-based file growth - \(instance\): 5 item(s)
- **LOW** S10 'sa' login enabled - \(instance\): 1 item(s)
- **LOW** S27 Last full backup: native backup encryption not recorded - \(instance\): 3 item(s)
- **LOW** S36 Instant file initialization off or unconfirmed (Database Engine service) - \(instance\): 1 item(s)
- **LOW** S37 Max degree of parallelism (MAXDOP) above Microsoft's guidance for this CPU and NUMA layout - \(instance\): 1 item(s)
- **LOW** S38 tempdb data files differ in size or growth (or use percent growth / no autogrow) - \(instance\): 9 item(s)
- **LOW** S40 Cost threshold for parallelism at the default 5 where parallel plans are possible - \(instance\): 1 item(s)
- **LOW** S48 Small fixed autogrowth on large data or log files - \(instance\): 3 item(s)
- **LOW** S50 Contained database authentication on, or partially contained databases - \(instance\): 2 item(s)
- **LOW** S51 Default trace turned off, or waiting for RECONFIGURE - \(instance\): 1 item(s)
- **LOW** S55 Backup checksum default off, or waiting for RECONFIGURE - \(instance\): 1 item(s)
- **LOW** S57 More surface-area options on (external scripts, Database Mail, remote access, PolyBase) - \(instance\): 2 item(s)
- **LOW** S58 Server default fill factor below 100, or a change waiting for a restart - \(instance\): 1 item(s)
- **LOW** S60 Forced parameterization or row versioning (snapshot isolation, read committed snapshot) in user databases - \(instance\): 3 item(s)
- **LOW** S61 Change data capture or replication (publication, merge publication, distribution) in user databases - \(instance\): 1 item(s)
- **LOW** S62 Asynchronous statistics update (AUTO_UPDATE_STATISTICS_ASYNC) on in user databases - \(instance\): 2 item(s)
- **LOW** S68 Default language or two digit year cutoff changed (date strings can convert differently), or a change waiting - \(instance\): 2 item(s)
- **LOW** S69 Remote login timeout off (0), or access check cache sizes set by hand, or a change waiting - \(instance\): 3 item(s)
- **LOW** S70 Media retention set, or max text repl size changed (LOB replication limit), or a change waiting - \(instance\): 2 item(s)
- **LOW** S71 Automatic soft-NUMA turned off, or PH timeout (full-text) changed, or a change waiting - \(instance\): 2 item(s)
- **LOW** S72 ADR cleaner thread count or ADR preallocation factor changed, or a change waiting - \(instance\): 2 item(s)
- **LOW** S74 Tempdb memory-optimized metadata or backup compression algorithm advisory - \(instance\): 1 item(s)

## Findings

### S02 [HIGH] Databases without a recent full backup (7 days) (Recoverability, \(instance\))

| database | recovery_model | last_full |
|---|---|---|
| model | FULL | NEVER |

**Fix:** Schedule full backups (weekly or nightly) and test a restore. System databases (master, msdb, model) need backups too.

### S03 [HIGH] FULL recovery databases without log backups (24 h) (Recoverability, \(instance\))

| database | last_log_backup |
|---|---|
| DemoShop | NEVER |

**Fix:** The log may grow, but missing msdb history alone does not prove blocked log reuse. Check D10 (log_reuse_wait_desc, recorded at the last checkpoint) and confirm the real backup strategy and restore needs with the owner, including external backups or purged history. With owner approval, schedule log backups to meet the recovery-point objective and test restores. Preserve the log-backup chain; do not change recovery model as a shortcut. Any recovery-model change needs separate owner approval, a plan for the log-backup chain and point-in-time restore, and checks for availability groups, log shipping, replication and mirroring.

### S04 [HIGH] Risky database options (Configuration, \(instance\))

| database | options |
|---|---|
| DemoShop | AUTO\_SHRINK ON; PAGE\_VERIFY NONE; |

**Fix:** Set AUTO_SHRINK OFF, AUTO_CLOSE OFF and PAGE_VERIFY CHECKSUM. Set TRUSTWORTHY OFF unless an application feature needs it (for example cross-database Service Broker). Use a change window.

### S22 [HIGH] Suspect pages (823/824 errors) in msdb.dbo.suspect_pages (Integrity, \(instance\))

| database | file_id | page_id | error | count | last_seen |
|---|---|---|---|---|---|
| DemoShop | 1 | 312 | bad checksum | 3 | 2026\-01\-15 08:58:00 |

**Fix:** A recorded suspect_pages entry is not proof of a read-error event or current corruption: rows can be added or changed manually and can remain after a fix. Treat it as possible corruption: have a DBA run DBCC CHECKDB WITH NO_INFOMSGS, ALL_ERRORMSGS in a quiet window, check SQL Server and storage logs, and confirm clean, tested backups. Plan a page or full restore only if investigation confirms it is needed. A page can be listed and still be fine. msdb keeps up to 1,000 entries; preserve the evidence before any owner-approved cleanup.

### D01 [MEDIUM] Large heaps (tables without a clustered index) (Schema, DemoShop)

| table | rows |
|---|---|
| dbo.OrderLines | 400000 |

**Fix:** Review with the table owner first: some heaps are intentional (staging, bulk-load or insert-only tables). If a clustered index is wanted, pick a narrow, ever-increasing key, test it against the real workload, check disk and log space, and create it in an approved maintenance window: it rewrites the table and rebuilds every nonclustered index, and an offline build blocks access to the table.

### D02 [MEDIUM] Duplicate indexes (same key columns) (Schema, DemoShop)

| table | index_a | index_b | key_column_ids |
|---|---|---|---|
| dbo.Orders | IX\_Orders\_Cust | IX\_Orders\_Cust\_Dup | 2 |

**Fix:** Potential duplicates: the keys match, but INCLUDE columns, filters and uniqueness are not compared. Never drop unique indexes or indexes backing PRIMARY KEY or UNIQUE constraints as part of this cleanup. Compare the full definitions and usage, check index hints that name either index, and obtain owner approval before removing any other index. Each extra index adds overhead to inserts, deletes and key updates.

### D08 [MEDIUM] guest user can connect (CONNECT granted) (Security, DemoShop)

| user | state |
|---|---|
| guest | GRANT |

**Fix:** Run REVOKE CONNECT FROM guest in this database (Microsoft's best-practice rule for user databases), after you confirm no application relies on guest access. Logins that need the database then get their own database user and roles.

### D10 [MEDIUM] Log space held (log_reuse_wait_desc not NOTHING/CHECKPOINT) (Recoverability, DemoShop)

| log_reuse_wait | recovery_model |
|---|---|
| LOG\_BACKUP | FULL |

**Fix:** Act on the reason shown. LOG_BACKUP: schedule regular log backups (see S03). Switching to SIMPLE recovery is a DBA decision for the whole recovery plan: it breaks the log-backup chain and is not allowed with log shipping, availability groups or mirroring. ACTIVE_TRANSACTION: find the long open transaction (sys.dm_tran_database_transactions) and have its owner commit or end it. REPLICATION or AVAILABILITY_REPLICA: check that the log reader or secondary is running and caught up. Short REPLICATION or AVAILABILITY_REPLICA waits, LOG_SCAN and DATABASE_SNAPSHOT_CREATION can be normal. This is the reason recorded at the last checkpoint, not a measure of log pressure: run the check again to see if the reason stays.

### S05 [MEDIUM] Old compatibility level (Configuration, \(instance\))

| database | compat_level | server_level |
|---|---|---|
| DemoShop | 130 | 160 |

**Fix:** Plan a tested upgrade of the compatibility level (turn on Query Store first to catch plan regressions).

### S07 [MEDIUM] Instance settings left at defaults (Configuration, \(instance\))

| setting | value |
|---|---|
| cost threshold for parallelism | 5 |
| max degree of parallelism | 0 |
| max server memory \(MB\) | 2147483647 |
| backup compression default | 0 |
| optimize for ad hoc workloads | 0 |

**Fix:** Cap max server memory (leave OS headroom). Raise cost threshold for parallelism in small steps and watch a full business cycle. Set MAXDOP per the Microsoft NUMA guidance (8 on one NUMA node with more than 8 logical CPUs). Consider optimize for ad hoc workloads, and backup compression if CPU allows.

### S08 [MEDIUM] Sysadmin members (non-system) (Security, \(instance\))

| login | type | state |
|---|---|---|
| sa | SQL\_LOGIN | enabled |
| BUILTIN\\Administrators | WINDOWS\_GROUP | enabled |
| NT AUTHORITY\\NETWORK SERVICE | WINDOWS\_LOGIN | enabled |
| legacy\_app | SQL\_LOGIN | enabled |

**Fix:** Keep sysadmin to named admins only. Application logins get database roles, not sysadmin.

### S09 [MEDIUM] SQL logins with password policy off (Security, \(instance\))

| login | policy | expiry | state |
|---|---|---|---|
| legacy\_app | off | off | enabled |

**Fix:** Turn CHECK_POLICY ON and rotate the password. This also turns on expiry and lockout, which can break an application login; set CHECK_EXPIRATION to match your password-rotation process.

### S13 [MEDIUM] Top missing-index requests (Performance, \(instance\))

| database | table | equality | inequality | include | score |
|---|---|---|---|---|---|
| DemoShop | \[DemoShop\].\[dbo\].\[Orders\] | \[Status\] | \[OrderDate\] | \[Total\] | 3655.7 |

**Fix:** Review each request against existing indexes; add only the top few after testing. Do not add all of them.

### S23 [MEDIUM] DBCC CHECKDB overdue or unverifiable (7 days) (Integrity, \(instance\))

| database | last_good_checkdb |
|---|---|
| model | NEVER |
| msdb | NEVER |
| DemoShop | NEVER |

**Fix:** Schedule DBCC CHECKDB at least weekly for every database, system databases included (for example Ola Hallengren's DatabaseIntegrityCheck), and alert on failure. Run it off-peak: it uses tempdb and I/O. UNKNOWN means the date could not be read (the property returned NULL); a server older than SQL Server 2016 SP2 / 2017 CU9 is one cause. Check the date there with a DBA login.

### S26 [MEDIUM] Last full backup without CHECKSUM, damaged, or copy-only only (Recoverability, \(instance\))

| database | last_full | issues |
|---|---|---|
| DemoShop | 2026\-01\-15 08:58:12 | no CHECKSUM;  |
| msdb | 2026\-01\-15 08:58:14 | copy\-only fulls only;  |

**Fix:** Take full backups WITH CHECKSUM (or turn on the 'backup checksum default' server option) so the backup verifies page checksums and records a backup checksum. With the default STOP_ON_ERROR a bad page stops the backup; CONTINUE_AFTER_ERROR lets it finish and marks it damaged. Checksums do not prove a backup restores: test a restore. A DAMAGED backup was taken despite errors: run DBCC CHECKDB, then plan a clean full with the backup owner (see below). 'Copy-only fulls only' means no regular full is on record here: first check the real backup strategy with its owner (another tool may take the regular fulls). A new regular full resets the differential base for later differential backups, so do not add one without that check. 'No full since recreated or restored' means every full on record belongs to an older copy of the database: check with the backup owner, then plan a new full (see below). 'History unknown' means no full matches the current copy and some fulls on record have no database_guid, so this server cannot tell which copy they belong to: confirm a current full exists another way. Before taking ANY new regular full, check the backup strategy with its owner: it becomes the base for later differential backups, so it must be kept in the same retained restore chain (or use COPY_ONLY).

### S32 [MEDIUM] No SQL Agent alert with an operator for severity 19-25 or errors 823/824/825 (Configuration, \(instance\))

| condition | issue | enabled_alerts |
|---|---|---|
| severity 19 | Linux: Agent alerts are not supported | 1 |
| severity 20 | Linux: Agent alerts are not supported | 0 |
| severity 21 | Linux: Agent alerts are not supported | 0 |
| severity 22 | Linux: Agent alerts are not supported | 0 |
| severity 23 | Linux: Agent alerts are not supported | 0 |
| severity 24 | Linux: Agent alerts are not supported | 0 |
| severity 25 | Linux: Agent alerts are not supported | 0 |
| error 823 | Linux: Agent alerts are not supported | 1 |
| error 824 | Linux: Agent alerts are not supported | 1 |
| error 825 | Linux: Agent alerts are not supported | 2 |

**Fix:** Agree with the server's owner who must hear about these errors, then add one alert per listed condition (SSMS: SQL Server Agent > Alerts > New Alert, or msdb.dbo.sp_add_alert) with no database or keyword filter, and attach an operator with sp_add_notification. E-mail also needs Database Mail and an Agent mail profile; send a test message. Set a delay between responses so one fault does not flood the inbox. Each condition is listed on its own: a severity 24 alert also fires for error 824, but a dedicated alert keeps the message clear, and the owner may decide the overlap is enough. Filtered alerts, alerts that only run a job, and outside monitoring tools may still reach a person: confirm that with the owner before adding anything. On Windows, Agent fires an event alert only for messages written to the Windows application log (severity 19-25 are by default); this check does not verify that logging, Database Mail or the operator's address, and does not prove that any alert fires, so test the whole path in an approved window. On Linux every condition is listed: Agent alerts are not supported there and never fire, even if defined. Watch the error log with another monitoring tool there instead.

### S41 [MEDIUM] Databases not ONLINE, or not open to all users (SINGLE_USER or RESTRICTED_USER) (Recoverability, \(instance\))

| database | state | user_access | note |
|---|---|---|---|
| StateOffline | OFFLINE | MULTI\_USER | OFFLINE: taken offline by a user action; confirm it is intended |
| StateRestricted | ONLINE | RESTRICTED\_USER | ONLINE but RESTRICTED\_USER: only db\_owner, dbcreator and sysadmin can connect; confirm it is intended |
| StateSingle | ONLINE | SINGLE\_USER | ONLINE but SINGLE\_USER: one connection at a time; confirm maintenance is over |

**Fix:** Change nothing until the database's owner says whether this state is intended. RESTORING is normal on a log shipping secondary, a database mirroring mirror, an availability group replica, or while a restore WITH NORECOVERY is in progress; for availability group databases read sys.dm_hadr_database_replica_states first. RECOVERING is transient: check again later. For RECOVERY_PENDING, SUSPECT, or RECOVERING that does not end, read the SQL Server error log for the cause first (missing or locked files, a full disk, I/O errors). Microsoft says a RECOVERY_PENDING database is not damaged: fix the resource cause, not the data. For SUSPECT, plan the next step with the owner around a restore from a known good backup. Do not run DBCC CHECKDB with REPAIR_ALLOW_DATA_LOSS or set the database to EMERGENCY as a first step: repair can lose data, and Microsoft calls it a last resort after restoring from a backup. EMERGENCY and OFFLINE are set by a person: find out who and why before changing them. A database left in SINGLE_USER or RESTRICTED_USER after maintenance can lock the application out: confirm with the owner that the work is over before ALTER DATABASE ... SET MULTI_USER, and do not force other connections off to do it. '(not visible to this login)' means this login cannot see some databases in sys.databases, so their state is unknown: check the login's VIEW ANY DATABASE permission. This check reads sys.databases and sys.master_files only; it does not read the error log or prove that a database can be restored.

### S42 [MEDIUM] Server permissions granted to the public server role beyond Microsoft's defaults (Security, \(instance\))

| permission | state | class | securable_id | securable | note |
|---|---|---|---|---|---|
| VIEW SERVER STATE | GRANT | SERVER | 0 | \(server\) | granted to public; every login is a member of public |

**Fix:** Do not revoke at once: every login is a member of public, so a REVOKE ... FROM public removes the permission from every login that has no other grant of it, and applications, monitoring or jobs that rely on it can stop working. First record the current rows from sys.server_permissions for public so they can be granted back, and find with the owners which logins really need each permission. For an extra permission (state GRANT, or GRANT_WITH_GRANT_OPTION on a permission that is not a default): grant it to those named logins or to a user-defined server role that holds them, then revoke it from public in an agreed window and test the applications. For a default (VIEW ANY DATABASE, or CONNECT on a default TSQL endpoint) held WITH GRANT OPTION: keep the plain GRANT and review removing only the grant option (REVOKE GRANT OPTION FOR) in an agreed window. Before removing any grant option, check whether logins have granted the permission on to others: revoking it with CASCADE also removes those grants. Microsoft says not to grant server permissions to public; leave its default VIEW ANY DATABASE and CONNECT on the default TSQL endpoints in place. This check reads sys.server_permissions only: it does not work out each login's effective permissions (a DENY to a login still wins), and it does not list DENY rows or database-level grants to the public database role.

### S43 [MEDIUM] Linked servers with a catch-all mapping to one fixed remote login (Security, \(instance\))

| linked_server | server_id | remote_login | rpc_out | data_access | note |
|---|---|---|---|---|---|
| LabLinkFixed | 1 | lab\_link\_remote | on | on | catch\-all mapping: logins without their own mapping use this remote login for the link |

**Fix:** Do not drop the linked server or its mapping at once: jobs, procedures, reports and applications may rely on it, and they stop working when the mapping changes. First record the current mappings (EXEC sp_helplinkedsrvlogin N'<linked server>') and find with the owners which logins, jobs and code use this linked server. On the remote server, check what the listed remote login can do there and cut it down to the least it needs. Then, in an agreed window, take one of two paths. Either give each local login that needs the link its own mapping (sp_addlinkedsrvlogin with @locallogin set), then remove the fixed catch-all (sp_droplinkedsrvlogin with @locallogin = NULL), because adding per-login mappings alone leaves every other login on the catch-all; removing it also hides the linked server from logins with no mapping of their own. Or make the catch-all use each login's own credentials (@useself = 'TRUE'; Windows logins may need Kerberos delegation). Then test the approved jobs and applications, and confirm that a login with no mapping of its own no longer reaches the link as the fixed remote login. rpc_out on means logins can also run remote procedures as the remote login; turn it off (EXEC master.dbo.sp_serveroption @server = N'<linked server>', @optname = N'rpc out', @optvalue = N'false') only after confirming nothing calls procedures through the link. Never put the remote password in a ticket or report. This check reads sys.servers and sys.linked_logins only: it does not list per-login mappings, does not read the stored password, and does not connect to the remote server, so it cannot tell whether the remote login works or what it is allowed to do there. A row is listed even when rpc out and data access are both off: those options turn off distributed queries and outgoing remote procedure calls, but the stored mapping stays configured.

### S44 [MEDIUM] Enabled logon triggers (run at every login) (Security, \(instance\))

| trigger | object_id | type | created | modified | note |
|---|---|---|---|---|---|
| lab\_logon\_allow | 567673070 | SQL\_TRIGGER | 2026\-12\-06 22:34:34 | 2026\-12\-06 22:34:34 | enabled LOGON trigger: runs at every login; a ROLLBACK or a failing error in it rejects the login, sysadmin too |

**Fix:** Do not drop or disable a listed logon trigger at once: it may enforce a login rule or an audit that the owners rely on. First record its definition (an administrator can script it in SSMS; this report never reads it) and find its owner and purpose. Review its code for anything that can fail or slow down a login: tables it writes to, permissions of the logins it runs as (or its EXECUTE AS), ROLLBACK paths, slow queries and distributed transactions (error 3969). A ROLLBACK in a logon trigger, or an error that dooms its transaction, rejects the login (error 17892), for sysadmin members too, and its messages go to the SQL Server error log, not to the user. Before any change, confirm that an administrator can open the dedicated administrator connection (DAC) on this server: DAC, or starting the Database Engine in minimal configuration (-f), is the documented way back in when a logon trigger blocks every connection. Test the change on a non-production server, then apply it in an agreed window with an administrator session kept open, and confirm normal logins still work. This check reads sys.server_triggers and sys.server_trigger_events only: it never reads the trigger body, so it cannot tell whether the trigger blocks anyone or how long it takes. Disabled logon triggers are not listed.

### S47 [MEDIUM] SQL Server Agent service not running or not set to start automatically (Recoverability, \(instance\))

| service | status | start_mode | note |
|---|---|---|---|
| SQL Server Agent \(MSSQLSERVER\) | Stopped | Automatic | reported state is not Running: scheduled jobs \(backups, maintenance\) and alerts may not run until it is |

**Fix:** Confirm with the server owner that Agent is meant to run here: some servers schedule backups and maintenance with another tool, and then this row is expected. If Agent should run, find out why it stopped first (the SQL Server Agent log and the Windows System event log). Then use SQL Server Configuration Manager (not the Windows Services tool) to set the SQL Server Agent service Start Mode to Automatic and start it; starting Agent does not restart the Database Engine. On a failover cluster instance, leave the start mode alone and bring the Agent resource online with the cluster tools. After it runs, check S24 and each job's history for runs missed while Agent was stopped, and take any missed backups. Consider the Agent option Auto restart SQL Server Agent if it stops unexpectedly. On Linux, Agent is turned on with mssql-conf (sqlagent.enabled) and a restart of the mssql-server service, which also restarts the Database Engine: do that only in an agreed window. This check reads the service state once; it does not prove that jobs ran or succeeded.

### S49 [MEDIUM] SQL Agent proxies for CmdExec, PowerShell or ActiveScripting granted outside sysadmin (Security, \(instance\))

| proxy | proxy_id | subsystems | grantee | grantee_type | grantee_sid | credential | credential_identity | note |
|---|---|---|---|---|---|---|---|---|
| LabProxyCmd | 1 | CmdExec, PowerShell | lab\_s49\_role | msdb role | 0x0105000000000009040000003EF4B901241196489C07289BC69C66B6 | lab\_s49\_cred | lab\_s49\_identity | Linux: these Agent subsystems are not supported here, so no job step can use this proxy on this server |
| LabProxyCmd | 1 | CmdExec, PowerShell | lab\_s49\_user | login | 0x75F779EE680FD34CBAEBFC81EF112664 | lab\_s49\_cred | lab\_s49\_identity | Linux: these Agent subsystems are not supported here, so no job step can use this proxy on this server |

**Fix:** Do not delete or disable the proxy at once: jobs that use it fail when it changes. First list the job steps that use this proxy (msdb.dbo.sysjobsteps.proxy_id, read as a sysadmin) and agree with their owners who really needs to run operating-system steps. Check what the credential identity can reach on the server, the file shares and the network, and cut it down to the least those jobs need. Then, in an agreed window, remove each principal that should not use the proxy (EXEC msdb.dbo.sp_revoke_login_from_proxy @name = N'<grantee>', @proxy_name = N'<proxy>'): jobs owned by a removed login that use this proxy then fail, so move those steps first. A grant to an msdb role (public above all) reaches every member, now and later: prefer a grant to the few named logins that need it. Remove a subsystem the proxy does not need with sp_revoke_proxy_from_subsystem. Never put the credential secret in a ticket or report. This check reads proxy metadata only: it does not read job steps or Agent role membership in msdb, does not test the credential and does not show what the identity may do. Only direct sysadmin membership is excluded: a login that is sysadmin through a Windows group or a nested server role is still listed; confirm it. A grantee shown as '(principal not found)' points to a dropped principal: match it by grantee_sid.

### S52 [MEDIUM] Cross-database ownership chaining on for the instance, or for user databases (Security, \(instance\))

| name | scope | xdb_in_use | xdb_configured | note |
|---|---|---|---|---|
| ChainOn | database | 0 | 0 | DB\_CHAINING on: can be the source or target of an ownership chain with other databases that have it on \(master, tempdb and msdb do by design\) |

**Fix:** Change nothing until the instance owner and each listed database's owner say whether cross-database ownership chaining is needed. Do not turn it off as a first step: procedures, views and functions that read objects in another database through a chain can stop working, and Microsoft says to fully test all applications, including third-party ones, before turning it off on a production server. First record the current values (the server option, and is_db_chaining_on for each database) so they can be set back. Microsoft says a local database user with elevated privileges can exploit ownership chaining to escalate permissions and potentially gain sysadmin, so for each listed database record who owns it (S33) and who can create or change objects in it (db_owner and db_ddladmin members), and review it together with TRUSTWORTHY (S04). If the server option row is listed, Microsoft recommends turning the option off for the instance and turning DB_CHAINING on only for the individual databases that need it: after testing, in an agreed change window, set DB_CHAINING ON for those databases first, then run sp_configure 'cross db ownership chaining', 0 and RECONFIGURE. For a listed database that the owner confirms does not need chaining, run ALTER DATABASE <name> SET DB_CHAINING OFF in an agreed window after testing; keep it on only for trusted, related databases whose owners and object creators you trust. Leave master, tempdb and msdb as they are: chaining is on there by design. Microsoft says the server option needs a sysadmin member and DB_CHAINING needs ALTER ANY DATABASE permission; neither needs a restart. A configured value that differs from the value in use waits for RECONFIGURE; find out who changed it first. This check reads sys.configurations, sys.databases and sys.master_files only: it does not list the objects or chains that use the setting or prove that anyone uses it.

### S53 [MEDIUM] Stored procedures in master marked to run at every service start (Security, \(instance\))

| schema | procedure | object_id | type | created | modified | scan_in_use | scan_configured | note |
|---|---|---|---|---|---|---|---|---|
| dbo | lab\_s53\_startup | 519672899 | SQL\_STORED\_PROCEDURE | 2026\-12\-06 06:12:38 | 2026\-12\-06 06:12:38 | 0 | 1 | marked startup: runs with sysadmin permissions at each service start while scan for startup procs is configured 1 |

**Fix:** Do not unmark or drop a listed procedure at once: it may do needed work at startup (for example create a global temporary table in tempdb), and something may depend on it. Find its owner and purpose first. Microsoft says a startup procedure runs every time the instance starts, with the same permissions as members of the sysadmin role, so treat one that nobody can explain as a possible security incident: keep the evidence (an administrator scripts its definition in SSMS; this report never reads it), compare the created and modified dates with your change records and the SQL Server error log, and review who is a sysadmin member, because only sysadmin members can mark a procedure for startup. Review its code for anything it runs outside SQL Server, logins or permissions it creates, and data it sends elsewhere. If the owners agree it is not needed, in an agreed change window run EXEC sp_procoption @ProcName = N'<procedure>', @OptionName = 'startup', @OptionValue = 'off' (needs sysadmin) before you change or drop the procedure itself; when the last startup procedure is unmarked, SQL Server sets scan for startup procs back to 0 on its own. Setting scan for startup procs to 0 alone leaves the mark in place, takes effect only at the next service start, and anyone who turns the option on again re-arms every marked procedure. This check reads master.sys.procedures, master.sys.schemas and sys.configurations only (plus master.sys.database_permissions to spot denies that could hide a procedure): it never reads the procedure body, so it cannot tell what the procedure does or whether it ran at the last start.

### S56 [MEDIUM] Risky legacy engine settings (priority boost, fiber mode, worker threads, affinity) (Configuration, \(instance\))

| option | value_in_use | configured | default_value | concern | pending | note |
|---|---|---|---|---|---|---|
| max worker threads | 512 | 512 | 0 | low | none | fixed worker thread limit; the default 0 lets SQL Server size it at startup |

**Fix:** Ask the server owner why each listed option was set before changing anything: some are set on purpose, for example on Microsoft Support advice or to share a host's CPUs with other instances. The concern column ranks each row. Microsoft says priority boost can interfere with smooth server functioning, should be used only in exceptional cases, and is deprecated. Microsoft recommends avoiding lightweight pooling (fiber mode) in any version because of known stability and compatibility issues; features such as hierarchyid, replication and Policy-Based Management do not work properly in fiber mode. For max worker threads Microsoft says the default 0 is best for most systems; a fixed value that is too low can leave requests waiting for a worker (THREADPOOL waits), so test any change against the real workload. Microsoft says the default affinity is best in most cases and calls affinity a specialized setting; affinity mask is deprecated in favor of ALTER SERVER CONFIGURATION SET PROCESS AFFINITY, and the same CPU must never be set in both affinity mask and affinity I/O mask. To change an option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (advanced options). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE or, for a static option, for a service restart, so plan the restart with the owner. This check reads sys.configurations only: it does not read the schedulers, process affinity set by ALTER SERVER CONFIGURATION, or the workload.

### S59 [MEDIUM] Delayed durability forced or allowed, or legacy automatic checkpoints, in user databases (Recoverability, \(instance\))

| database | setting | value | concern | note |
|---|---|---|---|---|
| DurAllowed | delayed durability | ALLOWED | low | ALLOWED: a transaction that asks for delayed durability can be lost on a crash, restart or failover after its commit; other commits stay fully durable |
| DurForced | delayed durability | FORCED | medium | FORCED: single\-database commits are delayed durable \(cross\-database, distributed and change\-tracked ones stay fully durable\), so recent commits can be lost on a crash, restart or failover |
| LegacyCkpt | target recovery time | 0 | low | legacy automatic checkpoints \(paced by the server recovery interval option\); indirect checkpoints with 60 seconds are the default for databases created on SQL Server 2016 and later |

**Fix:** Change nothing until each listed database's owner says whether the setting is intended: delayed durability and a fixed checkpoint mode can be deliberate choices for throughput. The concern column ranks each row. For DELAYED_DURABILITY = FORCED, Microsoft says commits return before their log records are written to disk, except cross-database and distributed transactions and writes to change-tracked tables, which stay fully durable; committed transactions not yet flushed are lost on a crash and also on a planned shutdown or restart; availability group and mirroring secondaries get no durability guarantee for them, and log backups and log shipping carry only transactions already written to disk. Ask the owner how much recent work the application can lose. If it can lose none, record the current value so it can be set back, test the workload with full durability (every commit then waits for its log write, so a write-heavy workload can slow down), then in an agreed window run ALTER DATABASE <name> SET DELAYED_DURABILITY = DISABLED. If the owner accepts that loss window and keeps delayed durability, schedule sys.sp_flush_log in each listed database: it hardens the commits made before the call, but later commits stay exposed until the next flush, and under FORCED a COMMIT that asks for full durability is still delayed. For ALLOWED, only transactions that ask for it (COMMIT ... WITH (DELAYED_DURABILITY = ON) or a natively compiled atomic block) are delayed durable: find that code with the owner before any change, because DISABLED makes those commits fully durable and slower. For target recovery time 0, Microsoft says indirect checkpoints with a 60-second target are the default for databases created on SQL Server 2016 and later, so a database upgraded or attached from an older version can still use automatic checkpoints paced by the server recovery interval option. Microsoft also says an online transactional workload can see performance degradation with indirect checkpoints, because the background writer can add write load. So record the current value, test with the owner, and only then, in an agreed window, run ALTER DATABASE <name> SET TARGET_RECOVERY_TIME = 60 SECONDS; it takes effect at once without a restart; watch write I/O afterwards and set it back if it hurts. Databases that are not ONLINE are not judged here (S41 lists them). This check reads sys.databases and sys.master_files only: it does not read which transactions use delayed durability, the recovery interval option, or actual recovery times.

### S63 [MEDIUM] AUTO_CREATE_STATISTICS OFF or RECURSIVE_TRIGGERS ON in user databases (Configuration, \(instance\))

| database | setting | value | concern | note |
|---|---|---|---|---|
| NoAutoCreate | auto create statistics | OFF | medium | OFF: the optimizer does not create the single\-column statistics it would use at compile time, so estimates and query plans can be poor; the default is ON |
| RecTrig | recursive triggers | ON | low | ON: an AFTER trigger can fire itself again through its own changes while the server nested triggers option allows nesting \(up to 32 levels\); the default is OFF; may be deliberate |

**Fix:** Change nothing until each listed database's owner says whether the setting is intended; this check only makes it visible. Record the current value first. AUTO_CREATE_STATISTICS OFF (medium): Microsoft recommends the default ON for most databases and says OFF can cause suboptimal query plans and degraded query performance. Some vendors turn it off on purpose and manage statistics themselves, so ask the owner (and the application vendor) first; if they agree, test ALTER DATABASE ... SET AUTO_CREATE_STATISTICS ON in an agreed window, and expect some recompiles as new statistics are created. RECURSIVE_TRIGGERS ON (low): an AFTER trigger can fire itself again through its own changes, which some designs rely on (for example hierarchy updates). Never turn it off as routine cleanup: first review each AFTER trigger in the database with its owner, because turning it off changes what those triggers do. Turning it off prevents only direct recursion of AFTER triggers; Microsoft says indirect recursion also needs the server nested triggers option set to 0, which is a separate instance-wide change for the owner. Databases that are not ONLINE are not judged here (S41 lists them). This check reads sys.databases and sys.master_files only: it does not read statistics, triggers or the server nested triggers option.

### S64 [MEDIUM] Server tuning options away from their defaults (packet size, query governor, memory, connections) (Configuration, \(instance\))

| option | value_in_use | configured | default_value | concern | pending | note |
|---|---|---|---|---|---|---|
| network packet size \(B\) | 8192 | 8192 | 4096 | low | none | packet size differs from the default 4096 bytes; Microsoft says the default is best for most applications, and clients can request their own size |
| user connections | 0 | 500 | 0 | medium | configured value waits for a service restart \(static option\) | default in use; the configured value is not in use yet |

**Fix:** These options are usually changed on purpose, so ask the server owner why each listed option was set before changing anything. The concern column ranks each row. For user connections, compare the cap with the peak number of user connections the applications open: at the cap, new connections get an error until one closes, and Microsoft says each allowed connection has overhead, so do not set it too high either. For query governor cost limit, find out which workload it guards: it refuses queries by estimated cost, so turning it off lets large queries run, and raising or lowering it changes which queries are refused. For query wait and min memory per query, Microsoft does not recommend changing query wait, and warns that a high min memory per query on a busy server can make queries wait for memory (RESOURCE_SEMAPHORE). For index create memory, Microsoft says the self-configuring default usually works; a larger value may suit off-peak index builds. For network packet size, Microsoft says the default is best for most applications; a larger size can help bulk copy or large data transfers, and encrypted connections allow at most 16,383 bytes. To change an option, record the current value and value in use first so it can be set back, test against the real workload, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (advanced options). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE or, for a static option such as user connections, for a service restart, so plan the restart with the owner. This check reads sys.configurations only: it does not read the workload, connection counts, memory grant waits or client packet sizes.

### S65 [MEDIUM] Blocked process threshold on (under 5 seconds is not recommended), or a change waiting (Configuration, \(instance\))

| bpt_in_use | bpt_configured | default_value | concern | pending | note |
|---|---|---|---|---|---|
| 3 | 3 | 0 | medium | none | on below 5 seconds: blocked process reports for tasks blocked this long; Microsoft recommends 0 \(off\) or 5 seconds or more, as low values can greatly increase the number of reports |

**Fix:** Ask the server owner why the threshold was set before changing it: blocked process reports are usually turned on on purpose, so a monitoring tool, an Extended Events session, a trace or a SQL Agent alert can collect them. Find what collects them first (sys.server_event_sessions for the blocked_process_report event, active traces, alerts) and agree with its owner. The concern column ranks each row. Under 5 seconds (medium): Microsoft's best-practice rule says set it to 0 (off) or 5 seconds or more, because low values can greatly increase the number of reports when many tasks are blocked; a common choice is the lowest value the monitoring needs, 5 or more. 5 seconds or more (low): no change is needed if the reports are wanted; set it to 0 only if the owner confirms nothing uses them, since turning it off stops those reports and any alert that depends on them. Microsoft says reporting is best effort, not real time. To change it, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure 'blocked process threshold', <seconds>; RECONFIGURE; (advanced option; it takes effect without a restart). The pending column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: it does not read Extended Events sessions, traces, alerts or current blocking.

### S66 [MEDIUM] Min server memory set (near max server memory is not recommended), or cursor threshold changed (Configuration, \(instance\))

| option | value_in_use | configured | default_value | max_memory_in_use | max_memory_configured | concern | pending | note |
|---|---|---|---|---|---|---|---|---|
| cursor threshold | 1000 | 1000 | \-1 | n/a | n/a | low | none | API server cursor keysets estimated above this many rows are built asynchronously; Microsoft says not to set it too low, as small result sets are better built synchronously; may be deliberate |
| min server memory \(MB\) | 512 | 512 | 0 | 2147483647 | 2147483647 | low | none | minimum set: SQL Server is not guaranteed to reach it, but once reached it does not free memory below it unless the value is lowered; often set on purpose, for example on a virtual machine or with several instances |

**Fix:** These options are usually set on purpose, so ask the server owner why each listed option was set before changing anything. The concern column ranks each row. Min server memory equal to or within 10% of max server memory (medium): Microsoft does not recommend setting the two the same or near the same, because once SQL Server reaches the minimum it does not free memory below it unless the value is lowered, so it can give back little memory when the operating system or other services need it (this check does not measure memory pressure). Agree a lower minimum with the owner, sized from the memory the instance needs for acceptable performance. On a virtual machine, check with the host owner first: Microsoft says a minimum there protects the buffer pool from host memory pressure. A minimum well below the maximum (low) is often deliberate, for example on a virtual machine or with several instances on one server; no change is needed if the owner confirms it. Cursor threshold (low) affects API server cursors only (SQL Server does not build Transact-SQL cursors asynchronously); Microsoft says the default -1 suits small cursor sets and not to set it too low, because small result sets are better built synchronously. Change it only if the owner confirms no application depends on the current value. To change an option, record the current value and value in use first so it can be set back, test against the real workload, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (advanced options; both take effect without a restart). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: it does not read memory use, memory pressure, the virtualization host or cursor workloads.

### S67 [MEDIUM] User options set (default SET options changed), or remote query timeout off (0) (Configuration, \(instance\))

| option | value_in_use | configured | default_value | concern | pending | options_in_use | options_configured | note |
|---|---|---|---|---|---|---|---|---|
| remote query timeout \(s\) | 0 | 0 | 600 | low | none | n/a | n/a | remote query timeout 0: remote queries and remote procedure calls this server sends never time out, unless a linked server sets its own query timeout; the default is 600 seconds; may be deliberate for long remote work |

**Fix:** These options are often set on purpose, so ask the server owner why each listed option was set before changing anything. The concern column ranks each row. User options not 0 (medium): it sets default SET options for new connections (the options_in_use column names them). A client driver or a SET statement can still override them, so the effect depends on each application; Microsoft says IMPLICIT_TRANSACTIONS in user options affects dblib connections only and has no effect on ODBC or OLE DB connections. SQL Server refuses to set user options other than 0 while the instance has contained databases (Msg 12830), so this row is not expected on such a server. Before changing it, list the applications that connect to this server and test each against the planned value: turning an option off can change query results, error handling and transactions for an application that relied on it without setting it itself. Remote query timeout 0 (low): remote queries and remote procedure calls this server sends (linked servers) never time out, unless a linked server sets its own query timeout, so a stuck remote server can hold a session and its locks indefinitely; the default is 600 seconds. Agree a limit with the owners of the linked server jobs, longer than the longest expected remote query, since a time-out stops those queries. To change an option, record the current value and value in use first so it can be set back, test against the real workload, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (both take effect without a restart; user options applies only to new connections). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: it does not read sessions, client drivers, linked server settings or remote query workloads.

### S73 [MEDIUM] PolyBase export allowed (data can be written out of the server), or legacy Hadoop connectivity set (Security, \(instance\))

| option | value_in_use | configured | default_value | concern | pending | note |
|---|---|---|---|---|---|---|
| allow polybase export | 1 | 1 | 0 | medium | none | on: PolyBase export is allowed, a path for data to leave this server; on SQL Server 2022 and later, CREATE EXTERNAL TABLE AS SELECT \(CETAS\) can write query results to CSV or Parquet files at an external data source, and on SQL Server 2019 and earlier, data can be exported to Hadoop or Azure Blob Storage through external tables; callers also need the documented CETAS permissions; may be deliberate |

**Fix:** Both options are 0 by default and may be on by design, so ask the server owner why each listed option was set before changing anything, and do not turn one off only because it is listed. The concern column ranks each row. allow polybase export: it is a path for data to leave this server, so find out who exports data and where to. In each database, list the external data sources, file formats and tables (sys.external_data_sources, sys.external_file_formats, sys.external_tables) and ask their owners which jobs or users write through them; check which logins hold ADMINISTER BULK OPERATIONS, ALTER ANY EXTERNAL DATA SOURCE and ALTER ANY EXTERNAL FILE FORMAT, which CETAS also needs. If no one needs to export, plan to turn it off; jobs that use CREATE EXTERNAL TABLE AS SELECT or write to external tables then fail, so agree that with their owners first. hadoop connectivity: Microsoft says Hadoop is no longer supported in PolyBase from SQL Server 2022; on SQL Server 2019 and earlier, check the external data sources with TYPE = HADOOP and their owners before changing it. A hadoop connectivity change needs RECONFIGURE and then a SQL Server service restart, and Microsoft says the PolyBase Engine and Data Movement services then have to be started again by hand, so plan the restart with the owner. To change an option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; and change one option at a time. The pending column says whether a configured value waits for RECONFIGURE or a service restart. S57 lists polybase enabled. This check reads sys.configurations only: it does not read external data sources, external tables, file formats, permissions or exported data.

### D03 [LOW] Left-prefix overlapping indexes (Schema, DemoShop)

| table | narrower_index | covered_by |
|---|---|---|
| dbo.Orders | IX\_Orders\_Cust | IX\_Orders\_Cust\_Date |
| dbo.Orders | IX\_Orders\_Cust\_Dup | IX\_Orders\_Cust\_Date |

**Fix:** Potential overlap: the wider index can often serve seeks that use the narrower one, but INCLUDE columns and filters are not compared. Never drop unique indexes or indexes backing PRIMARY KEY or UNIQUE constraints as part of this cleanup. Compare the full definitions and usage, check index hints that name either index, and obtain owner approval before removing any other index.

### D04 [LOW] Untrusted foreign keys / check constraints (Schema, DemoShop)

| table | constraint | kind |
|---|---|---|
| dbo.Orders | FK\_Orders\_Customers | FK |

**Fix:** Re-validate WITH CHECK CHECK CONSTRAINT in a change window so the optimizer can trust it.

### D05 [LOW] Write-only indexes (writes, no reads since startup) (Schema, DemoShop)

| table | index | writes | reads |
|---|---|---|---|
| dbo.Orders | IX\_Orders\_Cust | 1 | 0 |
| dbo.Orders | IX\_Orders\_Cust\_Date | 1 | 0 |

**Fix:** Zero recorded reads do not prove an index is unnecessary. Never drop unique indexes or indexes backing PRIMARY KEY or UNIQUE constraints as part of this cleanup. Observe usage over a full business cycle of uptime (month-end included), accounting for usage-counter resets. Compare the full definitions, including INCLUDE columns and filters, check index hints that name the index, and obtain owner approval before removing any other index.

### D07 [LOW] Orphaned database users (no matching login) (Security, DemoShop)

| user | type |
|---|---|
| lab\_orphan | SQL\_USER |

**Fix:** For each user, map it to the right login with ALTER USER <user> WITH LOGIN = <login>. Check schemas and all other owned securables (including roles, certificates and keys), permissions for which the user is the grantor, and EXECUTE AS use before considering a drop. If any exist, or you cannot verify these dependencies and application use, leave the user unchanged. Only if nobody needs it, it owns no schema or other securable, and none of those dependencies exist may you drop the user as a separately approved, tested change. If it owns a schema, leave it in place: do not change the owner or drop anything as part of this cleanup. Changing a schema owner drops every permission on the schema itself and on objects in it that have no explicit owner (grants, denies and grant options), so treat it as a separate, tested change that records those permissions first, restores them after, and checks application access. Do not use the deprecated sp_change_users_login. Built-in users (dbo, guest, INFORMATION_SCHEMA, sys) are not listed. Windows users are not listed (they can still get in through a Windows group login).

### S06 [LOW] Percent-based file growth (Configuration, \(instance\))

| database | file | type | growth | size_mb |
|---|---|---|---|---|
| master | master | ROWS | 10% | 4 |
| master | mastlog | LOG | 10% | 0 |
| msdb | MSDBData | ROWS | 10% | 15 |
| msdb | MSDBLog | LOG | 10% | 1 |
| DemoShop | DemoShop | ROWS | 10% | 37 |

**Fix:** Use fixed growth (for example 256 MB data, 128 MB log).

### S10 [LOW] 'sa' login enabled (Security, \(instance\))

| login |
|---|
| sa |

**Fix:** Disable sa once named admin logins exist. A disabled login can still be impersonated, so also review IMPERSONATE grants.

### S27 [LOW] Last full backup: native backup encryption not recorded (Security, \(instance\))

| database | last_full |
|---|---|
| DemoShop | 2026\-01\-15 08:58:12 |
| master | 2026\-01\-15 08:58:13 |
| msdb | 2026\-01\-15 08:58:14 |

**Fix:** msdb records no native backup encryption for this backup. It may still be protected another way: TDE that was on when it was taken (backup history cannot show this), encrypted storage, or a backup tool that encrypts. Verify how the backup files are protected before changing anything. If they are not protected, anyone who gets a copy of a file can restore it and read the data: encrypt backups (BACKUP ... WITH ENCRYPTION, using a certificate or asymmetric key) or use TDE, and back up that certificate and its private key to a separate safe place: without it the backup cannot be restored.

### S36 [LOW] Instant file initialization off or unconfirmed (Database Engine service) (Performance, \(instance\))

| service | ifi_enabled | note |
|---|---|---|
| \(engine service row not found\) | unknown | sys.dm\_server\_services has no row for this engine process; check the error log startup line Database Instant File Initialization |

**Fix:** Decide with the server owner first: with instant file initialization, deleted disk content is overwritten only as new data is written, so old data on the volume may stay readable inside a data file until then; Microsoft recommends it because the benefit usually outweighs that risk, and also advises restrictive permissions on detached data and backup files. If approved, in a planned change grant the Perform volume maintenance tasks right (SE_MANAGE_VOLUME_NAME) to the Database Engine service SID (Microsoft's advice, so the grant survives a service account change) or its service account in Local Security Policy (secpol.msc), then restart the Database Engine service in an agreed window and confirm the error log startup line Database Instant File Initialization: enabled, or run this check again. Limits: data files of databases with transparent data encryption (TDE) cannot use it; log files are always zeroed, except that from SQL Server 2022 log growths up to 64 MB use it without the right. These steps are for Windows; on Linux there is no Local Security Policy, so follow Microsoft's SQL Server on Linux documentation. This check reads the service setting only; it does not measure growth or restore times.

### S37 [LOW] Max degree of parallelism (MAXDOP) above Microsoft's guidance for this CPU and NUMA layout (Configuration, \(instance\))

| maxdop_in_use | maxdop_configured | numa_nodes | smallest_node_schedulers | largest_node_schedulers | schedulers | recommended_max | note |
|---|---|---|---|---|---|---|---|
| 0 | 0 | 2 | 8 | 8 | 16 | 8 | 0: one parallel query may use every scheduler up to 64, across NUMA nodes |

**Fix:** Treat Microsoft's value as a starting point to test, not a rule: agree any change with the workload owner first and measure before and after, because a lower MAXDOP can slow some large queries while it frees schedulers for other work. Check what already overrides the server value: the MAXDOP database scoped configuration, Resource Governor workload groups, MAXDOP query hints and Query Store hints, and cost threshold for parallelism (S07). If approved, record the current value so it can be set back, then set it with sp_configure 'max degree of parallelism' and RECONFIGURE in an agreed window: no restart is needed, but it clears the plan cache, so expect extra compiles for a while. It also limits parallelism for index rebuilds and DBCC CHECKDB. A configured value that differs from the value in use is waiting for RECONFIGURE. The recommended value uses online schedulers per NUMA node (soft-NUMA nodes on SQL Server 2016 and later), leaves out the DAC node and, when nodes differ, applies the guidance to each node and uses the smallest result. This check reads settings only; it does not measure parallelism waits.

### S38 [LOW] tempdb data files differ in size or growth (or use percent growth / no autogrow) (Configuration, \(instance\))

| file | size_kb | growth | max_size | issues |
|---|---|---|---|---|
| tempdev | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev2 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev3 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev4 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev5 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev6 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev7 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| tempdev8 | 8192 | 64 MB | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |
| lab\_s38\_pct | 24576 | 10% | unlimited | sizes differ; growth settings differ \(increment or max size\); percent growth; |

**Fix:** Plan this with the server owner as a normal change. Microsoft advises that all tempdb data files have the same initial size and the same fixed growth increment (for example 64 MB) and are set to autogrow, because SQL Server fills files in proportion to their free space, so uneven files get uneven use. Sizes shown are current sizes and can include autogrowth since the last start; the size tempdb gets at startup is in sys.master_files (database_id 2), so compare both before you change anything. The safe direction is to grow the smaller files to match the largest with ALTER DATABASE tempdb MODIFY FILE (SIZE, FILEGROWTH, MAXSIZE) after checking free disk space on each volume. Do not shrink tempdb files as routine cleanup: if a file is too large, agree a tested plan and window with the owner first. This check reads file settings only; it does not measure tempdb contention or use.

### S40 [LOW] Cost threshold for parallelism at the default 5 where parallel plans are possible (Configuration, \(instance\))

| ctfp_in_use | ctfp_configured | maxdop_in_use | visible_online_schedulers | note |
|---|---|---|---|---|
| 5 | 5 | 0 | 16 | default 5 in use |

**Fix:** Treat this as a tuning question for the workload owner, not a setting to change at once: Microsoft says the default 5 is a starting point, not a recommendation, and that on modern systems a higher value can keep smaller OLTP queries on serial plans. There is no single right value: cost is the optimizer's estimated relative cost, not seconds. Agree a test with the owner first and measure before and after, because a higher value can also slow larger queries that gain from parallel plans. Record the current value so it can be set back, then raise it in small steps with sp_configure 'cost threshold for parallelism' and RECONFIGURE (an advanced option) in an agreed window: no restart is needed, but RECONFIGURE of this option clears the plan cache, so expect extra compiles for a while. Observe a full business cycle before each further step, and set the recorded value back if the workload gets slower. Review max degree of parallelism (S37) with it. A configured value that differs from the value in use is waiting for RECONFIGURE. This check reads server settings only; it does not read database scoped MAXDOP, Resource Governor or query hints, and it does not measure parallelism waits or plan costs.

### S48 [LOW] Small fixed autogrowth on large data or log files (Configuration, \(instance\))

| database | file | type | growth_kb | size_mb |
|---|---|---|---|---|
| GrowthSmall | GrowthSmall | ROWS | 1024 | 1024 |
| GrowthSmall | GrowthSmall\_log | LOG | 1024 | 1024 |
| GrowthSmall | gs\_63mb | ROWS | 64512 | 1024 |

**Fix:** Review with the database owner before changing anything. This check reads settings only and does not measure how often a file grew: a pre-sized or idle file may never grow. If a file of 1 GB or more needs substantial extra space, a fixed step under 64 MB can cause repeated small growth events: each can pause the sessions that need the space, small steps can fragment the disk, and on a log file every growth adds virtual log files (VLFs). Microsoft gives about one-eighth of the file size as a starting point to test, not a fixed rule. Data files: check free disk space and instant file initialization first (without it each growth zero-fills the new space, so a larger step takes longer). Log files are always zero-filled, except that on SQL Server 2022 and later growths of up to 64 MB can use instant file initialization, so a log step above 64 MB can make each growth slower there: test the log step against the workload rather than assuming larger is better. Then set a fixed FILEGROWTH in MB with ALTER DATABASE ... MODIFY FILE in an approved change window. Changing the growth step does not move data, shrink the file or remove existing VLFs. Better still, pre-size files so autogrowth is a safety net, not routine.

### S50 [LOW] Contained database authentication on, or partially contained databases (Security, \(instance\))

| name | containment | cda_in_use | cda_configured | note |
|---|---|---|---|---|
| \(server option\) | \(instance\) | 1 | 1 | on: contained databases can be created or attached, and their users with passwords can connect without a server login |
| ContainPartial | PARTIAL | 1 | 1 | contained users with passwords can connect to this database without a server login |

**Fix:** Change nothing until each listed database's owner says whether contained users are intended. Do not turn the server option off as a first step: Microsoft says setting it to 0 disables contained database authentication for every contained database, so applications that sign in as contained users stop connecting. Also do not drop contained users or change a database's containment as cleanup; that is a separate owner-approved migration. First, in each listed database, record its users with passwords (sys.database_principals where authentication_type_desc is DATABASE) and who holds ALTER ANY USER (for example db_owner and db_accessadmin members): Microsoft says those users can grant access to the instance without the server administrators, and contained users do not appear in the server's login list. If only the server option row is listed (no database is contained), agree with the owners to set the option to 0 with sp_configure and RECONFIGURE in an approved window, after recording the current value so it can be set back. While any database is still contained, a plain RECONFIGURE does not apply 0: Microsoft documents RECONFIGURE WITH OVERRIDE for that case, and it cuts off every contained user on the instance, so treat it as a separate owner-approved, instance-wide authentication change with a tested rollback, never as routine cleanup. If contained users are needed, follow Microsoft's security best practices for contained databases: limit ALTER ANY USER, prefer Windows authentication, do not give contained users the same names as server logins, keep the guest user disabled in other databases (D08), keep AUTO_CLOSE off (S04), restrict access to the database and backup files (they hold the password hashes), and audit sign-ins with the SUCCESSFUL_DATABASE_AUTHENTICATION_GROUP and FAILED_DATABASE_AUTHENTICATION_GROUP audit action groups. A row with the option off in use means contained users cannot connect now but can as soon as it is turned on. This check reads sys.configurations, sys.databases and sys.master_files only; it does not list contained users or prove that anyone uses them.

### S51 [LOW] Default trace turned off, or waiting for RECONFIGURE (Configuration, \(instance\))

| dt_in_use | dt_configured | note |
|---|---|---|
| 0 | 0 | off: the default trace is not recording; the built\-in default is 1 \(on\) |

**Fix:** Ask the instance owner why the default trace is off before changing it: it may have been turned off on purpose. Microsoft marks the default trace as deprecated and recommends Extended Events instead, so if an Extended Events session already records what your team needs (configuration changes, object creates and drops, file growth, and similar events), leaving it off can be a valid decision; write that down. If nothing replaces it, agree with the owner to turn it back on: record the current values of 'default trace enabled' and 'show advanced options' so they can be set back, then, in an agreed change window, run sp_configure 'show advanced options', 1; RECONFIGURE; sp_configure 'default trace enabled', 1; RECONFIGURE; and set 'show advanced options' back to its recorded value. Microsoft says the change takes effect at once, without a restart; the default trace writes small rollover files (log.trc) to the instance's LOG folder, so check that folder has free space. A configured value that differs from the value in use waits for RECONFIGURE; if it is configured off, find out who changed it before the next RECONFIGURE stops the trace. This check reads sys.configurations only: it does not read sys.traces, so it does not prove the trace is running when the option is on, and it does not read the trace files or look for an Extended Events replacement.

### S55 [LOW] Backup checksum default off, or waiting for RECONFIGURE (Recoverability, \(instance\))

| bc_in_use | bc_configured | note |
|---|---|---|
| 0 | 0 | off: a backup that does not say WITH CHECKSUM may skip page\-checksum verification \(compressed backups use CHECKSUM by default; trace flag 3023 is not checked\) |

**Fix:** Ask the backup owner first: a job that explicitly says WITH CHECKSUM already uses checksums. This server default affects only backups that say neither CHECKSUM nor NO_CHECKSUM, including tools that do not expose those options, such as log shipping or maintenance plans (Microsoft names them). Microsoft says checksums can affect workload and backup throughput, so agree a test with the owner. If a backup finds a bad page, it stops with error 3043 under the default STOP_ON_ERROR, so decide who reacts to a failed backup before the change. To turn the default on, record the current value, then in an agreed window run sp_configure 'backup checksum default', 1; RECONFIGURE; (Microsoft: it takes effect immediately; set the recorded value back if backups cause trouble). A backup that says NO_CHECKSUM still overrides it. To see which backups already used checksums, read has_backup_checksums in msdb.dbo.backupset (S26 does this for the last full backup). A backup checksum does not replace a restore test or DBCC CHECKDB. A configured value that differs from the value in use waits for RECONFIGURE. This check reads sys.configurations only: it does not read how backups are taken or whether any backup used CHECKSUM.

### S57 [LOW] More surface-area options on (external scripts, Database Mail, remote access, PolyBase) (Security, \(instance\))

| option | value_in_use | configured | default_value | concern | pending | note |
|---|---|---|---|---|---|---|
| Database Mail XPs | 1 | 1 | 0 | low | none | on: Database Mail can send mail from this server; Agent alerts and job notifications often use it |
| remote access | 1 | 1 | 1 | low | none | on \(the default 1\): deprecated remote stored procedure calls between SQL Server instances are allowed; linked servers and log shipping status reports can need it |

**Fix:** Each listed option may be on by design, so do not turn one off before you know who uses it. The concern column ranks each row. For external scripts enabled, find who calls sp_execute_external_script and which logins hold EXECUTE ANY EXTERNAL SCRIPT; if no one needs R, Python or other language scripts in the engine, plan to turn it off. For Database Mail XPs, check the Database Mail profiles and accounts in msdb and the SQL Agent mail profile first: Agent alerts, operators and job notifications often need it, and turning it off silences them. For remote access, Microsoft says it is deprecated and will be removed in a future version, and that it affects servers added with sp_addlinkedserver as well as sp_addserver: leave it on while linked servers, log shipping status reports or the LSAlert job use it. Turning it off needs owner review, a workload test and a service restart; plan any move away from remote stored procedure calls as separate application work. For polybase enabled, list the external data sources and tables in each database (sys.external_data_sources, sys.external_tables) and ask their owners. To change an option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (Database Mail XPs is an advanced option). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE or, for a static option such as remote access, for a service restart, so plan the restart with the owner. This check reads sys.configurations only: it does not read who calls these features, the mail configuration, linked servers or external data sources.

### S58 [LOW] Server default fill factor below 100, or a change waiting for a restart (Configuration, \(instance\))

| ff_in_use | ff_configured | default_value | pending | note |
|---|---|---|---|---|
| 0 | 90 | 0 | configured value waits for a service restart \(static option\) | full pages \(0 or 100\) in use; the configured lower default is not in use yet |

**Fix:** Ask the server owner why the server default was set before changing it: some teams set a lower default on purpose to leave room for inserts and reduce page splits. Per-index FILLFACTOR (CREATE INDEX or ALTER INDEX ... REBUILD WITH (FILLFACTOR = n)) is the usual tool, because it leaves free space only where an index needs it. Microsoft calls this an advanced option to be changed only by an experienced database professional. The server default applies when an index is created without its own FILLFACTOR; a rebuild that does not name FILLFACTOR keeps the index's stored fill factor, so changing the default neither rewrites existing pages nor changes existing indexes. Before a change, read sys.indexes.fill_factor in each database and give an explicit FILLFACTOR to the indexes that need free space. To change it, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure 'fill factor', 100; RECONFIGURE; (advanced option; 0 and 100 are the same). Microsoft says the server must be restarted before the new value takes effect, so plan the restart with the owner. Changing an existing index's fill factor needs an explicit ALTER INDEX ... REBUILD WITH (FILLFACTOR = n): that is separate, owner-approved maintenance that uses log and disk space and can block. The pending column says whether a configured value waits for a restart. This check reads sys.configurations only: it does not read per-index fill factors, page splits or page density.

### S60 [LOW] Forced parameterization or row versioning (snapshot isolation, read committed snapshot) in user databases (Performance, \(instance\))

| database | setting | value | note |
|---|---|---|---|
| ParamForced | parameterization | FORCED | FORCED: eligible literals in ad hoc queries become parameters \(Microsoft lists exceptions\), so queries that differ only in values can share one plan that may suit some values badly; may be deliberate |
| RcsiOn | read committed snapshot | ON | ON: READ COMMITTED reads use row versions instead of shared locks, so readers and writers block each other less, and changes keep row versions in the version store \(tempdb, or this database when ADR is on\); may be deliberate |
| SnapAllow | allow snapshot isolation | ON | ON: transactions may use SNAPSHOT isolation, and changes keep row versions in the version store \(tempdb, or this database when ADR is on\); may be deliberate |

**Fix:** Change nothing until each listed database's owner says whether the setting is intended: all three are often deliberate, and this check only makes them visible. Never turn a listed setting off as routine cleanup. For PARAMETERIZATION FORCED, Microsoft says it can cut compilations for workloads with many similar ad hoc queries, but because eligible literals become parameters the optimizer can choose plans that suit some values badly and is less likely to use indexed views or indexes on computed columns. If the owner suspects bad plans, compare plans and timings for the affected queries first; a TEMPLATE plan guide with the PARAMETERIZATION SIMPLE hint can change one query form without changing the database. Changing the database option changes parameterization for eligible statements across the database (Microsoft lists exceptions), and Microsoft says setting it flushes that database's cached plans, so record the current value, test with the owner, and change it only in an agreed window. For ALLOW_SNAPSHOT_ISOLATION and READ_COMMITTED_SNAPSHOT, Microsoft says changes keep row versions in the version store: in tempdb, or in the database itself when accelerated database recovery (ADR) is on. Watch that space: size tempdb (or the database) for it, and look for long-running transactions, which keep old versions from being cleaned up. Turning ALLOW_SNAPSHOT_ISOLATION off makes transactions that ask for SNAPSHOT isolation fail. Turning READ_COMMITTED_SNAPSHOT off makes READ COMMITTED reads take shared locks again, so readers and writers can block each other, and code written for versioned reads may behave differently; Microsoft also says the ALTER DATABASE that changes it must be the only connection in the database. So treat either change as a tested application change with the owner, never a quick fix. A PENDING row is a change still in progress: check it again later before acting. Databases that are not ONLINE are not judged here (S41 lists them). This check reads sys.databases and sys.master_files only: it does not read which sessions use these isolation levels, plan quality, or version store size.

### S61 [LOW] Change data capture or replication (publication, merge publication, distribution) in user databases (Configuration, \(instance\))

| database | feature | log_reuse_wait | note |
|---|---|---|---|
| CdcOn | change data capture | NOTHING | CDC on: the log truncation point does not advance until the capture process has read the changes marked for capture \(the CDC capture job, or the Log Reader Agent when transactional replication also runs\), so if that process stops, the log can keep growing; may be deliberate |

**Fix:** Change nothing until each listed database's owner confirms the feature is intended: change data capture and replication are usually deliberate, and this check only makes them visible. Never disable change data capture or remove replication as routine cleanup: disabling CDC drops its change tables and the change data in them, and removing replication breaks the subscribers that depend on it. For a change data capture database, Microsoft says the log truncation point does not advance until the capture process has read the changes marked for capture, even in SIMPLE recovery. If tables are enabled for capture, confirm the applicable capture process is running: the CDC capture job under SQL Server Agent, or the Log Reader Agent when transactional replication supplies capture (then there is no separate capture job); database-level CDC enablement alone need not create a capture job. sys.sp_cdc_help_jobs, run in that database by a db_owner member, lists the CDC job configuration only, not whether a job is running: check the Agent job history for that. For a transactional publication, confirm the Log Reader Agent is running (Replication Monitor). For a distribution database, confirm the distribution agents and the distribution cleanup job are running and watch its size. The log_reuse_wait column is the reason recorded at the last checkpoint, not current pressure: a short REPLICATION wait is normal while the capture process or Log Reader Agent catches up. If REPLICATION stays and the log keeps growing, have the DBA find why the job stopped and restart it with the owner (D10 also shows log space held in each database). Never mark transactions as already replicated (sp_repldone) or switch the recovery model just to free log space: that can lose changes the capture process or subscribers still need. Databases that are not ONLINE are not judged here (S41 lists them). This check reads sys.databases and sys.master_files only: it does not read job status, agent history, latency or log size, and it does not list subscriber databases (sys.databases.is_subscribed is not used and always returns 0).

### S62 [LOW] Asynchronous statistics update (AUTO_UPDATE_STATISTICS_ASYNC) on in user databases (Configuration, \(instance\))

| database | value | note |
|---|---|---|
| AsyncNoEff | ON \(no effect\) | ON \(no effect\): AUTO\_UPDATE\_STATISTICS is OFF, so this option does nothing until that is on \(D12 lists AUTO\_UPDATE\_STATISTICS OFF\) |
| StatsAsync | ON | ON: queries can compile with out\-of\-date statistics while a background request updates them, so a plan may suit the data badly until then; may be deliberate for more predictable response times |

**Fix:** Change nothing until each listed database's owner says whether the setting is intended: it is often deliberate, and this check only makes it visible. Never turn it off as routine cleanup. Microsoft says that with AUTO_UPDATE_STATISTICS_ASYNC, queries compile with the existing statistics even when they are out of date, and the update follows soon after; it can give more predictable response times. Microsoft suggests synchronous updates around operations that change much of the data (a truncate or a large bulk update) unless statistics are updated by hand afterwards, so if the owner suspects bad plans, update statistics after large data changes before changing the option. Microsoft also says to set it OFF before putting a database in SINGLE_USER mode, because its background request holds a connection to the database. On SQL Server 2022 and later, the ASYNC_STATS_UPDATE_WAIT_AT_LOW_PRIORITY database scoped configuration can reduce blocking from the background update. An ON (no effect) row means AUTO_UPDATE_STATISTICS is OFF, so the option does nothing until that is on (D12 lists it). Record the current value, test with the owner and change the setting only in an agreed window. Databases that are not ONLINE are not judged here (S41 lists them). This check reads sys.databases and sys.master_files only: it does not read statistics or their age.

### S68 [LOW] Default language or two digit year cutoff changed (date strings can convert differently), or a change waiting (Configuration, \(instance\))

| option | value_in_use | configured | default_value | language_in_use | language_configured | pending | note |
|---|---|---|---|---|---|---|---|
| default language | 23 | 23 | 0 | British English \(langid 23, dateformat dmy, datefirst 1\) | British English \(langid 23, dateformat dmy, datefirst 1\) | none | logins created without DEFAULT\_LANGUAGE get this language; it sets their date format and first day of the week and the language of server messages, so a date string such as 01/02/2026 can convert to another date than on a us\_english server; existing logins keep their own language and a client can set another per session; may be deliberate |
| two digit year cutoff | 2030 | 2030 | 2049 | n/a | n/a | none | two\-digit years in date strings convert to years 1931 to 2030 \(default 2049: 1950 to 2049\), so the same string can give another century than on a default server; Microsoft recommends four\-digit years; may be deliberate, for example to match OLE Automation clients, which use 2030 |

**Fix:** These options are often set on purpose, so ask the server owner why each listed option was set before changing anything, and find which applications send date strings. Two digit year cutoff: it decides the century of two-digit years in date strings SQL Server converts (the default 2049 reads 50 as 1950 and 49 as 2049); Microsoft says leave it at the default for backward compatibility and use four-digit years. Changing it back changes how existing two-digit strings convert, so test against the real applications first. Default language: it applies only to logins created afterwards without DEFAULT_LANGUAGE; existing logins keep their own language (see sys.server_principals.default_language_name), and a client can set another per session. The language sets the date format, the first day of the week and the language of server messages. Changing the option does not change existing logins; change a login's language only with its owner (ALTER LOGIN ... WITH DEFAULT_LANGUAGE). In code, prefer language-independent date strings (yyyymmdd, or yyyy-mm-ddThh:mm:ss) so results do not depend on either setting. To change an option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (two digit year cutoff is an advanced option; both take effect without a restart). The pending column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations and sys.syslanguages only: it does not read logins' own languages, contained database languages, client session settings or application date handling.

### S69 [LOW] Remote login timeout off (0), or access check cache sizes set by hand, or a change waiting (Configuration, \(instance\))

| option | value_in_use | configured | default_value | pending | note |
|---|---|---|---|---|---|
| access check cache bucket count | 256 | 256 | 0 | none | number of hash buckets of the access check result cache set by hand \(0 lets SQL Server manage it; on SQL Server 2016 and later that means 256\); Microsoft recommends changing it only when Microsoft support directs, with bucket count to quota at 1:4; may be deliberate |
| access check cache quota | 1024 | 1024 | 0 | none | number of entries the access check result cache holds set by hand \(0 lets SQL Server manage it; on SQL Server 2016 and later that means 1,024\); Microsoft recommends changing it only when Microsoft support directs, with bucket count to quota at 1:4; may be deliberate |
| remote login timeout \(s\) | 0 | 0 | 10 | none | remote login timeout 0: logins this server makes to linked servers wait without a time\-out, unless a linked server sets its own connect timeout, so an unreachable remote server can hold the session; the default is 10 seconds; may be deliberate |

**Fix:** These options are usually left at their defaults, so ask the server owner why each listed option was set before changing anything. Remote login timeout 0: logins this server makes to linked servers wait without a time-out unless a linked server sets its own connect timeout (sp_serveroption 'connect timeout'; see connect_timeout in sys.servers), so an unreachable remote server can hold a session and any locks it has; the default is 10 seconds. Agree a limit with the owners of the linked server jobs, longer than the slowest expected remote login, since a time-out makes that login fail. Access check cache bucket count or quota not 0: 0 lets SQL Server size the access check result cache itself, and Microsoft recommends changing these options only when Microsoft support directs, with bucket count to quota at 1:4. Find out whether support asked for the value and whether that reason still holds before setting it back to 0: a smaller cache can raise CPU use when permissions are checked again, and a larger one uses more memory. To change an option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (both access check cache options are advanced options; all three take effect without a restart). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: it does not read linked server settings, the access check cache's actual size or memory use, or remote login workloads.

### S70 [LOW] Media retention set, or max text repl size changed (LOB replication limit), or a change waiting (Configuration, \(instance\))

| option | value_in_use | configured | default_value | pending | note |
|---|---|---|---|---|---|
| max text repl size \(B\) | \-1 | \-1 | 65536 | none | no size limit \(\-1\) other than the data type's for LOB data one INSERT, UPDATE, WRITETEXT or UPDATETEXT adds to a replicated or captured column; applies to transactional replication and change data capture only; may be deliberate |
| media retention | 7 | 7 | 0 | none | backup sets written without RETAINDAYS or EXPIREDATE expire 7 day\(s\) after the backup; until then a BACKUP WITH INIT onto the same media stops instead of overwriting them unless it uses SKIP or FORMAT, so a scheduled job that reuses a backup file can fail; appending \(NOINIT\) is not stopped; may be deliberate |

**Fix:** These options are usually left at their defaults (max text repl size 65536 bytes, media retention 0 days), so ask the server owner why each listed option was set before changing anything. Media retention: BACKUP gives every backup set written without RETAINDAYS or EXPIREDATE this many days before it expires, and a later BACKUP WITH INIT onto media that still holds an unexpired backup set stops instead of overwriting it unless it uses SKIP or FORMAT. Check with the backup owner which jobs reuse backup files and how long backups must be kept. Do not add SKIP or FORMAT to a job just to get past the stop: both overwrite the backups the setting was meant to keep, so first confirm that copies exist elsewhere. The setting only stops SQL Server from overwriting; it does not stop files being deleted or replaced outside SQL Server, and a backup's RETAINDAYS or EXPIREDATE overrides it. Max text repl size: it applies only to transactional replication and change data capture. A value below the largest LOB change the replicated or captured columns get makes that INSERT or UPDATE fail (Msg 7139); -1 or a large value lets large LOB changes through, which the log, the distribution database and change tables then carry. Agree a value with the replication or change data capture owner from the real largest values before changing it. To change an option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (media retention is an advanced option; both take effect without a restart). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: it does not read backup history, backup files or their expiration dates, publications, capture instances or LOB sizes.

### S71 [LOW] Automatic soft-NUMA turned off, or PH timeout (full-text) changed, or a change waiting (Configuration, \(instance\))

| option | value_in_use | configured | default_value | pending | note |
|---|---|---|---|---|---|
| automatic soft\-NUMA disabled | 0 | 1 | 0 | configured value waits for a service restart \(static option\) | automatic soft\-NUMA in use \(0\); the configured value is not in use yet |
| PH timeout \(s\) | 120 | 120 | 60 | none | the full\-text protocol handler waits 120 second\(s\), more than the default 60, to connect to a database before it reports a time\-out for the row; Microsoft suggests a higher value when connections time out because of temporary network issues; only matters where full\-text indexes are populated; may be deliberate |

**Fix:** These options are usually left at their defaults (automatic soft-NUMA disabled 0, PH timeout 60 seconds), so ask the server owner why each listed option was set before changing anything. Automatic soft-NUMA disabled 1: it matters only when a hardware NUMA node or socket has more than eight physical cores; check the error log at startup and sys.dm_os_nodes for the node layout. It may be deliberate: manual soft-NUMA set in the registry needs automatic soft-NUMA off, and some owners turn it off after their own tests. Do not change it only because it is listed. A pending row (configured value not in use) is applied at the next service start, including an unplanned restart, so agree with the owner which value should be in use before that happens. To change it, record the current value and value in use first so it can be set back, then in an agreed window follow Microsoft's order: stop SQL Server Agent, run ALTER SERVER CONFIGURATION SET SOFTNUMA ON (or OFF), restart the SQL Server service, then start SQL Server Agent (if Agent stops between the change and the restart, it can set the change back). Compare the workload before and after. PH timeout: it is how long the full-text protocol handler waits to connect to a database before it reports a time-out for a row, which the full-text gatherer retries later; it matters only where full-text indexes are populated. Microsoft suggests a higher value when those connections time out because of temporary network issues, so a raised value is often deliberate. Check the full-text crawl logs for connection time-outs with the full-text owner before changing it, then record the current value and run sp_configure 'PH timeout (s)', <value>; RECONFIGURE; in an agreed window (it is an advanced option). Change one option at a time. The pending column says whether a configured value waits for RECONFIGURE or a service restart. This check reads sys.configurations only: it does not read core counts, NUMA nodes, schedulers, the error log, full-text catalogs or crawl logs.

### S72 [LOW] ADR cleaner thread count or ADR preallocation factor changed, or a change waiting (Configuration, \(instance\))

| option | value_in_use | configured | default_value | pending | adr_databases | note |
|---|---|---|---|---|---|---|
| ADR Cleaner Thread Count | 2 | 2 | 1 | none | 0 | the ADR cleaner may use up to 2 threads \(default 1; never more than the logical CPUs\) to remove page versions that are no longer needed from the persistent version store; more threads can clean faster but use more CPU; the setting is used from SQL Server 2022 and in Azure SQL Managed Instance, so on SQL Server 2019 cleanup stays single\-threaded whatever the value; Microsoft advises small steps, and only after checking that cleanup is not slowed or blocked by the workload; matters only for databases with accelerated database recovery on \(adr\_databases\); may be deliberate |
| ADR Preallocation Factor | 8 | 8 | 4 | none | 0 | ADR preallocation factor 8 in use, above the default 4: the background thread preallocates more persistent version store pages at a time \(commonly 8 chunks of 512 pages\); Microsoft warns that a value set too high can contend with other allocations and reduce overall performance; matters only for databases with accelerated database recovery on \(adr\_databases\); may be deliberate |

**Fix:** These options are usually left at their defaults (ADR Cleaner Thread Count 1, ADR Preallocation Factor 4), so ask the server owner why each listed option was set before changing anything. Both matter only for databases with accelerated database recovery on; the adr_databases column counts them (list them with SELECT name FROM sys.databases WHERE is_accelerated_database_recovery_on = 1). Do not change an option only because it is listed. ADR Cleaner Thread Count above 1: Microsoft documents this setting for SQL Server 2022 and later and Azure SQL Managed Instance; on a SQL Server 2019 build that has the option row, the cleaner stays single-threaded, so the value has no effect there. Where it applies, Microsoft suggests raising it only when the persistent version store shrinks too slowly, in small steps (for example 2, then 4), and only after checking that cleanup is not slowed or blocked by long transactions or other workload causes (see Monitor and troubleshoot accelerated database recovery); more threads use more CPU, so a raised value can be deliberate on servers with many ADR databases. ADR Preallocation Factor: a higher value can help when the tx_version_optimized_insert_stats Extended Event shows foreground_allocation_percent well above zero, but Microsoft warns that a value set too high can contend with other allocations and reduce overall performance; take a performance baseline first. Microsoft recommends resetting a 0 left by the SQL Server 2019 CU12 and earlier known issue to the designed default 4. To change either option, record the current value and value in use first so it can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (both are advanced options), change one option at a time, and compare the persistent version store size and the workload before and after. The pending column says whether a configured value waits for RECONFIGURE or a service restart. This check reads sys.configurations and sys.databases only: it does not read persistent version store size, cleaner activity, Extended Events or CPU use.

### S74 [LOW] Tempdb memory-optimized metadata or backup compression algorithm advisory (Configuration, \(instance\))

| option | value_in_use | configured | in_use_detail | configured_detail | pending | note |
|---|---|---|---|---|---|---|
| tempdb metadata memory\-optimized | 0 | 1 | off | on | configured value waits for a service restart \(static option\) | memory\-optimized tempdb metadata can reduce metadata latch contention; review memory consumption and feature limits with the owner; may be deliberate; configured on is not proof it is in use |

**Fix:** Ask the owner why each option was selected; do not disable solely because it is listed. Memory-optimized tempdb metadata may improve metadata latch contention; monitor workload and memory consumption, and review version-specific feature limits before changing it. A static change needs an owner-planned service restart, not an immediate restart. For backup compression algorithm, 1 is default MS_XPRESS and 0 means no explicit algorithm selection (MS_XPRESS baseline); this does not prove whether backups use compression or which algorithm existing backups used. 2 identifies Intel QAT (QAT_DEFLATE); verify supported platform, libraries and offload capability before choosing it. 3 identifies ZSTD (SQL Server 2025+); other in-range numbers are unassessed, not assumed to be QAT. Check the backup jobs and restore targets with their owners, monitor workload CPU and backup duration, and test restore compatibility on the intended restore servers before an owner-approved change. Record configured and in-use values first so they can be set back, change one option at a time in an agreed window, and follow the version-specific configuration instructions. The pending column follows is_dynamic: dynamic changes wait for RECONFIGURE, static changes for a service restart. This check reads only the two configuration rows, not feature usage, memory pressure, hardware capability or backup history.

## Context (no action implied)

### S12 Top waits since startup

| wait_type | seconds | pct |
|---|---|---|
| LCK\_M\_U | 5.2 | 30.5 |
| CHKPT | 3.4 | 20.0 |
| WRITELOG | 1.6 | 9.7 |
| PAGEIOLATCH\_UP | 1.1 | 6.4 |
| SLEEP\_PHYSMASTERDBREADY | 1.0 | 5.7 |
| CXCONSUMER | .8 | 4.9 |
| LCK\_M\_S | .7 | 4.1 |
| CXSYNC\_PORT | .5 | 3.1 |

### S14 Top queries by total CPU

| database | execs | cpu_ms | logical_reads | statement_110ch |
|---|---|---|---|---|
| DemoShop | 40 | 669 | 78960 | SELECT @x = SUM\(Qty \* Price\) FROM dbo.OrderLines WHERE Sku = CONCAT\('?', @i\) |
| DemoShop | 40 | 308 | 33800 | SELECT @x = SUM\(Total\) FROM dbo.Orders WHERE Status = \(@i % ?\) AND OrderDate &gt; DATEADD\(day, \-?, sysdatetime\(\)\) |
| DemoShop | 40 | 44 | 4600 | SELECT @x = COUNT\(\*\) FROM dbo.Customers WHERE Email LIKE CONCAT\('?', @i, '?'\) |
| DemoShop | 1 | 2 | 2653 | UPDATE TOP \(?\) dbo.Orders SET CustomerID = CustomerID \+ ? WHERE OrderID % ? = ? |
| ? | 1 | 0 | 197 | select @configcount = count\(\*\) from sys.configurations where lower\(name collate Latin1\_General\_CI\_AS\) like |

### S45 Enabled server-level DDL triggers (context)

| trigger | object_id | type | ddl_events | created | modified |
|---|---|---|---|---|---|
| lab\_ddl\_createdb | 583673127 | SQL\_TRIGGER | 1 | 2026\-12\-06 22:34:34 | 2026\-12\-06 22:34:34 |
| tr\_MScdc\_db\_ddl\_event | 599673184 | SQL\_TRIGGER | 2 | 2026\-12\-06 22:34:35 | 2026\-12\-06 22:34:35 |

### S77 Hybrid post-quantum TLS: not possible on this version or platform, or unknown

| major_version | reported_windows_build | verdict |
|---|---|---|
| 16 | unknown | NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3 |

NOT POSSIBLE: this SQL Server version or platform has no TLS 1.3, so it cannot use hybrid post-quantum TLS. UNKNOWN: this check cannot tell. T-SQL does not show the TLS version, the enabled groups or the negotiated group of a connection. The Windows build comes from @@VERSION and may differ from the operating system.

### S78 Current T-SQL connections: protocol value, encryption and transport

| protocol_version | encrypt_option | transport | connections |
|---|---|---|---|
| 0x74000004 | TRUE | TCP | 1 |

A snapshot of current connections, this collector's own included. protocol_version is shown as stored and is not translated to a TDS version. encrypt_option says whether a connection is encrypted, not which TLS version or key exchange group it used.

### S79 Certificates and asymmetric keys in master

| object | name | algorithm | key_length |
|---|---|---|---|
| certificate | LabBackupCert | not shown by the catalog | 3072 |
| certificate | LabSafeCert | not shown by the catalog | 3072 |
| certificate | LabTdeCert | not shown by the catalog | 3072 |
| certificate | LabUnusedCert | not shown by the catalog | 3072 |

Public-key objects for your cryptography inventory. RSA of any length is not post-quantum. Do not drop or replace a certificate or key because of this list: TDE databases and encrypted backups need it to restore.

### D06 File sizes - DemoShop

| file | type | size_mb | max_mb |
|---|---|---|---|
| DemoShop | ROWS | 41 | unlimited |
| DemoShop\_log | LOG | 264 | 2097152 |

## Check errors
- S34: not run: check added after this sample was generated
- S75: not run: check added after this sample was generated

---
Generated by sql-healthcheck-kit. Every fix is for your DBA to review and run in a change window.
