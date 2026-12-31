"""Read-only SQL Server health-check queries.

Every query is a SELECT over catalog views, DMVs, msdb.dbo.backupset,
msdb.dbo.suspect_pages or the msdb SQL Agent job tables (granted columns only).
No DBCC, no xp_/sp_ calls, no writes, no reads of user table rows.
Designed for a least-privilege login (see sql/grant-reader.sql):
VIEW SERVER STATE + VIEW ANY DEFINITION + CONNECT ANY DATABASE
+ SELECT on msdb.dbo.backupset + column-level SELECT on msdb sysjobs,
sysjobhistory, sysjobschedules and sysschedules (no SQLAgentReaderRole).
msdb.dbo.suspect_pages is readable by anyone with access to msdb (Microsoft Learn),
so it needs no extra grant.

SERVER_CHECKS run once in master; DB_CHECKS run in each user database.
PRIV_PROBE (server) and DB_PRIV_PROBE (each database) run first; see runner.collect.
severity 'info' checks are context only and never become findings.
"""

# S79 (master) and D13 (each user database): the same public-key inventory. Without VIEW DEFINITION
# the catalog views hide objects without an error, so the last branch marks the list as not judged.
# S79 names master in that test and D13 uses DB_NAME(), so the two SQL texts stay distinct.
# https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-certificates-transact-sql
# https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-asymmetric-keys-transact-sql
PUBLIC_KEYS = {
    "area": "Security",
    "sql": """SELECT 'certificate', name, 'not shown by the catalog', key_length
FROM sys.certificates WHERE name NOT LIKE N'##%'
UNION ALL
SELECT 'asymmetric key', name, ISNULL(algorithm_desc, 'unknown'), key_length
FROM sys.asymmetric_keys WHERE name NOT LIKE N'##%'
UNION ALL
SELECT 'unknown', 'unknown', 'unknown', 0
WHERE ISNULL(HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'VIEW DEFINITION'), 0) <> 1""",
    "cols": ["object", "name", "algorithm", "key_length"], "severity": "info",
    "unjudged": {"col": "object", "value": "unknown",
                 "error": "not judged: this login has no VIEW DEFINITION here, so keys and certificates may be "
                          "hidden"},
    "note": "Public-key objects for your cryptography inventory. RSA of any length is not post-quantum. Do "
            "not drop or replace a certificate or key because of this list: TDE databases and encrypted "
            "backups need it to restore.",
}

SERVER_CHECKS = [
    {
        "id": "S01", "title": "Server version and uptime", "area": "Inventory",
        "sql": """SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)),
 CAST(SERVERPROPERTY('ProductLevel') AS varchar(30)),
 CAST(SERVERPROPERTY('Edition') AS varchar(60)),
 (SELECT cpu_count FROM sys.dm_os_sys_info),
 (SELECT physical_memory_kb/1024 FROM sys.dm_os_sys_info),
 (SELECT DATEDIFF(hour, sqlserver_start_time, SYSDATETIME()) FROM sys.dm_os_sys_info)""",
        "cols": ["version", "level", "edition", "cpus", "ram_mb", "uptime_h"], "severity": "info",
    },
    {
        "id": "S02", "title": "Databases without a recent full backup (7 days)", "area": "Recoverability",
        "sql": """SELECT d.name, d.recovery_model_desc,
 ISNULL(CONVERT(varchar(19), MAX(b.backup_finish_date), 120), 'NEVER')
FROM sys.databases d
LEFT JOIN msdb.dbo.backupset b ON b.database_name = d.name AND b.type = 'D'
WHERE d.name <> 'tempdb' AND d.state = 0
GROUP BY d.name, d.recovery_model_desc
HAVING MAX(b.backup_finish_date) IS NULL OR MAX(b.backup_finish_date) < DATEADD(day, -7, GETDATE())""",
        "cols": ["database", "recovery_model", "last_full"], "severity": "high",
        "fix": "Schedule full backups (weekly or nightly) and test a restore. System databases (master, msdb, model) need backups too.",
    },
    {
        "id": "S03", "title": "FULL recovery databases without log backups (24 h)", "area": "Recoverability",
        "sql": """SELECT d.name, ISNULL(CONVERT(varchar(19), MAX(b.backup_finish_date), 120), 'NEVER')
FROM sys.databases d
LEFT JOIN msdb.dbo.backupset b ON b.database_name = d.name AND b.type = 'L'
WHERE d.recovery_model = 1 AND d.name NOT IN ('model') AND d.state = 0
GROUP BY d.name
HAVING MAX(b.backup_finish_date) IS NULL OR MAX(b.backup_finish_date) < DATEADD(hour, -24, GETDATE())""",
        "cols": ["database", "last_log_backup"], "severity": "high",
        "fix": "The log may grow, but missing msdb history alone does not prove blocked log reuse. "
               "Check D10 (log_reuse_wait_desc, recorded at the last checkpoint) and confirm the real "
               "backup strategy and restore needs with the owner, including external backups or purged history. "
               "With owner approval, schedule log backups to meet the recovery-point objective and test restores. "
               "Preserve the log-backup chain; do not change recovery model as a shortcut. Any recovery-model "
               "change needs separate owner approval, a plan for the log-backup chain and point-in-time restore, "
               "and checks for availability groups, log shipping, replication and mirroring.",
    },
    {
        # Quality of the most recent full backup (type 'D', copy-only included) per online
        # database, from msdb.dbo.backupset bit columns: has_backup_checksums, is_damaged,
        # is_copy_only. BACKUP defaults to NO_CHECKSUM, except for compressed backups or when
        # the 'backup checksum default' server option is on.
        # A copy-only full cannot be a differential base, so "copy-only fulls only" means no
        # regular full is on record. Databases with no full of any copy at all are S02's job.
        # History rows are matched by name AND the current database_guid (sys.database_recovery_status),
        # so a dropped-and-recreated database never inherits an older namesake's backups. Only retained
        # fulls matching the current name and database_guid count; a restore that changes the GUID
        # excludes earlier history. S02 matches by name only, so when the only fulls on record belong
        # to an older copy (other non-NULL GUID), S26 reports 'no full since recreated or restored'
        # instead. A NULL backupset.database_guid is unknown provenance, not proof of an older copy:
        # when no current-copy full exists and any NULL-GUID full is on record (alone or mixed with
        # older-copy fulls), S26 reports 'history unknown' with last_full 'UNKNOWN'.
        # backup_set_id breaks ties between equal finish times (datetime is not unique).
        # sys.database_recovery_status rows need VIEW ANY DATABASE (granted to public by default);
        # if it is revoked the checks return no rows, so the lab proof gate fails rather than passes.
        # https://learn.microsoft.com/sql/relational-databases/system-tables/backupset-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-database-recovery-status-transact-sql
        # https://learn.microsoft.com/sql/t-sql/statements/backup-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/backup-restore/copy-only-backups-sql-server
        "id": "S26", "title": "Last full backup without CHECKSUM, damaged, or copy-only only", "area": "Recoverability",
        "sql": """SELECT d.name, ISNULL(CONVERT(varchar(19), f.backup_finish_date, 120),
   CASE WHEN n.backup_set_id IS NULL THEN 'NONE FOR THIS COPY' ELSE 'UNKNOWN' END),
 CASE WHEN f.backup_set_id IS NULL AND n.backup_set_id IS NOT NULL
   THEN 'some fulls on record have no database_guid (history unknown); '
 WHEN f.backup_set_id IS NULL THEN 'no full since recreated or restored; '
 ELSE CONCAT(CASE WHEN f.is_damaged = 1 THEN 'DAMAGED (taken despite errors); ' ELSE '' END,
        CASE WHEN ISNULL(f.has_backup_checksums, 0) = 0 THEN 'no CHECKSUM; ' ELSE '' END,
        CASE WHEN r.backup_set_id IS NULL THEN 'copy-only fulls only; ' ELSE '' END) END
FROM sys.databases d
JOIN sys.database_recovery_status rs ON rs.database_id = d.database_id AND rs.database_guid IS NOT NULL
OUTER APPLY (SELECT TOP (1) b.backup_set_id, b.backup_finish_date, b.has_backup_checksums, b.is_damaged
 FROM msdb.dbo.backupset b
 WHERE b.database_name = d.name AND b.database_guid = rs.database_guid AND b.type = 'D'
 ORDER BY b.backup_finish_date DESC, b.backup_set_id DESC) f
OUTER APPLY (SELECT TOP (1) b2.backup_set_id FROM msdb.dbo.backupset b2
 WHERE b2.database_name = d.name AND b2.database_guid = rs.database_guid AND b2.type = 'D'
   AND b2.is_copy_only = 0) r
OUTER APPLY (SELECT TOP (1) b3.backup_set_id FROM msdb.dbo.backupset b3
 WHERE b3.database_name = d.name AND b3.type = 'D'
   AND b3.database_guid IS NOT NULL AND b3.database_guid <> rs.database_guid) o
OUTER APPLY (SELECT TOP (1) b4.backup_set_id FROM msdb.dbo.backupset b4
 WHERE b4.database_name = d.name AND b4.type = 'D' AND b4.database_guid IS NULL) n
WHERE d.name <> 'tempdb' AND d.state = 0
  AND ((f.backup_set_id IS NOT NULL
        AND (ISNULL(f.has_backup_checksums, 0) = 0 OR f.is_damaged = 1 OR r.backup_set_id IS NULL))
       OR (f.backup_set_id IS NULL AND (o.backup_set_id IS NOT NULL OR n.backup_set_id IS NOT NULL)))""",
        "cols": ["database", "last_full", "issues"], "severity": "medium",
        "fix": "Take full backups WITH CHECKSUM (or turn on the 'backup checksum default' server option) so "
               "the backup verifies page checksums and records a backup checksum. With the default "
               "STOP_ON_ERROR a bad page stops the backup; CONTINUE_AFTER_ERROR lets it finish and marks it "
               "damaged. Checksums do not prove a backup restores: test a restore. A DAMAGED backup was "
               "taken despite errors: run DBCC CHECKDB, then plan a clean full with the backup owner (see below). 'Copy-only fulls only' means "
               "no regular full is on record here: first check the real backup strategy with its owner "
               "(another tool may take the regular fulls). A new regular full resets the differential base "
               "for later differential backups, so do not add one without that check. 'No full since "
               "recreated or restored' means every full on record belongs to an older copy of the "
               "database: check with the backup owner, then plan a new full (see below). 'History unknown' means no full matches the current "
               "copy and some fulls on record have no database_guid, so this server cannot tell which copy "
               "they belong to: confirm a current full exists another way. Before taking ANY new regular full, "
               "check the backup strategy with its owner: it becomes the base for later differential "
               "backups, so it must be kept in the same retained restore chain (or use COPY_ONLY).",
    },
    {
        # The most recent full backup has no native backup encryption recorded in msdb:
        # encryptor_type is NULL and key_algorithm is NULL or NO_Encryption. Only these
        # backup-bound columns are used. The database's CURRENT TDE state (sys.databases.
        # is_encrypted) says nothing about a backup taken earlier, and backupset records no TDE
        # state, so TDE protection of a historical backup cannot be proved here and is not used.
        # Express and Web editions cannot encrypt backups, so they are left out to avoid a
        # finding with no fix. Same current-incarnation match and tie-break as S26.
        # https://learn.microsoft.com/sql/relational-databases/system-tables/backupset-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/backup-restore/backup-encryption
        "id": "S27", "title": "Last full backup: native backup encryption not recorded", "area": "Security",
        "sql": """SELECT d.name, CONVERT(varchar(19), f.backup_finish_date, 120)
FROM sys.databases d
JOIN sys.database_recovery_status rs ON rs.database_id = d.database_id AND rs.database_guid IS NOT NULL
CROSS APPLY (SELECT TOP (1) b.backup_finish_date, b.encryptor_type, b.key_algorithm
 FROM msdb.dbo.backupset b
 WHERE b.database_name = d.name AND b.database_guid = rs.database_guid AND b.type = 'D'
 ORDER BY b.backup_finish_date DESC, b.backup_set_id DESC) f
WHERE d.name <> 'tempdb' AND d.state = 0 AND f.encryptor_type IS NULL
  AND UPPER(ISNULL(f.key_algorithm, N'NO_ENCRYPTION')) = N'NO_ENCRYPTION'
  AND CAST(SERVERPROPERTY('Edition') AS nvarchar(128)) NOT LIKE N'Express%'
  AND CAST(SERVERPROPERTY('Edition') AS nvarchar(128)) NOT LIKE N'Web%'""",
        "cols": ["database", "last_full"], "severity": "low",
        "fix": "msdb records no native backup encryption for this backup. It may still be protected another "
               "way: TDE that was on when it was taken (backup history cannot show this), encrypted storage, "
               "or a backup tool that encrypts. Verify how the backup files are protected before changing "
               "anything. If they are not protected, anyone who gets a copy of a file can restore it and read "
               "the data: encrypt backups (BACKUP ... WITH ENCRYPTION, using a certificate or asymmetric key) "
               "or use TDE, and back up that certificate and its private key to a separate safe place: "
               "without it the backup cannot be restored.",
    },
    {
        # Certificates in master that a restore depends on: the TDE protector of a database
        # (sys.dm_database_encryption_keys.encryptor_thumbprint) or the encryptor of a native
        # encrypted backup still in msdb history (backupset.encryptor_thumbprint). Two issues:
        # 1. pvt_key_last_backup_date is NULL: no private-key export (BACKUP CERTIFICATE ... WITH
        #    PRIVATE KEY) is recorded on this server. It is NOT proof that no copy exists: a
        #    certificate created from backup files, or copied another way, can also read NULL.
        # 2. expiry_date has passed or is within 30 days, ONLY for a certificate that encrypted a
        #    backup in the last 30 days: new encrypted backups fail with an expired certificate
        #    (Msg 3096), restores still work. TDE does not enforce expiry, so a TDE-only
        #    certificate is never listed for its date.
        # expiry_date is in UTC (CREATE CERTIFICATE EXPIRY_DATE), so it is compared with
        # GETUTCDATE(); backup_finish_date is server-local, so it is compared with GETDATE().
        # tempdb (database_id 2) is left out of the TDE count: it is encrypted automatically
        # whenever any user database uses TDE, so it is not a separate dependency.
        # Unused certificates (no TDE database, no encrypted backup on record) are left out,
        # including the built-in ##MS_...## ones. The reader needs VIEW ANY DEFINITION
        # (sys.certificates), VIEW SERVER STATE (the DMV) and SELECT on msdb.dbo.backupset.
        # Never advise dropping or replacing a listed certificate: old backups need it to restore.
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-certificates-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-database-encryption-keys-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/security/encryption/transparent-data-encryption
        # https://learn.microsoft.com/sql/relational-databases/backup-restore/backup-encryption
        # https://learn.microsoft.com/sql/t-sql/statements/backup-certificate-transact-sql
        "id": "S29", "title": "Certificates protecting TDE or backups: key export not recorded, or expiring",
        "area": "Recoverability",
        "sql": """SELECT c.name, CAST(t.n AS varchar(10)), ISNULL(CONVERT(varchar(19), u.last_used, 120), 'NONE'),
 ISNULL(CONVERT(varchar(19), c.pvt_key_last_backup_date, 120), 'NOT RECORDED'),
 CONVERT(varchar(19), c.expiry_date, 120),
 CONCAT(CASE WHEN c.pvt_key_last_backup_date IS NULL THEN 'private key export not recorded; ' ELSE '' END,
        CASE WHEN u.last_used >= DATEADD(day, -30, GETDATE()) AND c.expiry_date < GETUTCDATE()
               THEN 'EXPIRED: new encrypted backups with it fail; '
             WHEN u.last_used >= DATEADD(day, -30, GETDATE()) AND c.expiry_date < DATEADD(day, 30, GETUTCDATE())
               THEN 'expires within 30 days: new encrypted backups with it will fail; '
             ELSE '' END)
FROM master.sys.certificates c
CROSS APPLY (SELECT COUNT(*) AS n FROM sys.dm_database_encryption_keys k
 WHERE k.encryptor_thumbprint = c.thumbprint AND k.database_id <> 2) t
CROSS APPLY (SELECT MAX(b.backup_finish_date) AS last_used FROM msdb.dbo.backupset b
 WHERE b.encryptor_thumbprint = c.thumbprint) u
WHERE (t.n > 0 OR u.last_used IS NOT NULL)
  AND (c.pvt_key_last_backup_date IS NULL
       OR (u.last_used >= DATEADD(day, -30, GETDATE()) AND c.expiry_date < DATEADD(day, 30, GETUTCDATE())))""",
        "cols": ["certificate", "tde_databases", "last_encrypted_backup", "key_exported", "expiry_utc", "issues"],
        "severity": "medium",
        "fix": "Do not drop, replace or renew a listed certificate in place: TDE databases and old encrypted "
               "backups need this exact certificate (matched by thumbprint) to restore. 'Private key export not "
               "recorded' means this server has no record of BACKUP CERTIFICATE ... WITH PRIVATE KEY for it; a copy "
               "may still exist (a certificate created from backup files also shows no export), so first ask the "
               "owner whether the certificate file and private-key file are kept safe. If not, back them up now "
               "(BACKUP CERTIFICATE ... TO FILE ... WITH PRIVATE KEY (FILE ..., ENCRYPTION BY PASSWORD ...)), store "
               "access-controlled copies of both files off this server (another machine or secure storage, not "
               "just another folder here) and away from the database backups, keep the password somewhere else "
               "again, and test a restore "
               "on another server. Without them a TDE database or encrypted backup cannot be restored anywhere else. "
               "'Expires' or 'EXPIRED' applies to backup encryption only (TDE ignores the date): create a new "
               "certificate, back it up the same way, switch the backup jobs to it, and keep the old certificate "
               "for as long as any backup taken with it is kept.",
    },
    {
        "id": "S04", "title": "Risky database options", "area": "Configuration",
        "sql": """SELECT name,
 CONCAT(CASE WHEN is_auto_shrink_on = 1 THEN 'AUTO_SHRINK ON; ' ELSE '' END,
        CASE WHEN is_auto_close_on = 1 THEN 'AUTO_CLOSE ON; ' ELSE '' END,
        CASE WHEN page_verify_option <> 2 THEN CONCAT('PAGE_VERIFY ', page_verify_option_desc, '; ') ELSE '' END,
        CASE WHEN is_trustworthy_on = 1 AND name <> 'msdb' THEN 'TRUSTWORTHY ON; ' ELSE '' END)
FROM sys.databases
WHERE database_id > 4 AND (is_auto_shrink_on = 1 OR is_auto_close_on = 1 OR page_verify_option <> 2
   OR (is_trustworthy_on = 1 AND name <> 'msdb'))""",
        "cols": ["database", "options"], "severity": "high",
        "fix": "Set AUTO_SHRINK OFF, AUTO_CLOSE OFF and PAGE_VERIFY CHECKSUM. Set TRUSTWORTHY OFF unless an application feature needs it (for example cross-database Service Broker). Use a change window.",
    },
    {
        "id": "S05", "title": "Old compatibility level", "area": "Configuration",
        "sql": """SELECT name, compatibility_level,
 CAST(LEFT(CAST(SERVERPROPERTY('ProductMajorVersion') AS varchar(4)), 4) AS int) * 10
FROM sys.databases
WHERE database_id > 4
  AND compatibility_level < CAST(SERVERPROPERTY('ProductMajorVersion') AS int) * 10""",
        "cols": ["database", "compat_level", "server_level"], "severity": "medium",
        "fix": "Plan a tested upgrade of the compatibility level (turn on Query Store first to catch plan regressions).",
    },
    {
        "id": "S06", "title": "Percent-based file growth", "area": "Configuration",
        "sql": """SELECT DB_NAME(database_id), name, type_desc, CONCAT(growth, '%'), size/128
FROM sys.master_files WHERE is_percent_growth = 1 AND database_id <> 2""",
        "cols": ["database", "file", "type", "growth", "size_mb"], "severity": "low",
        "fix": "Use fixed growth (for example 256 MB data, 128 MB log).",
    },
    {
        "id": "S07", "title": "Instance settings left at defaults", "area": "Configuration",
        "sql": """SELECT name, CAST(value_in_use AS varchar(20))
FROM sys.configurations
WHERE (name = 'max server memory (MB)' AND CAST(value_in_use AS bigint) = 2147483647)
   OR (name = 'cost threshold for parallelism' AND CAST(value_in_use AS int) = 5)
   OR (name = 'optimize for ad hoc workloads' AND CAST(value_in_use AS int) = 0)
   OR (name = 'max degree of parallelism' AND CAST(value_in_use AS int) = 0
       AND (SELECT cpu_count FROM sys.dm_os_sys_info) > 8)
   OR (name = 'backup compression default' AND CAST(value_in_use AS int) = 0)""",
        "cols": ["setting", "value"], "severity": "medium",
        "fix": "Cap max server memory (leave OS headroom). Raise cost threshold for parallelism in small steps and watch a full business cycle. Set MAXDOP per the Microsoft NUMA guidance (8 on one NUMA node with more than 8 logical CPUs). Consider optimize for ad hoc workloads, and backup compression if CPU allows.",
    },
    {
        "id": "S08", "title": "Sysadmin members (non-system)", "area": "Security",
        "sql": """SELECT m.name, m.type_desc, CASE m.is_disabled WHEN 1 THEN 'disabled' ELSE 'enabled' END
FROM sys.server_role_members rm
JOIN sys.server_principals r ON r.principal_id = rm.role_principal_id AND r.name = 'sysadmin'
JOIN sys.server_principals m ON m.principal_id = rm.member_principal_id
WHERE m.name COLLATE Latin1_General_CI_AS NOT LIKE 'NT SERVICE\\%' AND m.name NOT LIKE '##%'""",
        "cols": ["login", "type", "state"], "severity": "medium",
        "fix": "Keep sysadmin to named admins only. Application logins get database roles, not sysadmin.",
    },
    {
        "id": "S09", "title": "SQL logins with password policy off", "area": "Security",
        "sql": """SELECT name, CASE is_policy_checked WHEN 1 THEN 'on' ELSE 'off' END,
 CASE is_expiration_checked WHEN 1 THEN 'on' ELSE 'off' END, CASE is_disabled WHEN 1 THEN 'disabled' ELSE 'enabled' END
FROM sys.sql_logins WHERE is_policy_checked = 0 AND name NOT LIKE '##%'""",
        "cols": ["login", "policy", "expiry", "state"], "severity": "medium",
        "fix": "Turn CHECK_POLICY ON and rotate the password. This also turns on expiry and lockout, which can break an application login; set CHECK_EXPIRATION to match your password-rotation process.",
    },
    {
        "id": "S10", "title": "'sa' login enabled", "area": "Security",
        "sql": """SELECT name FROM sys.sql_logins WHERE principal_id = 1 AND is_disabled = 0""",
        "cols": ["login"], "severity": "low",
        "fix": "Disable sa once named admin logins exist. A disabled login can still be impersonated, so also review IMPERSONATE grants.",
    },
    {
        # Database owner (sys.databases.owner_sid) per user database, matched to logins by SID
        # in sys.server_principals; VIEW ANY DEFINITION makes every login visible to the reader.
        # sa is principal_id 1 even if renamed. A disabled owner login is not listed: Microsoft's
        # ALTER AUTHORIZATION page shows a disabled SQL login as a database owner. Snapshots
        # (source_database_id NOT NULL) are skipped. TRUSTWORTHY is S04's job.
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        # https://learn.microsoft.com/sql/t-sql/statements/alter-authorization-transact-sql
        "id": "S33", "title": "Database owner has no login, or is an enabled login other than sa",
        "area": "Security",
        "sql": """SELECT d.name, ISNULL(sp.name, 'NO LOGIN'), ISNULL(sp.type_desc, 'NONE'),
 CASE WHEN sp.sid IS NULL THEN 'owner has no login on this server'
      ELSE 'owned by an enabled login other than sa' END
FROM sys.databases d
LEFT JOIN sys.server_principals sp ON sp.sid = d.owner_sid
WHERE d.database_id > 4 AND d.source_database_id IS NULL
  AND (sp.sid IS NULL OR (sp.principal_id <> 1 AND sp.is_disabled = 0))
ORDER BY d.name""",
        "cols": ["database", "owner", "owner_type", "issue"], "severity": "low",
        "fix": "Change nothing until the database's owner agrees. First record the current owner SID "
               "(sys.databases.owner_sid) and an approved rollback plan: restoring the original owner may "
               "require re-establishing its login. If a listed login owns the database by design (for "
               "example a dedicated owner login), leave it. 'Owner has no login' often follows a restore or "
               "attach from another server, or a removed account; a Windows owner may also authenticate "
               "through a group login with no matching individual login. Code that runs as the owner "
               "(EXECUTE AS OWNER, or as dbo) can fail in either case. Before changing ownership, review "
               "EXECUTE AS OWNER/dbo modules, cross-database ownership chaining and TRUSTWORTHY together: "
               "changing the owner can change impersonated privileges and enable or break cross-database "
               "access, so test these paths with the proposed owner before production. To change the "
               "owner, pick the login your standard names (sa, or a dedicated login that is disabled), "
               "then in a change window run ALTER AUTHORIZATION ON DATABASE::<database> TO <login>. The new "
               "owner becomes dbo with full control of the database, and the old owner loses the dbo "
               "mapping, so first check whether an application or job relied on it and give that login the "
               "role it needs, then test. If the change fails with Msg 15110 (the new owner already has a "
               "user in the database), do not drop that user to make it work: it may own schemas or hold "
               "permissions; pick another owner or treat it as a separate, reviewed change. Do not use the "
               "deprecated sp_changedbowner. A sysadmin owner combined with TRUSTWORTHY ON (S04) is a "
               "separate risk that changing the owner alone does not settle.",
    },
    {
        "id": "S11", "title": "tempdb data files vs CPUs", "area": "Configuration",
        "sql": """SELECT COUNT(*), (SELECT cpu_count FROM sys.dm_os_sys_info)
FROM sys.master_files WHERE database_id = 2 AND type = 0
HAVING COUNT(*) < CASE WHEN (SELECT cpu_count FROM sys.dm_os_sys_info) > 8 THEN 8
                       ELSE (SELECT cpu_count FROM sys.dm_os_sys_info) END""",
        "cols": ["tempdb_data_files", "cpus"], "severity": "low",
        "fix": "Use one tempdb data file per logical CPU up to 8, all the same size. Add files in groups of 4 only if allocation contention remains.",
    },
    {
        "id": "S12", "title": "Top waits since startup", "area": "Performance",
        "sql": """SELECT TOP (8) wait_type, CAST(wait_time_ms/1000.0 AS decimal(12,1)),
 CAST(100.0 * wait_time_ms / NULLIF(SUM(wait_time_ms) OVER (), 0) AS decimal(5,1))
FROM sys.dm_os_wait_stats
WHERE wait_time_ms > 0 AND wait_type NOT IN (
 'SLEEP_TASK','BROKER_TASK_STOP','BROKER_TO_FLUSH','SQLTRACE_BUFFER_FLUSH','CLR_AUTO_EVENT','CLR_MANUAL_EVENT',
 'LAZYWRITER_SLEEP','SOS_WORK_DISPATCHER','XE_TIMER_EVENT','XE_DISPATCHER_WAIT','REQUEST_FOR_DEADLOCK_SEARCH',
 'LOGMGR_QUEUE','CHECKPOINT_QUEUE','FT_IFTS_SCHEDULER_IDLE_WAIT','BROKER_EVENTHANDLER','DIRTY_PAGE_POLL',
 'HADR_FILESTREAM_IOMGR_IOCOMPLETION','SP_SERVER_DIAGNOSTICS_SLEEP','QDS_PERSIST_TASK_MAIN_LOOP_SLEEP',
 'QDS_ASYNC_QUEUE','QDS_CLEANUP_STALE_QUERIES_TASK_MAIN_LOOP_SLEEP','WAITFOR','BROKER_RECEIVE_WAITFOR',
 'ONDEMAND_TASK_QUEUE','SLEEP_SYSTEMTASK','SLEEP_DBSTARTUP','SLEEP_DCOMSTARTUP','SLEEP_MASTERDBREADY',
 'SLEEP_MASTERMDREADY','SLEEP_MASTERUPGRADED','SLEEP_MSDBSTARTUP','SLEEP_TEMPDBSTARTUP','PWAIT_EXTENSIBILITY_CLEANUP_TASK',
 'PREEMPTIVE_OS_FLUSHFILEBUFFERS','PARALLEL_REDO_DRAIN_WORKER','PARALLEL_REDO_LOG_CACHE','PARALLEL_REDO_TRAN_LIST',
 'PARALLEL_REDO_WORKER_SYNC','PARALLEL_REDO_WORKER_WAIT_WORK','PVS_PREALLOCATE','SOS_WORKER_MIGRATION','VDI_CLIENT_OTHER',
 'XE_LIVE_TARGET_TVF','PREEMPTIVE_XE_GETTARGETSTATE','PREEMPTIVE_OS_LIBRARYOPS','STARTUP_DEPENDENCY_MANAGER',
 'DISPATCHER_QUEUE_SEMAPHORE','SQLTRACE_INCREMENTAL_FLUSH_SLEEP','AZURE_IMDS_VERSIONS','PWAIT_ALL_COMPONENTS_INITIALIZED',
 'HADR_WORK_QUEUE','HADR_TIMER_TASK','HADR_CLUSAPI_CALL','FT_IFTSHC_MUTEX','SNI_HTTP_ACCEPT','WAIT_XTP_OFFLINE_CKPT_NEW_LOG')
ORDER BY wait_time_ms DESC""",
        "cols": ["wait_type", "seconds", "pct"], "severity": "info",
    },
    {
        "id": "S13", "title": "Top missing-index requests", "area": "Performance",
        "sql": """SELECT TOP (10) DB_NAME(d.database_id), d.statement,
 ISNULL(d.equality_columns, ''), ISNULL(d.inequality_columns, ''), ISNULL(d.included_columns, ''),
 CAST(s.avg_total_user_cost * s.avg_user_impact * (s.user_seeks + s.user_scans) AS decimal(14,1))
FROM sys.dm_db_missing_index_details d
JOIN sys.dm_db_missing_index_groups g ON g.index_handle = d.index_handle
JOIN sys.dm_db_missing_index_group_stats s ON s.group_handle = g.index_group_handle
WHERE d.database_id > 4
ORDER BY 6 DESC""",
        "cols": ["database", "table", "equality", "inequality", "include", "score"], "severity": "medium",
        "fix": "Review each request against existing indexes; add only the top few after testing. Do not add all of them.",
    },
    {
        "id": "S14", "title": "Top queries by total CPU", "area": "Performance",
        "sql": """SELECT TOP (5) ISNULL(DB_NAME(CAST(pa.value AS int)), '?'), qs.execution_count,
 qs.total_worker_time/1000, qs.total_logical_reads,
 REPLACE(REPLACE(LEFT(SUBSTRING(st.text, qs.statement_start_offset/2 + 1,
   (CASE qs.statement_end_offset WHEN -1 THEN DATALENGTH(st.text) ELSE qs.statement_end_offset END
    - qs.statement_start_offset)/2 + 1), 110), CHAR(13), ' '), CHAR(10), ' ')
FROM sys.dm_exec_query_stats qs
CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
OUTER APPLY sys.dm_exec_plan_attributes(qs.plan_handle) pa
WHERE pa.attribute = 'dbid' AND CAST(pa.value AS int) > 4
ORDER BY qs.total_worker_time DESC""",
        "cols": ["database", "execs", "cpu_ms", "logical_reads", "statement_110ch"], "severity": "info",
        # Query text can hold data in literals. The runner redacts this column unless --full-query-text.
        "redact_col": 4,
    },
    {
        # Averages since each file came online (usually instance start). Microsoft puts the
        # point where users start to feel I/O latency at about 10-15 ms per transfer; 20 ms
        # plus a 1000-I/O floor keeps idle files and short blips out of the findings.
        # Logical file names only: physical paths would leak the drive layout into reports.
        "id": "S21", "title": "Slow file I/O (avg latency >= 20 ms since startup)", "area": "Performance",
        "sql": """SELECT TOP (15) ISNULL(DB_NAME(vfs.database_id), CAST(vfs.database_id AS varchar(10))),
 mf.name, mf.type_desc,
 vfs.num_of_reads, ISNULL(CAST(1.0 * vfs.io_stall_read_ms / NULLIF(vfs.num_of_reads, 0) AS decimal(12,1)), 0),
 vfs.num_of_writes, ISNULL(CAST(1.0 * vfs.io_stall_write_ms / NULLIF(vfs.num_of_writes, 0) AS decimal(12,1)), 0)
FROM sys.dm_io_virtual_file_stats(NULL, NULL) vfs
JOIN sys.master_files mf ON mf.database_id = vfs.database_id AND mf.file_id = vfs.file_id
WHERE (vfs.num_of_reads >= 1000 AND vfs.io_stall_read_ms >= 20 * vfs.num_of_reads)
   OR (vfs.num_of_writes >= 1000 AND vfs.io_stall_write_ms >= 20 * vfs.num_of_writes)
ORDER BY vfs.io_stall_read_ms + vfs.io_stall_write_ms DESC""",
        "cols": ["database", "file", "type", "reads", "avg_read_ms", "writes", "avg_write_ms"],
        "severity": "medium",
        "fix": "These are averages since startup and hide spikes: take two snapshots of "
               "sys.dm_io_virtual_file_stats a few minutes apart under normal load and compare. "
               "If still slow, check the storage path (disk queue, SAN/VM host, antivirus scanning "
               "data files) and the queries driving the I/O (S12 PAGEIOLATCH/WRITELOG waits, S14).",
    },
    {
        # msdb.dbo.suspect_pages: one row per page that failed with a minor 823 or an 824
        # error (max 1,000 rows). event_type 1/2/3 = 823-824 error / bad checksum / torn page;
        # 4/5/7 = restored / repaired / deallocated, so those are left out.
        # https://learn.microsoft.com/sql/relational-databases/system-tables/suspect-pages-transact-sql
        "id": "S22", "title": "Suspect pages (823/824 errors) in msdb.dbo.suspect_pages", "area": "Integrity",
        "sql": """SELECT TOP (20) ISNULL(DB_NAME(sp.database_id), CAST(sp.database_id AS varchar(10))),
 sp.file_id, sp.page_id,
 CASE sp.event_type WHEN 1 THEN '823/824 error' WHEN 2 THEN 'bad checksum' ELSE 'torn page' END,
 sp.error_count, CONVERT(varchar(19), sp.last_update_date, 120)
FROM msdb.dbo.suspect_pages sp
WHERE sp.event_type IN (1, 2, 3)
ORDER BY sp.last_update_date DESC""",
        "cols": ["database", "file_id", "page_id", "error", "count", "last_seen"], "severity": "high",
        "fix": "A recorded suspect_pages entry is not proof of a read-error event or current corruption: "
               "rows can be added or changed manually and can remain after a fix. Treat it as possible "
               "corruption: have a DBA run DBCC CHECKDB WITH NO_INFOMSGS, ALL_ERRORMSGS in a quiet window, "
               "check SQL Server and storage logs, and confirm clean, tested backups. Plan a page or full "
               "restore only if investigation confirms it is needed. A page can be listed and still be fine. "
               "msdb keeps up to 1,000 entries; preserve the evidence before any owner-approved cleanup.",
    },
    {
        # DATABASEPROPERTYEX(name, 'LastGoodCheckDbTime'): last successful DBCC CHECKDB;
        # 1900-01-01 = never; NULL = invalid input (the property needs SQL Server 2016 SP2,
        # 2017 CU9, 2019 or later). On an AG database it reports the primary's CHECKDB.
        # https://learn.microsoft.com/sql/t-sql/functions/databasepropertyex-transact-sql
        "id": "S23", "title": "DBCC CHECKDB overdue or unverifiable (7 days)", "area": "Integrity",
        "sql": """SELECT d.name,
 CASE WHEN x.t IS NULL THEN 'UNKNOWN' WHEN x.t < '19000102' THEN 'NEVER'
      ELSE CONVERT(varchar(19), x.t, 120) END
FROM sys.databases d
CROSS APPLY (SELECT CAST(DATABASEPROPERTYEX(d.name, 'LastGoodCheckDbTime') AS datetime) AS t) x
WHERE d.name <> 'tempdb' AND d.state = 0 AND d.source_database_id IS NULL
  AND (x.t IS NULL OR x.t < DATEADD(day, -7, GETDATE()))""",
        "cols": ["database", "last_good_checkdb"], "severity": "medium",
        "fix": "Schedule DBCC CHECKDB at least weekly for every database, system databases included "
               "(for example Ola Hallengren's DatabaseIntegrityCheck), and alert on failure. Run it "
               "off-peak: it uses tempdb and I/O. UNKNOWN means the date could not be read "
               "(the property returned NULL); a server older than SQL Server 2016 SP2 / 2017 CU9 "
               "is one cause. Check the date there with a DBA login.",
    },
    {
        # SQL Agent job outcome rows (step_id 0) with run_status 0 = Failed, started in the
        # last 7 server-local calendar days at the current time of day, not exactly 168 hours
        # across daylight-saving changes (run_date yyyyMMdd, run_time HHmmss = run start).
        # The run_date-only term is a coarse prefilter; packed date+time preserves seconds. Reads only the
        # columns granted in sql/grant-reader.sql: never sysjobhistory.message (step output
        # can hold paths or data) or sysjobs.owner_sid. COUNT(col), not COUNT(*): the reader
        # holds column-level SELECT only. Agent keeps 1,000 history rows in total and 100 per
        # job by default, so older failures may already be purged.
        "id": "S24", "title": "SQL Agent jobs that failed in the last 7 days", "area": "Recoverability",
        "sql": """;WITH f AS (
 SELECT h.job_id, COUNT(h.instance_id) AS fails,
  MAX(CAST(h.run_date AS bigint) * 1000000 + h.run_time) AS last_run
 FROM msdb.dbo.sysjobhistory h
 WHERE h.step_id = 0 AND h.run_status = 0
   AND h.run_date >= CAST(CONVERT(char(8), DATEADD(day, -7, GETDATE()), 112) AS int)
   AND CAST(h.run_date AS bigint) * 1000000 + h.run_time >=
    CAST(CONVERT(char(8), DATEADD(day, -7, GETDATE()), 112) AS bigint) * 1000000
    + DATEPART(hour, DATEADD(day, -7, GETDATE())) * 10000
    + DATEPART(minute, DATEADD(day, -7, GETDATE())) * 100 + DATEPART(second, DATEADD(day, -7, GETDATE()))
 GROUP BY h.job_id)
SELECT TOP (20) j.name, CASE j.enabled WHEN 1 THEN 'enabled' ELSE 'disabled' END, f.fails,
 CONVERT(varchar(19), DATEADD(second, CAST(f.last_run % 100 + (f.last_run / 100 % 100) * 60
   + (f.last_run / 10000 % 100) * 3600 AS int),
   CONVERT(datetime, CONVERT(char(8), f.last_run / 1000000), 112)), 120)
FROM f JOIN msdb.dbo.sysjobs j ON j.job_id = f.job_id
ORDER BY f.last_run DESC""",
        "cols": ["job", "job_state", "failed_runs_7d", "last_failed_run_start"], "severity": "medium",
        "fix": "Open each job's history (SSMS: SQL Server Agent > Jobs > right-click > View History) and "
               "read the failing step's message; this report leaves messages out on purpose because they "
               "can hold paths or data. Fix the cause, then add a failure notification (operator plus "
               "Database Mail) so the next failure is not silent. Agent keeps 1,000 history rows (100 per "
               "job) by default, so an empty result can also mean the history was already purged.",
    },
    {
        # Enabled jobs with no enabled schedule never run on their own. Some are on purpose
        # (started by an alert, another job or an application), so this is low severity.
        "id": "S25", "title": "Enabled SQL Agent jobs with no enabled schedule", "area": "Configuration",
        "sql": """SELECT TOP (50) j.name
FROM msdb.dbo.sysjobs j
WHERE j.enabled = 1 AND NOT EXISTS (
 SELECT js.schedule_id FROM msdb.dbo.sysjobschedules js
 JOIN msdb.dbo.sysschedules s ON s.schedule_id = js.schedule_id
 WHERE js.job_id = j.job_id AND s.enabled = 1)
ORDER BY j.name""",
        "cols": ["job"], "severity": "low",
        "fix": "Check that each job is meant to start only on demand (from an alert, another job or an "
               "application). If it should run on a timetable, attach or enable a schedule; if it is no "
               "longer used, disable it. A schedule that is enabled but already ended (one-time or past "
               "its end date) is not detected here.",
    },
    {
        # Free space on each volume that holds a data (ROWS) or log file, from
        # sys.dm_os_volume_stats per file in sys.master_files. One row per volume: files
        # on one volume repeat the same totals, so the key is mount point + volume id +
        # size. Mount point and volume id are NULL on Linux, which leaves size as the only
        # key: same-size Linux volumes then share one row, with the LOWEST free space and
        # the combined file counts (never hides a low reading; README says so). The volume
        # label carries the size when the mount point is missing, rounded GB for reading
        # plus the exact total_bytes the query groups by, so compare.py can key on the
        # label alone and two sizes that round alike stay apart (bigint fits nvarchar(20)).
        # Threshold math is in decimal(38,0): bigint * 100 can overflow.
        # MIN(available_bytes) is the most cautious reading if space moved between calls.
        # Mount point only, never physical_name: full paths would leak the folder layout.
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-volume-stats-transact-sql
        "id": "S31", "title": "Volumes holding data or log files with under 15% free space",
        "area": "Configuration",
        "sql": """SELECT TOP (20) ISNULL(NULLIF(vs.volume_mount_point, N''),
  N'(not reported, ' + CAST(CAST(vs.total_bytes / 1073741824.0 AS decimal(12,1)) AS nvarchar(20)) + N' GB, '
  + CAST(vs.total_bytes AS nvarchar(20)) + N' bytes)'),
 CAST(MAX(vs.total_bytes) / 1073741824.0 AS decimal(12,1)),
 CAST(MIN(vs.available_bytes) / 1073741824.0 AS decimal(12,1)),
 CAST(100.0 * MIN(vs.available_bytes) / MAX(vs.total_bytes) AS decimal(5,1)),
 SUM(CASE WHEN mf.type = 0 THEN 1 ELSE 0 END), SUM(CASE WHEN mf.type = 1 THEN 1 ELSE 0 END),
 COUNT(DISTINCT mf.database_id)
FROM sys.master_files mf
CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) vs
WHERE mf.type IN (0, 1) AND vs.total_bytes > 0
GROUP BY vs.volume_mount_point, vs.volume_id, vs.total_bytes
HAVING CAST(MIN(vs.available_bytes) AS decimal(38,0)) * 100 < CAST(MAX(vs.total_bytes) AS decimal(38,0)) * 15
ORDER BY 100.0 * MIN(vs.available_bytes) / MAX(vs.total_bytes)""",
        "cols": ["volume", "total_gb", "free_gb", "free_pct", "data_files", "log_files", "databases"],
        "severity": "medium",
        "fix": "Do not free space by deleting files, shrinking data files or switching databases to "
               "SIMPLE recovery: deleted backups or log files can make a restore impossible, and "
               "shrinking fragments indexes and usually regrows. This is one reading at one moment; "
               "first ask the volume's owner what is using the space (database growth in D06, "
               "a log held by D10, backup or other non-SQL files on the same volume), then add "
               "capacity, or move files to another volume in an owner-approved, tested maintenance "
               "window. Add a free-space alert so the next drop is not a surprise. On Linux the mount "
               "point is not reported and volumes of the same size share one row (lowest free space "
               "shown), so check each volume's free space on the host itself.",
    },
    {
        # Surface-area settings in sys.configurations (public role; VIEW SERVER PERFORMANCE
        # STATE on SQL Server 2022+, which the kit's reader holds via VIEW SERVER STATE). Each listed
        # feature widens what SQL code can reach: the OS (xp_cmdshell), OLE/COM objects in
        # the engine process (Ole Automation Procedures), any OLE DB provider for every login
        # (Ad Hoc Distributed Queries), or .NET code without the SQL Server 2017+ guard
        # (clr enabled with clr strict security off or not present). remote admin
        # connections is often set on purpose (DAC from another machine), so it is listed
        # with that note. A row shows when the risk holds for the values in use or for the
        # configured values (pending RECONFIGURE); for CLR both clr enabled and clr strict
        # security are judged on the same side (in use with in use, configured with
        # configured), so a pending change to either one is seen. Names are matched in their documented exact case, so a
        # case-sensitive master collation still matches. S07 covers memory/MAXDOP defaults.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/xp-cmdshell-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/ole-automation-procedures-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/ad-hoc-distributed-queries-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/clr-enabled-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/clr-strict-security
        # https://learn.microsoft.com/sql/database-engine/configure-windows/remote-admin-connections-server-configuration-option
        "id": "S34", "title": "Surface-area features on or configured on (xp_cmdshell, OLE Automation, CLR, ad hoc queries, remote DAC)",
        "area": "Security",
        "sql": """SELECT x.name, x.in_use, x.configured,
 CASE WHEN x.risk_now = 1 AND x.risk_cfg = 1 THEN 'on'
      WHEN x.risk_now = 1 THEN 'on until RECONFIGURE (configured off)'
      ELSE 'off until RECONFIGURE (configured on)' END,
 CASE x.name
  WHEN 'xp_cmdshell' THEN 'setting allows xp_cmdshell operating-system commands for callers with permission (sysadmin as the service account, others only through the xp_cmdshell proxy credential)'
  WHEN 'Ole Automation Procedures' THEN 'setting allows callers with permission to create OLE/COM objects (sp_OACreate) inside the SQL Server process'
  WHEN 'Ad Hoc Distributed Queries' THEN 'setting allows ad hoc OPENROWSET/OPENDATASOURCE names, so any authenticated login can use providers that permit ad hoc access'
  WHEN 'clr enabled' THEN CASE WHEN x.strict_in_use IS NULL
   THEN 'setting allows user CLR assemblies; clr strict security does not exist on this version (before SQL Server 2017)'
   ELSE CONCAT('setting allows user CLR assemblies when clr strict security is off; state covers both settings; ',
    'clr strict security value_in_use ', x.strict_in_use, ', configured ', x.strict_cfg,
    CASE WHEN x.strict_in_use <> x.strict_cfg THEN ' (differs: clr strict security waits for RECONFIGURE)' ELSE '' END) END
  WHEN 'remote admin connections' THEN 'setting allows the dedicated admin connection (DAC, sysadmin only) from other machines; often set on purpose; Express also needs trace flag 7806 for the DAC'
 END
FROM (
 SELECT c.name, CAST(c.value_in_use AS varchar(20)) AS in_use, CAST(c.value AS varchar(20)) AS configured,
  CAST(s.value_in_use AS varchar(20)) AS strict_in_use, CAST(s.value AS varchar(20)) AS strict_cfg,
  CASE WHEN CAST(c.value_in_use AS int) = 1 AND (c.name <> 'clr enabled' OR s.name IS NULL
       OR CAST(s.value_in_use AS int) = 0) THEN 1 ELSE 0 END AS risk_now,
  CASE WHEN CAST(c.value AS int) = 1 AND (c.name <> 'clr enabled' OR s.name IS NULL
       OR CAST(s.value AS int) = 0) THEN 1 ELSE 0 END AS risk_cfg
 FROM sys.configurations c
 LEFT JOIN sys.configurations s ON s.name = 'clr strict security'
 WHERE c.name IN ('xp_cmdshell', 'Ole Automation Procedures', 'Ad Hoc Distributed Queries',
                  'remote admin connections', 'clr enabled')
) x
WHERE x.risk_now = 1 OR x.risk_cfg = 1
ORDER BY x.name""",
        "cols": ["setting", "value_in_use", "configured", "state", "note"], "severity": "medium",
        "fix": "Do not turn a feature off before you know who uses it: Agent jobs, procedures and "
               "applications may call xp_cmdshell, sp_OA procedures or OPENROWSET and will fail once it "
               "is off. Search for those calls and ask the owners, then change the setting with "
               "sp_configure and RECONFIGURE in an approved, tested change. Microsoft advises leaving "
               "xp_cmdshell off and, if a legacy task needs it, turning it on only for that task. For "
               "CLR, list the user assemblies in each database (sys.assemblies) first: turning clr "
               "enabled off unloads every user assembly at once, and turning clr strict security on "
               "stops assemblies that are not signed or trusted from loading. Before that change, sign "
               "each one with a certificate or asymmetric key that has a matching login granted UNSAFE "
               "ASSEMBLY in master, or (SQL Server 2017 and later) add the approved assembly's SHA2-512 "
               "hash with sys.sp_add_trusted_assembly, then test the workload. remote admin connections is often on "
               "by design so a DBA can reach a hung server; if so, keep it and limit who can reach "
               "the DAC port with a firewall. A configured value that differs from the value in use "
               "is waiting for RECONFIGURE. This check reads settings only; it does not show whether "
               "a feature is in use.",
    },
    {
        # SQL Agent alerts for the errors a DBA must hear about at once: severity 19-25
        # (written to the error log; 20+ are fatal) and errors 823/824 (I/O and logical
        # consistency) and 825 (read retry, disk trouble). A condition is covered only by an
        # ENABLED alert with no database or keyword filter that notifies at least one ENABLED
        # operator (msdb.dbo.sysnotifications joined to sysoperators) by at least one method:
        # a notification row with notification_method 0 (every method turned off) does not
        # count (documented values 1 e-mail, 2 pager, 4 net send, 7 all). Column-level SELECT
        # only (sql/grant-reader.sql): no alert names, operator names or e-mail addresses.
        # If the reader cannot read these tables the check errors (Msg 229/230) and the
        # report lists it as not run: unknown, never clean. Express (EngineEdition 4) has
        # no Agent and returns nothing. Agent on Linux does not support alerts at all, so
        # there every condition is listed with that reason, whatever msdb holds. Linux is read
        # from the @@VERSION banner ('... on Linux (...)'), not sys.dm_os_host_info: that DMV
        # exists only from SQL Server 2017, and the kit still runs on 2016, where it would
        # make the whole check error. A severity alert has message_id 0; sp_add_alert sets
        # severity 0 for an error-number alert, so each alert matches one kind only.
        # https://learn.microsoft.com/sql/linux/sql-server-linux-editions-and-components-2022
        # https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysalerts-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysnotifications-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/errors-events/database-engine-error-severities
        "id": "S32", "title": "No SQL Agent alert with an operator for severity 19-25 or errors 823/824/825",
        "area": "Configuration",
        "sql": """;WITH c AS (
 SELECT v.kind, v.num FROM (VALUES ('severity', 19), ('severity', 20), ('severity', 21), ('severity', 22),
  ('severity', 23), ('severity', 24), ('severity', 25), ('error', 823), ('error', 824), ('error', 825)) v (kind, num)),
m AS (
 SELECT c.kind, c.num, a.id, a.enabled,
  CASE WHEN ISNULL(a.database_name, N'') = N'' AND ISNULL(a.event_description_keyword, N'') = N''
       THEN 1 ELSE 0 END AS unfiltered,
  CASE WHEN EXISTS (SELECT n.alert_id FROM msdb.dbo.sysnotifications n
                    JOIN msdb.dbo.sysoperators o ON o.id = n.operator_id
                    WHERE n.alert_id = a.id AND n.notification_method <> 0
                     AND o.enabled = 1) THEN 1 ELSE 0 END AS notifies
 FROM c JOIN msdb.dbo.sysalerts a
  ON (c.kind = 'severity' AND a.message_id = 0 AND a.severity = c.num)
  OR (c.kind = 'error' AND a.message_id = c.num))
SELECT c.kind + ' ' + CAST(c.num AS varchar(3)),
 CASE WHEN @@VERSION LIKE N'%on Linux%' THEN 'Linux: Agent alerts are not supported'
      WHEN NOT EXISTS (SELECT m.id FROM m WHERE m.kind = c.kind AND m.num = c.num AND m.enabled = 1)
      THEN 'no enabled alert'
      WHEN NOT EXISTS (SELECT m.id FROM m WHERE m.kind = c.kind AND m.num = c.num AND m.enabled = 1
                       AND m.unfiltered = 1)
      THEN 'only database- or keyword-filtered alerts'
      ELSE 'enabled alert notifies no enabled operator' END,
 (SELECT COUNT(m.id) FROM m WHERE m.kind = c.kind AND m.num = c.num AND m.enabled = 1)
FROM c
WHERE CAST(SERVERPROPERTY('EngineEdition') AS int) <> 4
  AND (@@VERSION LIKE N'%on Linux%' OR NOT EXISTS (SELECT m.id FROM m WHERE m.kind = c.kind
       AND m.num = c.num AND m.enabled = 1 AND m.unfiltered = 1 AND m.notifies = 1))
ORDER BY c.kind DESC, c.num""",
        "cols": ["condition", "issue", "enabled_alerts"], "severity": "medium",
        "fix": "Agree with the server's owner who must hear about these errors, then add one alert per "
               "listed condition (SSMS: SQL Server Agent > Alerts > New Alert, or msdb.dbo.sp_add_alert) "
               "with no database or keyword filter, and attach an operator with sp_add_notification. "
               "E-mail also needs Database Mail and an Agent mail profile; send a test message. Set a delay "
               "between responses so one fault does not flood the inbox. Each condition is listed on its "
               "own: a severity 24 alert also fires for error 824, but a dedicated alert keeps the "
               "message clear, and the owner may decide the overlap is enough. Filtered alerts, alerts "
               "that only run a job, and outside monitoring tools may still reach a person: confirm "
               "that with the owner before adding anything. On Windows, Agent fires an event alert only "
               "for messages written to the Windows application log (severity 19-25 are by default); "
               "this check does not verify that logging, Database Mail or the operator's address, and "
               "does not prove that any alert fires, so test the whole path in an approved window. On "
               "Linux every condition is listed: Agent alerts are not supported there and never fire, "
               "even if defined. Watch the error log with another monitoring tool there instead.",
    },
    {
        # Out-of-support SQL Server version. The major version comes from
        # SERVERPROPERTY('ProductVersion') (PARSENAME part 4), the dates from a fixed table of
        # Microsoft Lifecycle "Support Dates" (Fixed Lifecycle Policy, Pacific Time), so the
        # check needs no network. Only boxed SQL Server is judged (EngineEdition 2, 3, 4);
        # Azure SQL Database / Managed Instance follow other policies and return no row.
        # SQL Server 2008 and 2008 R2 are both major 10 and share the same dates. A Lifecycle end
        # date is the last supported day, so a row appears from the day after (today > end).
        # "Today" is the server's GETDATE() (server-local, not Pacific Time), so a row can
        # appear up to a day early or late. Extended Security Updates (ESU, bought or included
        # on some Azure deployments) are not visible to any query, so the note says so.
        # Written without CONCAT/IIF/TRY_CAST so it runs on SQL Server 2005-2008 R2 too; the
        # major is cast only after a digits-only test, so an odd version string cannot error.
        # A major version not in the table (newer than 2025, older than 2005, or unreadable)
        # returns one 'not judged' row, never silence; the collector stores that as a check
        # error ("unjudged" below), so the report is not clean and a re-check after an upgrade
        # to an unknown release is unknown, never fixed. Tests pin the table.
        # Each end date is the published last supported day (Pacific Time, as Microsoft's
        # "Ending Support in <year>" lists give it); a row appears from the day after
        # (today > end). The rendered product table may read a day later: it shows the end
        # instant, 06:59:59 UTC of the next day. Dates (checked 2026-12-04):
        # https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2005
        # https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2008
        # https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2008-r2
        # https://learn.microsoft.com/lifecycle/products/microsoft-sql-server-2012
        # https://learn.microsoft.com/lifecycle/products/sql-server-2014
        # https://learn.microsoft.com/lifecycle/products/sql-server-2016
        # https://learn.microsoft.com/lifecycle/products/sql-server-2017
        # https://learn.microsoft.com/lifecycle/products/sql-server-2019
        # https://learn.microsoft.com/lifecycle/products/sql-server-2022
        # https://learn.microsoft.com/lifecycle/products/sql-server-2025
        "id": "S35", "title": "SQL Server version past Microsoft mainstream or extended support",
        "area": "Security",
        "sql": """SELECT ISNULL(v.product_version, 'unknown'), ISNULL(l.release_name, 'not in date table'),
 CASE WHEN l.major IS NULL THEN 'not judged'
      WHEN v.today > l.ext_end THEN 'past extended support' ELSE 'past mainstream support' END,
 ISNULL(l.mainstream_end, ''), ISNULL(l.extended_end, ''),
 CASE WHEN l.major IS NULL
  THEN 'this major version is not in the date table of this kit version (newer release, very old release or unreadable version), so its support dates were not checked; look it up on the Microsoft Lifecycle site'
  WHEN v.today > l.ext_end
  THEN 'the published extended support period has ended; Microsoft ships security updates for this version only to instances covered by Extended Security Updates (ESU), which this check cannot see'
  ELSE 'Microsoft still ships security updates until the extended end date, but no new non-security fixes or features' END
FROM (
 SELECT p.product_version,
  CASE WHEN LEN(p.major_text) BETWEEN 1 AND 3 AND p.major_text NOT LIKE '%[^0-9]%'
   THEN CAST(p.major_text AS int) END AS major,
  YEAR(GETDATE()) * 10000 + MONTH(GETDATE()) * 100 + DAY(GETDATE()) AS today
 FROM (
  SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)) AS product_version,
   PARSENAME(CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)), 4) AS major_text
 ) p
 WHERE CAST(SERVERPROPERTY('EngineEdition') AS int) IN (2, 3, 4)
) v
LEFT JOIN (
 SELECT 9 AS major, 'SQL Server 2005' AS release_name, 20110412 AS ms_end, 20160412 AS ext_end,
  '2011-04-12' AS mainstream_end, '2016-04-12' AS extended_end
 UNION ALL SELECT 10, 'SQL Server 2008 or 2008 R2', 20140708, 20190709, '2014-07-08', '2019-07-09'
 UNION ALL SELECT 11, 'SQL Server 2012', 20170711, 20220712, '2017-07-11', '2022-07-12'
 UNION ALL SELECT 12, 'SQL Server 2014', 20190709, 20240709, '2019-07-09', '2024-07-09'
 UNION ALL SELECT 13, 'SQL Server 2016', 20210713, 20260714, '2021-07-13', '2026-07-14'
 UNION ALL SELECT 14, 'SQL Server 2017', 20221011, 20271012, '2022-10-11', '2027-10-12'
 UNION ALL SELECT 15, 'SQL Server 2019', 20250228, 20300108, '2025-02-28', '2030-01-08'
 UNION ALL SELECT 16, 'SQL Server 2022', 20280111, 20330111, '2028-01-11', '2033-01-11'
 UNION ALL SELECT 17, 'SQL Server 2025', 20310106, 20360106, '2031-01-06', '2036-01-06'
) l ON l.major = v.major
WHERE l.major IS NULL OR v.today > l.ms_end""",
        "cols": ["version", "release", "support_state", "mainstream_end", "extended_end", "note"],
        # runner.run_check turns a 'not judged' row into this check error (a coverage gap).
        "unjudged": {"col": "support_state", "value": "not judged",
                     "error": "not judged: this server's SQL Server major version is not in this kit "
                              "version's support date table (older than 2005, newer release, or "
                              "unreadable version); look it up on the Microsoft Lifecycle site"},
        "severity": "medium",
        "fix": "Plan an upgrade to a supported SQL Server version with the application owner and "
               "vendor: check that the application supports the target version, test it on a copy "
               "first, and keep a tested full backup and a way back before the change. Restoring a "
               "database on a newer version upgrades it, and it cannot be restored or attached on the "
               "older version afterwards. Do not change the database compatibility level as part of "
               "the move without testing (S05 lists it). Until the upgrade, keep the latest "
               "cumulative update or service pack for this version installed, and if the version is "
               "past extended support, ask whether it is covered by Extended Security Updates (bought, "
               "or included on some Azure deployments); this check cannot see that. Dates are from "
               "the Microsoft Lifecycle pages as of this kit "
               "version and use the server's own clock.",
    },
    {
        # Instant file initialization (IFI) for the Database Engine service, read from
        # sys.dm_server_services.instant_file_initialization_enabled (Y/N, nullable; SQL Server
        # 2012 SP4, 2014 SP3, 2016 SP1 and later; VIEW SERVER STATE, or VIEW SERVER SECURITY
        # STATE on 2022+, which VIEW SERVER STATE covers). The engine row is matched by
        # process_id = SERVERPROPERTY('ProcessID'), not by the (localizable) service name, so the
        # Agent and Full-text rows are never judged. A one-row anchor with a LEFT JOIN makes a
        # missing engine row or a NULL value show as 'unknown' instead of a clean result. On an
        # older build the column does not exist: the query fails, the run lists S36 under Check
        # errors and the report is never clean (not judged, never a pass).
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-server-services-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/databases/database-instant-file-initialization
        "id": "S36", "title": "Instant file initialization off or unconfirmed (Database Engine service)",
        "area": "Performance",
        "sql": """SELECT COALESCE(s.servicename, '(engine service row not found)'),
 COALESCE(s.instant_file_initialization_enabled, 'unknown'),
 CASE WHEN s.servicename IS NULL
  THEN 'sys.dm_server_services has no row for this engine process; check the error log startup line Database Instant File Initialization'
  WHEN s.instant_file_initialization_enabled IS NULL
  THEN 'the service does not report a value; check the error log startup line Database Instant File Initialization'
  ELSE 'off: creating, growing or restoring data files writes zeros first' END
FROM (SELECT CAST(SERVERPROPERTY('ProcessID') AS int) AS pid) o
LEFT JOIN sys.dm_server_services s ON s.process_id = o.pid
WHERE s.instant_file_initialization_enabled IS NULL OR s.instant_file_initialization_enabled <> 'Y'""",
        "cols": ["service", "ifi_enabled", "note"], "severity": "low",
        "fix": "Decide with the server owner first: with instant file initialization, deleted disk "
               "content is overwritten only as new data is written, so old data on the volume may stay "
               "readable inside a data file until then; Microsoft recommends it because the benefit "
               "usually outweighs that risk, and also advises restrictive permissions on detached "
               "data and backup files. If approved, in a planned change grant the Perform volume "
               "maintenance tasks right (SE_MANAGE_VOLUME_NAME) to the Database Engine service SID "
               "(Microsoft's advice, so the grant survives a service account change) or its service "
               "account in Local Security Policy (secpol.msc), then restart the Database Engine "
               "service in an agreed window and confirm the error log startup line Database Instant "
               "File Initialization: enabled, or run this check again. Limits: data files of "
               "databases with transparent data encryption (TDE) cannot use it; log files are always "
               "zeroed, except that from SQL Server 2022 log growths up to 64 MB use it without the "
               "right. These steps are for Windows; on Linux there is no Local Security Policy, so "
               "follow Microsoft's SQL Server on Linux documentation. This check reads the service "
               "setting only; it does not measure growth or restore times.",
    },
    {
        # MAXDOP vs CPU and NUMA layout. Microsoft's table ("Configure the max degree of
        # parallelism", Recommendations): SQL Server 2016 and later, single NUMA node: at or
        # under the logical processors, 8 when there are more than 8; several NUMA nodes: at
        # or under the logical processors per node up to 16, else half of them with a max of
        # 16. SQL Server 2008-2014: same, but 8 per node is the limit. NUMA node = soft-NUMA
        # node (2016+, automatic) or hardware node, which is what sys.dm_os_nodes lists.
        # Processors per node = online_scheduler_count (respects the affinity mask); the DAC
        # node and OFFLINE nodes are left out. The table is applied to EACH node and the
        # smallest result is used, so a parallel query fits inside every node (uneven nodes
        # cannot hide behind the largest one; MIN of the counts would be wrong at the 16/17
        # step). Effective value: 0 = all schedulers up to 64; a value above the scheduler
        # count acts as the scheduler count. A missing setting, no usable node rows or a NULL
        # value is one 'unknown' row, never clean. Unknown major version (0) uses the stricter
        # 2014-and-earlier table. S07 lists MAXDOP 0 on more than 8 CPUs as a default; S37 is
        # the layout-aware check.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-max-degree-of-parallelism-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-nodes-transact-sql
        "id": "S37", "title": "Max degree of parallelism (MAXDOP) above Microsoft's guidance for this CPU and NUMA layout",
        "area": "Configuration",
        "sql": """SELECT COALESCE(CAST(x.in_use AS varchar(11)), 'unknown'),
 COALESCE(CAST(x.cfg AS varchar(11)), 'unknown'),
 x.nodes, x.lp_min, x.lp_max, x.schedulers, x.recommended_max,
 CASE WHEN x.in_use IS NULL THEN 'unknown: no max degree of parallelism value in sys.configurations'
  WHEN x.recommended_max IS NULL THEN 'unknown: sys.dm_os_nodes has no online node with schedulers'
  WHEN x.in_use = 0 THEN '0: one parallel query may use every scheduler up to 64, across NUMA nodes'
  ELSE 'above the recommended value for this layout' END
FROM (
 SELECT c.in_use, c.cfg, n.nodes, n.lp_min, n.lp_max, n.schedulers, n.rec AS recommended_max
 FROM (SELECT 1 AS k) a
 LEFT JOIN (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
  FROM sys.configurations WHERE name = 'max degree of parallelism') c ON 1 = 1
 CROSS JOIN (SELECT COUNT(*) AS nodes, MIN(r.lp) AS lp_min, MAX(r.lp) AS lp_max,
  SUM(r.lp) AS schedulers,
  MIN(CASE WHEN r.cnt = 1 THEN CASE WHEN r.lp > 8 THEN 8 ELSE r.lp END
   WHEN r.major >= 13 AND r.lp <= 16 THEN r.lp
   WHEN r.major >= 13 THEN CASE WHEN r.lp / 2 > 16 THEN 16 ELSE r.lp / 2 END
   WHEN r.lp <= 8 THEN r.lp
   ELSE 8 END) AS rec
  FROM (SELECT d.online_scheduler_count AS lp, COUNT(*) OVER () AS cnt, v.major
   FROM sys.dm_os_nodes d
   CROSS JOIN (SELECT COALESCE(CAST(SERVERPROPERTY('ProductMajorVersion') AS int), 0) AS major) v
   WHERE d.node_state_desc NOT LIKE '%DAC%' AND d.node_state_desc NOT LIKE 'OFFLINE%'
    AND d.online_scheduler_count > 0) r) n
) x
WHERE x.in_use IS NULL OR x.recommended_max IS NULL
 OR (CASE WHEN x.in_use = 0 THEN CASE WHEN x.schedulers > 64 THEN 64 ELSE x.schedulers END
     WHEN x.in_use > x.schedulers THEN x.schedulers ELSE x.in_use END) > x.recommended_max""",
        "cols": ["maxdop_in_use", "maxdop_configured", "numa_nodes", "smallest_node_schedulers",
                 "largest_node_schedulers", "schedulers", "recommended_max", "note"],
        "severity": "low",
        "fix": "Treat Microsoft's value as a starting point to test, not a rule: agree any change "
               "with the workload owner first and measure before and after, because a lower MAXDOP can "
               "slow some large queries while it frees schedulers for other work. Check what already "
               "overrides the server value: the MAXDOP database scoped configuration, Resource "
               "Governor workload groups, MAXDOP query hints and Query Store hints, and cost threshold "
               "for parallelism (S07). If approved, record the current value so it can be set back, "
               "then set it with sp_configure 'max degree of parallelism' and RECONFIGURE in an agreed "
               "window: no restart is needed, but it clears the plan cache, so expect extra compiles "
               "for a while. It also limits parallelism for index rebuilds and DBCC CHECKDB. A "
               "configured value that differs from the value in use is waiting for RECONFIGURE. The "
               "recommended value uses online schedulers per NUMA node (soft-NUMA nodes on SQL Server "
               "2016 and later), leaves out the DAC node and, when nodes differ, applies the guidance to "
               "each node and uses the smallest result. "
               "This check reads settings only; it does not measure parallelism waits.",
    },
    {
        # tempdb data files with unequal size or growth settings. Microsoft: all tempdb data
        # files should have the same initial size and growth parameters, because proportional
        # fill favours files with more free space; set a fixed growth increment, the same for
        # all data files; tempdb files should be set to autogrow. S06 skips tempdb, so percent
        # growth on tempdb is reported here. Reads tempdb.sys.database_files, which Microsoft
        # names for the CURRENT size and growth of tempdb files (public role; every login can
        # use tempdb as guest). Data files only (type 0); the log is not judged. Every data file
        # is listed when any issue is found, so the DBA sees the spread. Sizes are compared
        # exactly in 8-KB pages and shown in KB, so a one-page difference stays visible. max_size
        # is part of the growth key: a file capped earlier stops growing first. growth = 0 or
        # max_size = 0 both mean no growth is allowed (sys.database_files docs). Bit columns are CAST before MAX (T-SQL has no MAX on bit).
        # https://learn.microsoft.com/sql/relational-databases/databases/tempdb-database
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-database-files-transact-sql
        "id": "S38", "title": "tempdb data files differ in size or growth (or use percent growth / no autogrow)",
        "area": "Configuration",
        "sql": """SELECT f.name, CAST(f.size AS bigint) * 8,
 CASE WHEN f.growth = 0 OR f.max_size = 0 THEN 'none'
  WHEN f.is_percent_growth = 1 THEN CONCAT(f.growth, '%')
  WHEN f.growth % 128 = 0 THEN CONCAT(f.growth / 128, ' MB')
  ELSE CONCAT(f.growth * 8, ' KB') END,
 CASE WHEN f.max_size = -1 THEN 'unlimited' ELSE CONCAT(CAST(f.max_size AS bigint) * 8, ' KB') END,
 CONCAT(CASE WHEN a.min_size <> a.max_size THEN 'sizes differ; ' ELSE '' END,
  CASE WHEN a.growth_kinds > 1 THEN 'growth settings differ (increment or max size); ' ELSE '' END,
  CASE WHEN a.any_pct = 1 THEN 'percent growth; ' ELSE '' END,
  CASE WHEN a.any_off = 1 THEN 'autogrow off on some file; ' ELSE '' END)
FROM tempdb.sys.database_files f
CROSS JOIN (SELECT MIN(size) AS min_size, MAX(size) AS max_size,
  COUNT(DISTINCT CONCAT(CAST(is_percent_growth AS int), ':', growth, ':', max_size)) AS growth_kinds,
  MAX(CAST(is_percent_growth AS int)) AS any_pct,
  MAX(CASE WHEN growth = 0 OR max_size = 0 THEN 1 ELSE 0 END) AS any_off
 FROM tempdb.sys.database_files WHERE type = 0) a
WHERE f.type = 0
  AND (a.min_size <> a.max_size OR a.growth_kinds > 1 OR a.any_pct = 1 OR a.any_off = 1)
ORDER BY f.file_id""",
        "cols": ["file", "size_kb", "growth", "max_size", "issues"], "severity": "low",
        "fix": "Plan this with the server owner as a normal change. Microsoft advises that all tempdb "
               "data files have the same initial size and the same fixed growth increment (for example "
               "64 MB) and are set to autogrow, because SQL Server fills files in proportion to their "
               "free space, so uneven files get uneven use. Sizes shown are current sizes and can include "
               "autogrowth since the last start; the size tempdb gets at startup is in "
               "sys.master_files (database_id 2), so compare both before you change anything. The safe "
               "direction is to grow the smaller files to match the largest with ALTER DATABASE tempdb "
               "MODIFY FILE (SIZE, FILEGROWTH, MAXSIZE) after checking free disk space on each volume. "
               "Do not shrink tempdb files as routine cleanup: if a file is too large, agree a tested "
               "plan and window with the owner first. This check reads file settings only; it does not "
               "measure tempdb contention or use.",
    },
    {
        # Lock pages in memory (LPIM): sys.dm_os_sys_info.sql_memory_model_desc (SQL Server 2012
        # SP4, 2016 SP1 and later; CONVENTIONAL = the service account had no Lock pages in memory
        # right at startup, LOCK_PAGES = it had, LARGE_PAGES = it had plus Enterprise and trace
        # flag 834). VIEW SERVER STATE (2019 and earlier) or VIEW SERVER PERFORMANCE STATE (2022+),
        # which VIEW SERVER STATE covers. One row at most, only on boxed SQL Server (EngineEdition
        # 2, 3, 4; Azure SQL Database and Managed Instance are provider-managed, not judged):
        # LOCK_PAGES/LARGE_PAGES with max server memory at the default 2147483647 MB or not
        # readable, because Microsoft strongly recommends a specific max server memory with LPIM.
        # CONVENTIONAL is never listed: Microsoft says LPIM should be used when there are signs the
        # process is paged out (error 17890 in the error log), which this check cannot read, so a
        # server without it is not a finding. A NULL or unexpected model is one 'unknown' row,
        # never clean. On an older build the column does not exist: the query fails and S39 is
        # listed under Check errors (never clean).
        # https://learn.microsoft.com/sql/database-engine/configure-windows/enable-the-lock-pages-in-memory-option-windows
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-memory-server-configuration-options
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-sys-info-transact-sql
        "id": "S39", "title": "Lock pages in memory in use with max server memory at the default (or memory model unknown)",
        "area": "Configuration",
        "sql": """SELECT COALESCE(i.sql_memory_model_desc, 'unknown'),
 COALESCE(CAST(c.mx AS varchar(20)), 'unknown'),
 CAST(i.physical_memory_kb / 1024 AS varchar(20)),
 CASE WHEN i.sql_memory_model_desc IN ('LOCK_PAGES', 'LARGE_PAGES') AND c.mx IS NULL
  THEN 'locked pages in use; max server memory could not be read'
  WHEN i.sql_memory_model_desc IN ('LOCK_PAGES', 'LARGE_PAGES')
  THEN 'locked pages in use with max server memory at the default'
  ELSE 'unknown memory model' END
FROM sys.dm_os_sys_info i
LEFT JOIN (SELECT CAST(value_in_use AS bigint) AS mx
 FROM sys.configurations WHERE name = 'max server memory (MB)') c ON 1 = 1
WHERE CAST(SERVERPROPERTY('EngineEdition') AS int) IN (2, 3, 4)
 AND (i.sql_memory_model_desc IS NULL
  OR i.sql_memory_model_desc NOT IN ('CONVENTIONAL', 'LOCK_PAGES', 'LARGE_PAGES')
  OR (i.sql_memory_model_desc IN ('LOCK_PAGES', 'LARGE_PAGES') AND (c.mx IS NULL OR c.mx = 2147483647)))""",
        "cols": ["memory_model", "max_server_memory_mb", "physical_memory_mb", "note"],
        "severity": "low",
        "fix": "Agree a max server memory value with the server owner first: Microsoft strongly "
               "recommends a specific max server memory when Lock pages in memory is granted, because "
               "locked memory is not paged out and the default can leave too little for Windows and "
               "other processes. Do not set it too low either: a cap below what the workload needs can "
               "slow SQL Server sharply and cause out-of-memory errors. Size it from the host's RAM "
               "minus the operating system and every other consumer on the host (other instances, SSIS, "
               "backup and monitoring tools), and remember that some SQL Server memory sits outside max "
               "server memory (thread stacks, some allocations by linked servers and extended "
               "procedures). Test the value with the workload owner, record the current value so it can "
               "be set back, then set it with sp_configure 'max server memory (MB)' and RECONFIGURE in "
               "an agreed window (no restart is needed), watch memory and performance afterwards, and "
               "set the recorded value back if SQL Server comes under memory pressure. If the memory "
               "model is unknown, read it on the server (SELECT sql_memory_model_desc FROM "
               "sys.dm_os_sys_info) before acting. A server without locked pages (CONVENTIONAL) is not "
               "listed: Microsoft says to consider Lock pages in memory only when the error log shows "
               "the process being paged out (error 17890). This check reads settings only; it does not "
               "measure paging or memory pressure.",
    },
    {
        # Cost threshold for parallelism (CTFP) still at the default 5 where parallel plans are
        # possible. Microsoft: the default 5 is a starting point, not a recommendation; on modern
        # systems raising it can keep smaller OLTP queries on serial plans; change it in small
        # steps and observe a full business cycle. SQL Server ignores CTFP with one logical
        # processor, one processor left by the affinity mask, or server MAXDOP 1, so those are not
        # listed. Schedulers = sys.dm_os_schedulers rows with status exactly 'VISIBLE ONLINE'
        # (user-query schedulers the affinity mask leaves online; the DAC scheduler and hidden
        # ones are left out). A configured value of 5 still waiting for RECONFIGURE is listed too.
        # A missing CTFP row is one 'unknown' row, never clean; no visible online scheduler is an
        # 'unknown' row when either CTFP value is 5 (a raised value needs no scheduler count); a
        # missing MAXDOP row counts as parallel plans possible. Boxed SQL Server and Managed
        # Instance only (EngineEdition 2, 3, 4, 8): Azure SQL Database cannot set CTFP. S07 lists
        # CTFP 5 among other defaults without this context; S40 is the context-aware check.
        # Database scoped MAXDOP, Resource Governor and query hints are not read.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-cost-threshold-for-parallelism-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-os-schedulers-transact-sql
        # https://learn.microsoft.com/sql/t-sql/database-console-commands/dbcc-freeproccache-transact-sql
        "id": "S40", "title": "Cost threshold for parallelism at the default 5 where parallel plans are possible",
        "area": "Configuration",
        "sql": """SELECT COALESCE(CAST(x.ct AS varchar(11)), 'unknown'),
 COALESCE(CAST(x.ct_cfg AS varchar(11)), 'unknown'),
 COALESCE(CAST(x.md AS varchar(11)), 'unknown'),
 CAST(x.sched AS varchar(11)),
 CASE WHEN x.ct IS NULL THEN 'unknown: no cost threshold for parallelism value in sys.configurations'
  WHEN x.sched < 1 THEN 'unknown: sys.dm_os_schedulers shows no visible online scheduler'
  WHEN x.ct = 5 AND x.ct_cfg <> 5 THEN 'default 5 in use; the configured value waits for RECONFIGURE'
  WHEN x.ct = 5 THEN 'default 5 in use'
  ELSE 'configured back to the default 5; waits for RECONFIGURE' END
FROM (
 SELECT c.ct, c.ct_cfg, m.md, s.sched
 FROM (SELECT 1 AS k) a
 LEFT JOIN (SELECT CAST(value_in_use AS int) AS ct, CAST(value AS int) AS ct_cfg
  FROM sys.configurations WHERE name = 'cost threshold for parallelism') c ON 1 = 1
 LEFT JOIN (SELECT CAST(value_in_use AS int) AS md
  FROM sys.configurations WHERE name = 'max degree of parallelism') m ON 1 = 1
 CROSS JOIN (SELECT COUNT(*) AS sched FROM sys.dm_os_schedulers WHERE status = 'VISIBLE ONLINE') s
) x
WHERE CAST(SERVERPROPERTY('EngineEdition') AS int) IN (2, 3, 4, 8)
 AND (x.ct IS NULL
  OR ((x.ct = 5 OR x.ct_cfg = 5) AND (x.sched < 1 OR (x.sched > 1 AND COALESCE(x.md, 0) <> 1))))""",
        "cols": ["ctfp_in_use", "ctfp_configured", "maxdop_in_use", "visible_online_schedulers", "note"],
        "severity": "low",
        "fix": "Treat this as a tuning question for the workload owner, not a setting to change at "
               "once: Microsoft says the default 5 is a starting point, not a recommendation, and that "
               "on modern systems a higher value can keep smaller OLTP queries on serial plans. There "
               "is no single right value: cost is the optimizer's estimated relative cost, not seconds. "
               "Agree a test with the owner first and measure before and after, because a higher value "
               "can also slow larger queries that gain from parallel plans. Record the current value so "
               "it can be set back, then raise it in small steps with sp_configure 'cost threshold for "
               "parallelism' and RECONFIGURE (an advanced option) in an agreed window: no restart is "
               "needed, but RECONFIGURE of this option clears the plan cache, so expect extra compiles "
               "for a while. Observe a full business cycle before each further step, and set the "
               "recorded value back if the workload gets slower. Review max degree of parallelism "
               "(S37) with it. A configured value that differs from the value in use is waiting for "
               "RECONFIGURE. This check reads server settings only; it does not read database scoped "
               "MAXDOP, Resource Governor or query hints, and it does not measure parallelism waits or "
               "plan costs.",
    },
    {
        # Databases that are not ONLINE (sys.databases.state <> 0) or not MULTI_USER
        # (user_access <> 0), system databases included. Each state gets its own note from
        # Microsoft's database-states page; RESTORING can be normal (log shipping secondary,
        # mirroring mirror, availability group replica, restore WITH NORECOVERY) and is labelled
        # so, never called broken. Fail closed: sys.databases hides some rows from a login
        # without VIEW ANY DATABASE (and the page says an OFFLINE row may be hidden from
        # low-privileged users), so any database_id that has files in sys.master_files (visible
        # through VIEW ANY DEFINITION) but no sys.databases row is one 'unknown' row with the count.
        # Reads only; the error log is not read.
        # https://learn.microsoft.com/sql/relational-databases/databases/database-states
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-master-files-transact-sql
        # https://learn.microsoft.com/sql/t-sql/database-console-commands/dbcc-checkdb-transact-sql
        "id": "S41", "title": "Databases not ONLINE, or not open to all users (SINGLE_USER or RESTRICTED_USER)",
        "area": "Recoverability",
        "sql": """SELECT d.name, COALESCE(d.state_desc, 'unknown'), COALESCE(d.user_access_desc, 'unknown'),
 CASE WHEN d.state = 1 AND d.replica_id IS NOT NULL
   THEN 'RESTORING: availability group database; read sys.dm_hadr_database_replica_states before acting'
  WHEN d.state = 1
   THEN 'RESTORING: can be normal (log shipping secondary, mirroring mirror or restore WITH NORECOVERY); confirm with the owner'
  WHEN d.state = 2 THEN 'RECOVERING: recovery is running; check again later and read the error log if it stays'
  WHEN d.state = 3 THEN 'RECOVERY_PENDING: recovery could not start (missing files or resources); read the error log'
  WHEN d.state = 4 THEN 'SUSPECT: the primary filegroup may be damaged; read the error log and plan with the owner'
  WHEN d.state = 5 THEN 'EMERGENCY: set by a sysadmin for troubleshooting; find out who set it and why'
  WHEN d.state = 6 THEN 'OFFLINE: taken offline by a user action; confirm it is intended'
  WHEN COALESCE(d.state, -1) <> 0 THEN 'not ONLINE: state not described here; see the state column'
  WHEN d.user_access = 1 THEN 'ONLINE but SINGLE_USER: one connection at a time; confirm maintenance is over'
  WHEN d.user_access = 2 THEN 'ONLINE but RESTRICTED_USER: only db_owner, dbcreator and sysadmin can connect; confirm it is intended'
  ELSE 'ONLINE but user access unknown' END
FROM sys.databases d
WHERE COALESCE(d.state, -1) <> 0 OR COALESCE(d.user_access, -1) <> 0
UNION ALL
SELECT '(not visible to this login)', 'unknown', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; state unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1""",
        "cols": ["database", "state", "user_access", "note"],
        "severity": "medium",
        "fix": "Change nothing until the database's owner says whether this state is intended. RESTORING is "
               "normal on a log shipping secondary, a database mirroring mirror, an availability group "
               "replica, or while a restore WITH NORECOVERY is in progress; for availability group "
               "databases read sys.dm_hadr_database_replica_states first. RECOVERING is transient: check "
               "again later. For RECOVERY_PENDING, SUSPECT, or RECOVERING that does not end, read the SQL "
               "Server error log for the cause first (missing or locked files, a full disk, I/O errors). "
               "Microsoft says a RECOVERY_PENDING database is not damaged: fix the resource cause, not the "
               "data. For SUSPECT, plan the next step with the owner around a restore from a known good "
               "backup. Do not run DBCC CHECKDB with REPAIR_ALLOW_DATA_LOSS or set the database to "
               "EMERGENCY as a first step: repair can lose data, and Microsoft calls it a last resort "
               "after restoring from a backup. EMERGENCY and OFFLINE are set by a person: find out who "
               "and why before changing them. A database left in SINGLE_USER or RESTRICTED_USER after "
               "maintenance can lock the application out: confirm with the owner that the work is over "
               "before ALTER DATABASE ... SET MULTI_USER, and do not force other connections off to do "
               "it. '(not visible to this login)' means this login cannot see some databases in "
               "sys.databases, so their state is unknown: check the login's VIEW ANY DATABASE "
               "permission. This check reads sys.databases and sys.master_files only; it does not read "
               "the error log or prove that a database can be restored.",
    },
    {
        # Server permissions granted to the public server role beyond Microsoft's defaults.
        # Every login is a member of public and cannot be removed, so every login (new ones
        # too) holds whatever public holds. Defaults left out: GRANT VIEW ANY DATABASE on the
        # server, and GRANT CONNECT on the default TSQL endpoints (endpoint_id 2-5: TSQL Local
        # Machine, TSQL Named Pipes, TSQL Default TCP, TSQL Default VIA); Microsoft says public's
        # endpoint CONNECT is normal. A default granted WITH GRANT OPTION is listed (beyond the
        # default). DENY rows restrict and are not listed. Rows state what the catalog
        # holds, not each login's effective permissions (a DENY to a login still wins).
        # Fail closed: public role not visible = 'unknown' row, stored as a check error.
        # https://learn.microsoft.com/sql/relational-databases/policy-based-management/server-public-permissions
        # https://learn.microsoft.com/sql/relational-databases/security/authentication-access/server-level-roles
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-permissions-transact-sql
        "id": "S42", "title": "Server permissions granted to the public server role beyond Microsoft's defaults",
        "area": "Security",
        "sql": """SELECT p.permission_name, p.state_desc, p.class_desc, CONCAT(p.major_id, ''),
 CASE WHEN p.class = 100 THEN '(server)'
  WHEN p.class = 101 THEN COALESCE(g.name, '(name not visible)')
  WHEN p.class = 105 THEN COALESCE(e.name, '(name not visible)')
  ELSE '(name not read)' END,
 CASE WHEN p.state = 'W' THEN 'granted to public WITH GRANT OPTION; every login is a member of public'
  ELSE 'granted to public; every login is a member of public' END
FROM sys.server_permissions p
JOIN sys.server_principals r ON r.principal_id = p.grantee_principal_id AND r.name = 'public' AND r.type = 'R'
LEFT JOIN sys.server_principals g ON p.class = 101 AND g.principal_id = p.major_id
LEFT JOIN sys.endpoints e ON p.class = 105 AND e.endpoint_id = p.major_id
WHERE p.state IN ('G', 'W')
 AND NOT (p.state = 'G' AND p.class = 100 AND p.permission_name = 'VIEW ANY DATABASE')
 AND NOT (p.state = 'G' AND p.class = 105 AND p.permission_name = 'CONNECT' AND p.major_id IN (2, 3, 4, 5))
UNION ALL
SELECT 'unknown', 'unknown', 'unknown', 'unknown', '(public role)',
 'unknown: the public server role is not visible in sys.server_principals'
WHERE NOT EXISTS (SELECT 1 FROM sys.server_principals r2 WHERE r2.name = 'public' AND r2.type = 'R')
ORDER BY 1, 3, 4""",
        "cols": ["permission", "state", "class", "securable_id", "securable", "note"],
        # Public role not visible: the check could not assess the server, so the runner stores
        # a check error (report never clean) and compare reads that run as unknown, never fixed.
        "unjudged": {"col": "state", "value": "unknown",
                     "error": "not judged: the public server role is not visible in sys.server_principals "
                              "to this login, so its server permissions could not be read"},
        "severity": "medium",
        "fix": "Do not revoke at once: every login is a member of public, so a REVOKE ... FROM public "
               "removes the permission from every login that has no other grant of it, and applications, "
               "monitoring or jobs that rely on it can stop working. First record the current rows from "
               "sys.server_permissions for public so they can be granted back, and find with the owners "
               "which logins really need each permission. For an extra permission (state GRANT, or "
               "GRANT_WITH_GRANT_OPTION on a permission that is not a default): grant it to those named "
               "logins or to a user-defined server role that holds them, then revoke it from public in an "
               "agreed window and test the applications. For a default (VIEW ANY DATABASE, or CONNECT on "
               "a default TSQL endpoint) held WITH GRANT OPTION: keep the plain GRANT and review removing "
               "only the grant option (REVOKE GRANT OPTION FOR) in an agreed window. Before removing any "
               "grant option, check whether logins have granted the permission on to others: revoking it "
               "with CASCADE also removes those grants. Microsoft says not to grant server permissions to "
               "public; leave its default VIEW ANY DATABASE and CONNECT on the default TSQL endpoints in "
               "place. This check reads sys.server_permissions only: it does not work out each login's "
               "effective permissions (a DENY to a login still wins), and it does not list DENY rows or "
               "database-level grants to the public database role.",
    },
    {
        # Linked servers whose catch-all login mapping (local_principal_id = 0, the entry
        # sp_addlinkedsrvlogin writes when @locallogin is NULL) uses one fixed remote login
        # (uses_self_credential = 0, remote_name set): every local login without its own mapping
        # is mapped to that login. Rows are listed even with rpc out and data access off, and the
        # check does not prove the remote login works or what it may do remotely. Per-login mappings, self-credential mappings
        # and a catch-all with no remote login (connects with no login) are not listed. The
        # stored password is never exposed by the catalog view and is not read.
        # Fail closed: a login without VIEW ANY DEFINITION (and, on SQL Server 2022+, VIEW
        # SERVER SECURITY STATE) gets one 'unknown' row, stored as a check error.
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-linked-logins-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-servers-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-addlinkedsrvlogin-transact-sql
        "id": "S43", "title": "Linked servers with a catch-all mapping to one fixed remote login",
        "area": "Security",
        "sql": """SELECT s.name, CONCAT(s.server_id, ''), l.remote_name,
 CASE WHEN s.is_rpc_out_enabled = 1 THEN 'on' ELSE 'off' END,
 CASE WHEN s.is_data_access_enabled = 1 THEN 'on' ELSE 'off' END,
 'catch-all mapping: logins without their own mapping use this remote login for the link'
FROM sys.servers s
JOIN sys.linked_logins l ON l.server_id = s.server_id AND l.local_principal_id = 0
WHERE s.is_linked = 1 AND s.server_id > 0 AND l.uses_self_credential = 0 AND l.remote_name IS NOT NULL
UNION ALL
SELECT '(linked servers)', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: this login lacks VIEW ANY DEFINITION, or VIEW SERVER SECURITY STATE on SQL Server 2022+'
FROM (SELECT COALESCE(CAST(SERVERPROPERTY('ProductMajorVersion') AS int), 0) AS major) v
WHERE COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION'), 0) <> 1
 OR CASE WHEN v.major >= 16 THEN COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER SECURITY STATE'), 0)
  ELSE 1 END <> 1
ORDER BY 1, 2""",
        "cols": ["linked_server", "server_id", "remote_login", "rpc_out", "data_access", "note"],
        # server_id is numeric on every real row, so 'unknown' there can only be the sentinel
        # (a remote login could be named 'unknown'; the id cannot).
        "unjudged": {"col": "server_id", "value": "unknown",
                     "error": "not judged: this login cannot be shown to see every linked server login "
                              "mapping (needs VIEW ANY DEFINITION, and VIEW SERVER SECURITY STATE on SQL "
                              "Server 2022+)"},
        "severity": "medium",
        "fix": "Do not drop the linked server or its mapping at once: jobs, procedures, reports and "
               "applications may rely on it, and they stop working when the mapping changes. First record "
               "the current mappings (EXEC sp_helplinkedsrvlogin N'<linked server>') and find with the owners "
               "which logins, jobs and code use this linked server. On the remote server, check what the "
               "listed remote login can do there and cut it down to the least it needs. Then, in an agreed "
               "window, take one of two paths. Either give each local login that needs the link its own "
               "mapping (sp_addlinkedsrvlogin with @locallogin set), then remove the fixed catch-all "
               "(sp_droplinkedsrvlogin with @locallogin = NULL), because adding per-login mappings alone "
               "leaves every other login on the catch-all; removing it also hides the linked server from "
               "logins with no mapping of their own. Or make the catch-all use each login's own "
               "credentials (@useself = 'TRUE'; Windows logins may need Kerberos delegation). Then test the "
               "approved jobs and applications, and confirm that a login with no mapping of its own no "
               "longer reaches the link as the fixed remote login. rpc_out on means logins can also "
               "run remote procedures as the remote login; turn it off (EXEC master.dbo.sp_serveroption "
               "@server = N'<linked server>', @optname = N'rpc out', @optvalue = N'false') only after confirming nothing calls procedures through the link. Never put the "
               "remote password in a ticket or report. This check reads sys.servers and sys.linked_logins "
               "only: it does not list per-login mappings, does not read the stored password, and does "
               "not connect to the remote server, so it cannot tell whether the remote login works or what "
               "it is allowed to do there. A row is listed even when rpc out and data access are both "
               "off: those options turn off distributed queries and outgoing remote procedure calls, "
               "but the stored mapping stays configured.",
    },
    {
        # Enabled server-scoped LOGON triggers (sys.server_triggers with a LOGON row in
        # sys.server_trigger_events, is_disabled = 0). A logon trigger runs at every login after
        # authentication; a ROLLBACK, or an error that dooms its transaction, rejects the login
        # (Msg 17892), sysadmin members included. The trigger body is never read (no OBJECT_DEFINITION, no sys.server_sql_modules),
        # so the check cannot tell whether it blocks anyone. Disabled triggers are not listed.
        # Fail closed: without VIEW ANY DEFINITION the catalog view hides server triggers, so one
        # 'unknown' row is returned and stored as a check error.
        # https://learn.microsoft.com/sql/relational-databases/triggers/logon-triggers
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-triggers-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-server-trigger-events-transact-sql
        "id": "S44", "title": "Enabled logon triggers (run at every login)", "area": "Security",
        "sql": """SELECT t.name, CONCAT(t.object_id, ''), t.type_desc,
 CONVERT(varchar(19), t.create_date, 120), CONVERT(varchar(19), t.modify_date, 120),
 'enabled LOGON trigger: runs at every login; a ROLLBACK or a failing error in it rejects the login, sysadmin too'
FROM sys.server_triggers t
WHERE t.is_disabled = 0
 AND EXISTS (SELECT 1 FROM sys.server_trigger_events e WHERE e.object_id = t.object_id AND e.type_desc = 'LOGON')
UNION ALL
SELECT '(server triggers)', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: this login lacks VIEW ANY DEFINITION, so server triggers are hidden'
WHERE COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION'), 0) <> 1
ORDER BY 1, 2""",
        "cols": ["trigger", "object_id", "type", "created", "modified", "note"],
        # object_id is numeric on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "object_id", "value": "unknown",
                     "error": "not judged: this login cannot be shown to see every server trigger "
                              "(needs VIEW ANY DEFINITION)"},
        "severity": "medium",
        "fix": "Do not drop or disable a listed logon trigger at once: it may enforce a login rule or an "
               "audit that the owners rely on. First record its definition (an administrator can script it "
               "in SSMS; this report never reads it) and find its owner and purpose. Review its code for "
               "anything that can fail or slow down a login: tables it writes to, permissions of the "
               "logins it runs as (or its EXECUTE AS), ROLLBACK paths, slow queries and distributed "
               "transactions (error 3969). A ROLLBACK in a logon trigger, or an error that dooms its "
               "transaction, rejects the login (error 17892), for sysadmin members too, and its messages go to the SQL Server error log, "
               "not to the user. Before any change, confirm that an administrator can open the dedicated "
               "administrator connection (DAC) on this server: DAC, or starting the Database Engine in "
               "minimal configuration (-f), is the documented way back in when a logon trigger blocks "
               "every connection. Test the change on a non-production server, then apply it in an agreed "
               "window with an administrator session kept open, and confirm normal logins still work. "
               "This check reads sys.server_triggers and sys.server_trigger_events only: it never reads "
               "the trigger body, so it cannot tell whether the trigger blocks anyone or how long it takes. "
               "Disabled logon triggers are not listed.",
    },
    {
        # Enabled server-scoped DDL triggers (no LOGON event): context only. They run code when the
        # listed server or database DDL events happen (CREATE DATABASE, ALTER LOGIN, ...).
        # ddl_events counts the event rows in sys.server_trigger_events (event groups are stored as
        # their member events). Body never read; disabled triggers not listed; fail closed as S44.
        # https://learn.microsoft.com/sql/relational-databases/triggers/ddl-triggers
        "id": "S45", "title": "Enabled server-level DDL triggers (context)", "area": "Inventory",
        "sql": """SELECT t.name, CONCAT(t.object_id, ''), t.type_desc, CONCAT(COUNT(e.object_id), ''),
 CONVERT(varchar(19), t.create_date, 120), CONVERT(varchar(19), t.modify_date, 120)
FROM sys.server_triggers t
LEFT JOIN sys.server_trigger_events e ON e.object_id = t.object_id
WHERE t.is_disabled = 0
 AND NOT EXISTS (SELECT 1 FROM sys.server_trigger_events l WHERE l.object_id = t.object_id AND l.type_desc = 'LOGON')
GROUP BY t.name, t.object_id, t.type_desc, t.create_date, t.modify_date
UNION ALL
SELECT '(server triggers)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown'
WHERE COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION'), 0) <> 1
ORDER BY 1, 2""",
        "cols": ["trigger", "object_id", "type", "ddl_events", "created", "modified"],
        "unjudged": {"col": "object_id", "value": "unknown",
                     "error": "not judged: this login cannot be shown to see every server trigger "
                              "(needs VIEW ANY DEFINITION)"},
        "severity": "info",
    },
    {
        # Point-in-time metadata only; never read audit files, paths or predicate text.
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-server-audit-status-transact-sql
        "id": "S46", "title": "Server audit and failed-login capture gaps", "area": "Security",
        "sql": """SELECT 'server', '0', '(all audits)', 'none', 'n/a', 'no started server audit'
WHERE NOT EXISTS (
 SELECT 1 FROM sys.server_audits a JOIN sys.dm_server_audit_status s ON s.audit_id = a.audit_id
 WHERE a.is_state_enabled = 1 AND s.status_desc = 'STARTED')
UNION ALL
SELECT 'logins', '0', '(all audits)', 'none', 'n/a',
 'no started unfiltered audit with enabled FAILED_LOGIN_GROUP specification'
WHERE NOT EXISTS (
 SELECT 1 FROM sys.server_audits a
 JOIN sys.dm_server_audit_status s ON s.audit_id = a.audit_id
 JOIN sys.server_audit_specifications p ON p.audit_guid = a.audit_guid
 JOIN sys.server_audit_specification_details d ON d.server_specification_id = p.server_specification_id
 WHERE a.is_state_enabled = 1 AND s.status_desc = 'STARTED' AND a.predicate IS NULL
 AND p.is_state_enabled = 1 AND d.audit_action_name = 'FAILED_LOGIN_GROUP')
UNION ALL
SELECT 'audit', CONCAT(a.audit_id, ''), a.name, COALESCE(s.status_desc, 'unknown'),
 a.on_failure_desc, 'enabled audit is not STARTED'
FROM sys.server_audits a LEFT JOIN sys.dm_server_audit_status s ON s.audit_id = a.audit_id
WHERE a.is_state_enabled = 1 AND COALESCE(s.status_desc, 'unknown') <> 'STARTED'
UNION ALL
SELECT 'visibility', 'unknown', '(all audits)', 'unknown', 'unknown', 'audit metadata visibility is unverified'
WHERE COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION'), 0) <> 1
ORDER BY 1, 2""",
        "cols": ["scope", "audit_id", "audit", "status", "on_failure", "issue"],
        "unjudged": {"col": "audit_id", "value": "unknown",
                     "error": "not judged: needs VIEW ANY DEFINITION for complete audit metadata visibility"},
        "severity": "low",
        "fix": "Review audit requirements with the security owner before changing anything; other logging "
               "systems may meet the policy. This is a point-in-time metadata check, not proof that events "
               "were written, retained or reviewed. A filtered audit is not counted as complete failed-login "
               "capture because its predicate can exclude events; this report never reads predicate text "
               "or audit files. Review enabled specifications and runtime status. For an enabled audit that "
               "is not STARTED, have an administrator inspect the SQL Server error log, target access and "
               "available space; CONTINUE permits operations to continue when audit writes fail. This DMV "
               "shows current status, not a history of the last file failure. Do not switch to SHUTDOWN or "
               "FAIL_OPERATION automatically: these can stop the server or reject operations. Plan bounded "
               "storage, retention, access control and failure monitoring with the owner, test on a disposable "
               "server, then use an approved change window. No rows means these metadata gaps were not "
               "observed, not proof of compliance or successful capture. Permission failures are not judged.",
    },
    {
        # SQL Server Agent service state and start mode, read from sys.dm_server_services
        # (VIEW SERVER STATE; VIEW SERVER SECURITY STATE on 2022+, which VIEW SERVER STATE
        # covers). status_desc: Running, Stopped, Paused or Other (... pending); startup_type_desc:
        # Automatic, Manual, Disabled or Other. The Agent row is matched by its executable
        # (SQLAGENT.EXE) or its service name; the path itself is never returned. Only EngineEdition
        # 2 (Standard, Web, Business Intelligence) and 3 (Enterprise, Developer, Evaluation):
        # Express (4) has no Agent, Azure SQL has no such service.
        # A clustered Agent is a cluster resource whose Windows start mode is Manual by design, so
        # start mode is judged only when is_clustered is not Y. An Agent row may be absent on
        # Linux (Agent there is set by mssql-conf); a missing row or an unknown status is not
        # judged, never clean.
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-server-services-transact-sql
        # https://learn.microsoft.com/sql/database-engine/configure-windows/start-stop-pause-resume-restart-sql-server-services
        # https://learn.microsoft.com/ssms/agent/autorestart-sql-server-agent-sql-server-management-studio
        # https://learn.microsoft.com/sql/linux/sql-server-linux-setup-sql-agent
        "id": "S47", "title": "SQL Server Agent service not running or not set to start automatically",
        "area": "Recoverability",
        "sql": """SELECT COALESCE(s.servicename, '(Agent service row not found)'),
 COALESCE(s.status_desc, 'unknown'),
 COALESCE(s.startup_type_desc, 'unknown'),
 CASE WHEN s.servicename IS NULL OR s.status_desc IS NULL
  THEN 'not judged: sys.dm_server_services shows no Agent row or no status (on Linux, Agent is set with mssql-conf)'
  WHEN s.status_desc <> 'Running' AND COALESCE(s.startup_type_desc, '') <> 'Automatic'
   AND COALESCE(s.is_clustered, 'N') <> 'Y'
  THEN 'reported state is not Running and start mode is not Automatic: scheduled jobs and alerts may not run'
  WHEN s.status_desc <> 'Running'
  THEN 'reported state is not Running: scheduled jobs (backups, maintenance) and alerts may not run until it is'
  ELSE 'running now, but start mode is not Automatic: after a restart, jobs and alerts may not run until someone starts Agent' END
FROM (SELECT 1 AS one) o
LEFT JOIN sys.dm_server_services s
 ON UPPER(s.filename) LIKE '%SQLAGENT.EXE%' OR s.servicename LIKE 'SQL Server Agent%'
WHERE CAST(SERVERPROPERTY('EngineEdition') AS int) IN (2, 3)
 AND (s.servicename IS NULL OR s.status_desc IS NULL OR s.status_desc <> 'Running'
  OR (COALESCE(s.startup_type_desc, '') <> 'Automatic' AND COALESCE(s.is_clustered, 'N') <> 'Y'))""",
        "cols": ["service", "status", "start_mode", "note"],
        "unjudged": {"col": "status", "value": "unknown",
                     "error": "not judged: no SQL Server Agent row or status in sys.dm_server_services "
                              "(Linux: check mssql-conf sqlagent.enabled)"},
        "severity": "medium",
        "fix": "Confirm with the server owner that Agent is meant to run here: some servers schedule "
               "backups and maintenance with another tool, and then this row is expected. If Agent "
               "should run, find out why it stopped first (the SQL Server Agent log and the Windows "
               "System event log). Then use SQL Server Configuration Manager (not the Windows Services "
               "tool) to set the SQL Server Agent service Start Mode to Automatic and start it; starting "
               "Agent does not restart the Database Engine. On a failover cluster instance, leave the "
               "start mode alone and bring the Agent resource online with the cluster tools. After it "
               "runs, check S24 and each job's history for runs missed while Agent was stopped, and "
               "take any missed backups. Consider the Agent option Auto restart SQL Server Agent if it "
               "stops unexpectedly. On Linux, Agent is turned on with mssql-conf (sqlagent.enabled) "
               "and a restart of the mssql-server service, which also restarts the Database Engine: "
               "do that only in an agreed window. This check reads the service state once; it does "
               "not prove that jobs ran or succeeded.",
    },
    {
        # Thresholds: 64 MB is the documented FILEGROWTH default since SQL Server 2016; Microsoft's
        # autogrow guidance says small increments can fragment disks and slow the system.
        # https://learn.microsoft.com/troubleshoot/sql/database-engine/database-file-operations/considerations-autogrow-autoshrink
        "id": "S48", "title": "Small fixed autogrowth on large data or log files", "area": "Configuration",
        "sql": """SELECT DB_NAME(database_id), name, type_desc, CAST(growth AS bigint) * 8, CAST(size AS bigint) / 128
FROM sys.master_files
WHERE database_id <> 2 AND type IN (0, 1) AND is_percent_growth = 0
  AND growth > 0 AND growth < 8192 AND size >= 131072
  AND (max_size = -1 OR max_size > size)
  AND (type <> 1 OR size < 268435456)
ORDER BY 1, 2""",
        "cols": ["database", "file", "type", "growth_kb", "size_mb"], "severity": "low",
        "fix": "Review with the database owner before changing anything. This check reads settings only and "
               "does not measure how often a file grew: a pre-sized or idle file may never grow. If a file "
               "of 1 GB or more needs substantial extra space, a fixed step under 64 MB can cause repeated "
               "small growth events: each can pause the sessions that need the space, small steps can fragment the disk, and "
               "on a log file every growth adds virtual log files (VLFs). Microsoft gives about one-eighth "
               "of the file size as a starting point to test, not a fixed rule. Data files: check free "
               "disk space and instant file initialization first (without it each growth zero-fills the "
               "new space, so a larger step takes longer). Log files are always zero-filled, except that "
               "on SQL Server 2022 and later growths of up to 64 MB can use instant file initialization, "
               "so a log step above 64 MB can make each growth slower there: test the log step against "
               "the workload rather than assuming larger is better. Then set a fixed FILEGROWTH in MB "
               "with ALTER DATABASE ... MODIFY FILE in an approved change window. Changing the growth "
               "step does not move data, shrink the file or remove existing VLFs. Better still, pre-size "
               "files so autogrowth is a safety net, not routine.",
    },
    {
        # Enabled SQL Agent proxies that may run operating-system job steps (subsystem ids
        # 2 ActiveScripting, 3 CmdExec, 12 PowerShell, fixed by sp_grant_proxy_to_subsystem),
        # one row per recorded grantee (msdb.dbo.sysproxylogin) other than the sysadmin fixed
        # server role and logins that are DIRECT members of sysadmin. Membership through a
        # Windows group or a nested server role is not resolved, so such a login is still
        # listed. A listed principal also needs an Agent role in msdb (SQLAgentUserRole or
        # higher) to create a job step that uses the proxy; this check does not read that.
        # msdb.dbo.sysproxies, sysproxysubsystem and sysproxylogin are readable only by
        # sysadmin unless granted: sql/grant-reader.sql grants these exact columns only (never
        # description or user_sid). Unreadable tables make the check error (Msg 229/230),
        # stored as not run, never clean. sys.credentials gives the credential name and
        # identity only; no secret is readable from any catalog view. Without VIEW ANY
        # DEFINITION, logins and credentials are hidden, so one 'unknown' row is returned and
        # stored as a check error. A grantee row whose principal cannot be resolved is kept
        # (never dropped by a NULL comparison) and shown by SID. Linux does not support these
        # Agent subsystems; rows are still listed (msdb holds the grant) with a Linux note.
        # https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysproxies-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysproxylogin-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-tables/dbo-sysproxysubsystem-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-grant-proxy-to-subsystem-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-credentials-transact-sql
        # https://learn.microsoft.com/ssms/agent/create-a-sql-server-agent-proxy
        "id": "S49", "title": "SQL Agent proxies for CmdExec, PowerShell or ActiveScripting granted outside sysadmin",
        "area": "Security",
        "sql": """SELECT p.name, CONCAT(p.proxy_id, ''),
 STUFF(CONCAT(
  CASE WHEN EXISTS (SELECT ps.proxy_id FROM msdb.dbo.sysproxysubsystem ps
   WHERE ps.proxy_id = p.proxy_id AND ps.subsystem_id = 3) THEN ', CmdExec' ELSE '' END,
  CASE WHEN EXISTS (SELECT ps.proxy_id FROM msdb.dbo.sysproxysubsystem ps
   WHERE ps.proxy_id = p.proxy_id AND ps.subsystem_id = 12) THEN ', PowerShell' ELSE '' END,
  CASE WHEN EXISTS (SELECT ps.proxy_id FROM msdb.dbo.sysproxysubsystem ps
   WHERE ps.proxy_id = p.proxy_id AND ps.subsystem_id = 2) THEN ', ActiveScripting' ELSE '' END), 1, 2, ''),
 COALESCE(sp.name, dp.name, '(principal not found)'),
 CASE pl.flags WHEN 0 THEN 'login' WHEN 1 THEN 'server role' WHEN 2 THEN 'msdb role'
  ELSE CONCAT('unknown flags ', pl.flags) END,
 COALESCE(CONVERT(varchar(200), pl.sid, 1), '(no sid)'),
 COALESCE(c.name, '(credential not visible)'), COALESCE(c.credential_identity, '(not visible)'),
 CASE WHEN @@VERSION LIKE N'%on Linux%'
  THEN 'Linux: these Agent subsystems are not supported here, so no job step can use this proxy on this server'
  ELSE 'recorded proxy grant not excluded as the sysadmin role or a direct sysadmin member; effective rights, Agent role membership and job-step execution are not checked' END
FROM msdb.dbo.sysproxies p
JOIN msdb.dbo.sysproxylogin pl ON pl.proxy_id = p.proxy_id
LEFT JOIN sys.server_principals sp ON pl.flags IN (0, 1) AND sp.sid = pl.sid
LEFT JOIN msdb.sys.database_principals dp ON pl.flags = 2 AND dp.sid = pl.sid AND dp.type = 'R'
LEFT JOIN sys.credentials c ON c.credential_id = p.credential_id
WHERE p.enabled = 1
 AND EXISTS (SELECT ps.proxy_id FROM msdb.dbo.sysproxysubsystem ps
  WHERE ps.proxy_id = p.proxy_id AND ps.subsystem_id IN (2, 3, 12))
 AND NOT (pl.flags = 1 AND COALESCE(sp.name, '') = 'sysadmin')
 AND NOT (pl.flags = 0 AND EXISTS (SELECT rm.member_principal_id FROM sys.server_role_members rm
  JOIN sys.server_principals r ON r.principal_id = rm.role_principal_id
  WHERE rm.member_principal_id = sp.principal_id AND r.name = 'sysadmin'))
UNION ALL
SELECT '(proxies)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: this login lacks VIEW ANY DEFINITION, so logins, roles and credentials are hidden'
WHERE COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION'), 0) <> 1
ORDER BY 1, 2, 4, 6""",
        "cols": ["proxy", "proxy_id", "subsystems", "grantee", "grantee_type", "grantee_sid",
                 "credential", "credential_identity", "note"],
        # proxy_id is numeric on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "proxy_id", "value": "unknown",
                     "error": "not judged: this login lacks VIEW ANY DEFINITION, so it cannot see every "
                              "proxy grantee and credential"},
        "severity": "medium",
        "fix": "Do not delete or disable the proxy at once: jobs that use it fail when it changes. First "
               "list the job steps that use this proxy (msdb.dbo.sysjobsteps.proxy_id, read as a sysadmin) "
               "and agree with their owners who really needs to run operating-system steps. Check what the "
               "credential identity can reach on the server, the file shares and the network, and cut it "
               "down to the least those jobs need. Then, in an agreed window, remove each principal that "
               "should not use the proxy (EXEC msdb.dbo.sp_revoke_login_from_proxy @name = N'<grantee>', "
               "@proxy_name = N'<proxy>'): jobs owned by a removed login that use this proxy then fail, so "
               "move those steps first. A grant to an msdb role (public above all) reaches every member, "
               "now and later: prefer a grant to the few named logins that need it. Remove a subsystem "
               "the proxy does not need with sp_revoke_proxy_from_subsystem. Never put the credential "
               "secret in a ticket or report. This check reads proxy metadata only: it does not read "
               "job steps or Agent role membership in msdb, does not test the credential and does not "
               "show what the identity may do. Only direct sysadmin membership is excluded: a login "
               "that is sysadmin through a Windows group or a nested server role is still listed; "
               "confirm it. A grantee shown as '(principal not found)' points to a dropped principal: "
               "match it by grantee_sid.",
    },
    {
        # Contained database authentication: the server option (sys.configurations, listed when
        # on now or configured on) and every database whose containment is not NONE
        # (sys.databases.containment, SQL Server 2012+). Users with passwords in a contained
        # database authenticate at the database, without a server login. Rows describe the
        # settings only; contained users are not listed and their use is not proved.
        # Fail closed: no sys.configurations row for the option, or databases with files in
        # sys.master_files but no visible sys.databases row, give an 'unknown' row (stored as a
        # check error). One severity per check, so the server row is low too, not info.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/contained-database-authentication-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/databases/security-best-practices-with-contained-databases
        # https://learn.microsoft.com/sql/relational-databases/databases/contained-databases
        # https://learn.microsoft.com/sql/relational-databases/security/auditing/sql-server-audit-action-groups-and-actions
        "id": "S50", "title": "Contained database authentication on, or partially contained databases",
        "area": "Security",
        "sql": """SELECT '(server option)', '(instance)', CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)),
 CASE WHEN c.in_use = 1 AND c.cfg = 1
   THEN 'on: contained databases can be created or attached, and their users with passwords can connect without a server login'
  WHEN c.in_use = 1 THEN 'on now; configured off, waits for RECONFIGURE'
  ELSE 'off now; configured on, takes effect at RECONFIGURE' END
FROM (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'contained database authentication') c
WHERE c.in_use = 1 OR c.cfg = 1
UNION ALL
SELECT d.name, COALESCE(d.containment_desc, CONCAT('containment ', d.containment)),
 COALESCE(CAST(c.in_use AS varchar(11)), 'unknown'), COALESCE(CAST(c.cfg AS varchar(11)), 'unknown'),
 CASE WHEN c.in_use IS NULL THEN 'unknown: no contained database authentication value in sys.configurations'
  WHEN c.in_use = 1 THEN 'contained users with passwords can connect to this database without a server login'
  ELSE 'contained database authentication is off in use, so contained users cannot connect now; they can once it is on' END
FROM sys.databases d
LEFT JOIN (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'contained database authentication') c ON 1 = 1
WHERE d.containment <> 0
UNION ALL
SELECT '(server option)', '(instance)', 'unknown', 'unknown',
 'unknown: no contained database authentication value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'contained database authentication')
UNION ALL
SELECT '(not visible to this login)', 'unknown', 'unknown', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; containment unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1, 2""",
        "cols": ["name", "containment", "cda_in_use", "cda_configured", "note"],
        # cda_in_use is '0' or '1' on every real row, so 'unknown' there can only be a sentinel.
        "unjudged": {"col": "cda_in_use", "value": "unknown",
                     "error": "not judged: settings metadata is missing or invalid, or database coverage is incomplete; "
                              "this does not establish a login permission failure. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "low",
        "fix": "Change nothing until each listed database's owner says whether contained users are intended. "
               "Do not turn the server option off as a first step: Microsoft says setting it to 0 disables "
               "contained database authentication for every contained database, so applications that sign in "
               "as contained users stop connecting. Also do not drop contained users or change a database's "
               "containment as cleanup; that is a separate owner-approved migration. First, in each listed "
               "database, record its users with passwords (sys.database_principals where authentication_type_desc "
               "is DATABASE) and who holds ALTER ANY USER (for example db_owner and db_accessadmin members): "
               "Microsoft says those users can grant access to the instance without the server administrators, "
               "and contained users do not appear in the server's login list. If only the server option row "
               "is listed (no database is contained), agree with the owners to set the option to 0 with "
               "sp_configure and RECONFIGURE in an approved window, after recording the current value so it "
               "can be set back. While any database is still contained, a plain RECONFIGURE does not apply 0: "
               "Microsoft documents RECONFIGURE WITH OVERRIDE for that case, and it cuts off every contained "
               "user on the instance, so treat it as a separate owner-approved, instance-wide authentication "
               "change with a tested rollback, never as routine cleanup. If contained users are needed, "
               "follow Microsoft's security best practices for contained databases: limit ALTER ANY USER, "
               "prefer Windows authentication, do not give contained users the same names as server logins, "
               "keep the guest user disabled in other databases (D08), keep AUTO_CLOSE off (S04), restrict "
               "access to the database and backup files (they hold the password hashes), and audit sign-ins "
               "with the SUCCESSFUL_DATABASE_AUTHENTICATION_GROUP and FAILED_DATABASE_AUTHENTICATION_GROUP "
               "audit action groups. A row with the option off in use means contained users cannot connect "
               "now but can as soon as it is turned on. This check reads sys.configurations, sys.databases and "
               "sys.master_files only; it does not list contained users or prove that anyone uses them.",
    },
    {
        # Default trace turned off: sys.configurations 'default trace enabled' (an advanced
        # option, default 1) is 0 in use, or the configured value differs from the value in use
        # (waits for RECONFIGURE). Singleton: at most one row. Reads sys.configurations only
        # (sys.traces needs ALTER TRACE, so whether the trace is really running, its files and
        # any Extended Events replacement are not read). Fail closed: no sys.configurations row
        # for the option gives an 'unknown' row, stored as a check error (not judged).
        # https://learn.microsoft.com/sql/database-engine/configure-windows/default-trace-enabled-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-configurations-transact-sql
        "id": "S51", "title": "Default trace turned off, or waiting for RECONFIGURE",
        "area": "Configuration",
        "sql": """SELECT CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)),
 CASE WHEN c.in_use = 0 AND c.cfg = 0
   THEN 'off: the default trace is not recording; the built-in default is 1 (on)'
  WHEN c.in_use = 0 THEN 'off now; configured on, takes effect at RECONFIGURE'
  ELSE 'on now; configured off, the default trace stops at the next RECONFIGURE' END
FROM (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'default trace enabled') c
WHERE c.in_use = 0 OR c.cfg <> c.in_use
UNION ALL
SELECT 'unknown', 'unknown', 'unknown: no default trace enabled value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'default trace enabled')""",
        "cols": ["dt_in_use", "dt_configured", "note"],
        # dt_in_use is '0' or '1' on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "dt_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "Ask the instance owner why the default trace is off before changing it: it may have been "
               "turned off on purpose. Microsoft marks the default trace as deprecated and recommends "
               "Extended Events instead, so if an Extended Events session already records what your team "
               "needs (configuration changes, object creates and drops, file growth, and similar events), "
               "leaving it off can be a valid decision; write that down. If nothing replaces it, agree with "
               "the owner to turn it back on: record the current values of 'default trace enabled' and "
               "'show advanced options' so they can be set back, then, in an agreed change window, run "
               "sp_configure 'show advanced options', 1; RECONFIGURE; sp_configure 'default trace enabled', "
               "1; RECONFIGURE; and set 'show advanced options' back to its recorded value. Microsoft says "
               "the change takes effect at once, without a restart; the default trace writes small "
               "rollover files (log.trc) to the instance's LOG folder, so check that folder has free space. "
               "A configured value that differs from the value in use waits for RECONFIGURE; if it is "
               "configured off, find out who changed it before the next RECONFIGURE stops the trace. This "
               "check reads sys.configurations only: it does not read sys.traces, so it does not prove the "
               "trace is running when the option is on, and it does not read the trace files or look for "
               "an Extended Events replacement.",
    },
    {
        # Cross-database ownership chaining: the server option (sys.configurations
        # 'cross db ownership chaining', listed when on now or configured on) and every user
        # database with sys.databases.is_db_chaining_on = 1. master (1), tempdb (2) and msdb (4)
        # have it on by design and are skipped by database_id. Microsoft: with the server option
        # on, every user database can take part regardless of its own setting; a local database
        # user with elevated privileges can exploit chaining to escalate permissions and
        # potentially gain sysadmin. Rows describe settings only: objects and actual chains are
        # not read. Fail closed: no sys.configurations row for the option, or databases with files
        # in sys.master_files but no visible sys.databases row, give an 'unknown' row (stored as
        # a check error). One severity per check, so database rows are medium too.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/cross-db-ownership-chaining-server-configuration-option
        # https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        "id": "S52", "title": "Cross-database ownership chaining on for the instance, or for user databases",
        "area": "Security",
        "sql": """SELECT '(server option)', '(instance)', CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)),
 CASE WHEN c.in_use = 1 AND c.cfg = 1
   THEN 'on: every user database can take part in cross-database ownership chains, whatever its own setting'
  WHEN c.in_use = 1 THEN 'on now; configured off, waits for RECONFIGURE'
  ELSE 'off now; configured on, takes effect at RECONFIGURE' END
FROM (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'cross db ownership chaining') c
WHERE c.in_use = 1 OR c.cfg = 1
UNION ALL
SELECT d.name, 'database',
 COALESCE(CAST(c.in_use AS varchar(11)), 'unknown'), COALESCE(CAST(c.cfg AS varchar(11)), 'unknown'),
 CASE WHEN c.in_use IS NULL THEN 'unknown: no cross db ownership chaining value in sys.configurations'
  WHEN c.in_use = 1 THEN 'DB_CHAINING on; the server option is on too, so this database takes part either way'
  ELSE 'DB_CHAINING on: can be the source or target of an ownership chain with other databases that have it on (master, tempdb and msdb do by design)' END
FROM sys.databases d
LEFT JOIN (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'cross db ownership chaining') c ON 1 = 1
WHERE d.is_db_chaining_on = 1 AND d.database_id NOT IN (1, 2, 4)
UNION ALL
SELECT '(server option)', '(instance)', 'unknown', 'unknown',
 'unknown: no cross db ownership chaining value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'cross db ownership chaining')
UNION ALL
SELECT '(not visible to this login)', 'unknown', 'unknown', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; chaining setting unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1, 2""",
        "cols": ["name", "scope", "xdb_in_use", "xdb_configured", "note"],
        # xdb_in_use is '0' or '1' on every real row, so 'unknown' there can only be a sentinel.
        "unjudged": {"col": "xdb_in_use", "value": "unknown",
                     "error": "not judged: settings metadata is missing or invalid, or database coverage is incomplete; "
                              "this does not establish a login permission failure. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "medium",
        "fix": "Change nothing until the instance owner and each listed database's owner say whether "
               "cross-database ownership chaining is needed. Do not turn it off as a first step: procedures, "
               "views and functions that read objects in another database through a chain can stop working, "
               "and Microsoft says to fully test all applications, including third-party ones, before turning "
               "it off on a production server. First record the current values (the server option, and "
               "is_db_chaining_on for each database) so they can be set back. Microsoft says a local database "
               "user with elevated privileges can exploit ownership chaining to escalate permissions and "
               "potentially gain sysadmin, so for each listed database record who owns it (S33) and who can "
               "create or change objects in it (db_owner and db_ddladmin members), and review it together with "
               "TRUSTWORTHY (S04). If the server option row is listed, Microsoft recommends turning the option "
               "off for the instance and turning DB_CHAINING on only for the individual databases that need "
               "it: after testing, in an agreed change window, set DB_CHAINING ON for those databases first, "
               "then run sp_configure 'cross db ownership chaining', 0 and RECONFIGURE. For a listed database "
               "that the owner confirms does not need chaining, run ALTER DATABASE <name> SET DB_CHAINING OFF "
               "in an agreed window after testing; keep it on only for trusted, related databases whose owners "
               "and object creators you trust. Leave master, tempdb and msdb as they are: chaining is on there "
               "by design. Microsoft says the server option needs a sysadmin member and DB_CHAINING needs "
               "ALTER ANY DATABASE permission; neither needs a restart. A configured value "
               "that differs from the value in use waits for RECONFIGURE; find out who changed it first. This "
               "check reads sys.configurations, sys.databases and sys.master_files only: it does not list the "
               "objects or chains that use the setting or prove that anyone uses it.",
    },
    {
        # Startup procedures: every procedure in master with sys.procedures.is_auto_executed = 1
        # (marked with sp_procoption 'startup'), with its create/modify dates and the 'scan for
        # startup procs' option. Microsoft: such a procedure runs every time the instance starts,
        # with the same permissions as sysadmin members; startup procedures must be in master.
        # A common place to hide persistence. The body is never read (no OBJECT_DEFINITION, no
        # sys.sql_modules). Fail closed: catalog views hide what the login cannot see, so the
        # server-level VIEW ANY DEFINITION probe alone is not enough (a narrower deny can hide one
        # procedure). An 'unknown' row (stored as a check error) is returned when the login lacks
        # effective VIEW DEFINITION on the server, on master or on master's dbo schema (where
        # startup procedures must live), or when master.sys.database_permissions shows any
        # VIEW DEFINITION or CONTROL deny on the database, an object or a schema (any grantee:
        # conservative), or when the option has no sys.configurations row. An object-level deny
        # whose own permission row is also hidden from the login cannot be detected.
        # https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-procoption-transact-sql
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-scan-for-startup-procs-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/stored-procedures/execute-a-stored-procedure
        "id": "S53", "title": "Stored procedures in master marked to run at every service start",
        "area": "Security",
        "sql": """SELECT sc.name, p.name, CAST(p.object_id AS varchar(11)), p.type_desc,
 CONVERT(varchar(19), p.create_date, 120), CONVERT(varchar(19), p.modify_date, 120),
 COALESCE(CAST(c.in_use AS varchar(11)), 'unknown'), COALESCE(CAST(c.cfg AS varchar(11)), 'unknown'),
 CASE WHEN c.cfg IS NULL THEN 'unknown: no scan for startup procs value in sys.configurations'
  WHEN c.cfg = 1 THEN 'marked startup: runs with sysadmin permissions at each service start while scan for startup procs is configured 1'
  ELSE 'marked startup, but scan for startup procs is configured 0: it does not run at service start while the option stays 0; turning the option on re-arms it' END
FROM master.sys.procedures p
JOIN master.sys.schemas sc ON sc.schema_id = p.schema_id
LEFT JOIN (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'scan for startup procs') c ON 1 = 1
WHERE p.is_auto_executed = 1
UNION ALL
SELECT '(server option)', 'scan for startup procs', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: no scan for startup procs value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'scan for startup procs')
UNION ALL
SELECT '(master procedures)', '(not visible to this login)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: this login cannot be shown to see every procedure in master (VIEW ANY DEFINITION, VIEW DEFINITION on master or its dbo schema missing, or a VIEW DEFINITION or CONTROL deny in master)'
WHERE COALESCE(HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION'), 0) <> 1
 OR COALESCE(HAS_PERMS_BY_NAME('master', 'DATABASE', 'VIEW DEFINITION'), 0) <> 1
 OR COALESCE(HAS_PERMS_BY_NAME('dbo', 'SCHEMA', 'VIEW DEFINITION'), 0) <> 1
 OR EXISTS (SELECT 1 FROM master.sys.database_permissions dp
  WHERE dp.state = 'D' AND dp.permission_name IN ('VIEW DEFINITION', 'CONTROL') AND dp.class IN (0, 1, 3))
ORDER BY 1, 2""",
        "cols": ["schema", "procedure", "object_id", "type", "created", "modified",
                 "scan_in_use", "scan_configured", "note"],
        # scan_in_use is '0' or '1' on every judged row; 'unknown' there means the option or the
        # procedure list could not be read.
        "unjudged": {"col": "scan_in_use", "value": "unknown",
                     "error": "not judged: the scan for startup procs configuration row is missing or invalid, or "
                              "procedure visibility in master is not established; a missing row alone does not diagnose "
                              "login permissions. If procedures are hidden, this login needs VIEW ANY DEFINITION and no "
                              "VIEW DEFINITION or CONTROL deny in master"},
        "severity": "medium",
        "fix": "Do not unmark or drop a listed procedure at once: it may do needed work at startup (for "
               "example create a global temporary table in tempdb), and something may depend on it. Find its "
               "owner and purpose first. Microsoft says a startup procedure runs every time the instance starts, "
               "with the same permissions as members of the sysadmin role, so treat one that nobody can explain "
               "as a possible security incident: keep the evidence (an administrator scripts its definition in "
               "SSMS; this report never reads it), compare the created and modified dates with your change "
               "records and the SQL Server error log, and review who is a sysadmin member, because only "
               "sysadmin members can mark a procedure for startup. Review its code for anything it runs outside "
               "SQL Server, logins or permissions it creates, and data it sends elsewhere. If the owners agree it "
               "is not needed, in an agreed change window run EXEC sp_procoption @ProcName = N'<procedure>', "
               "@OptionName = 'startup', @OptionValue = 'off' (needs sysadmin) before you change or drop the "
               "procedure itself; when the last startup procedure is unmarked, SQL Server sets scan for startup "
               "procs back to 0 on its own. Setting scan for startup procs to 0 alone leaves the mark in place, "
               "takes effect only at the next service start, and anyone who turns the option on again re-arms "
               "every marked procedure. This check reads master.sys.procedures, master.sys.schemas and "
               "sys.configurations only (plus master.sys.database_permissions to spot denies that could "
               "hide a procedure): it never reads the procedure body, so it cannot tell what the "
               "procedure does or whether it ran at the last start.",
    },
    {
        # Single-use plan cache bloat with 'optimize for ad hoc workloads' off (value_in_use 0).
        # One row (singleton) when single-use ad hoc compiled plans (usecounts = 1, objtype
        # Adhoc, cacheobjtype 'Compiled Plan') in sys.dm_exec_cached_plans hold at least 512 MB
        # AND at least 25% of all plan cache bytes in that DMV. Exact bytes decide; MB and
        # percent are display only. The thresholds sit in one derived table (t) so the lab can
        # run the same text with them at 0. Prepared plans are not counted: usecounts = 1 on a
        # prepared plan does not show the statement ran only once, and Microsoft describes the
        # option for workloads with many single-use ad hoc batches. A point-in-time read: the
        # cache changes all the time and is emptied at restart.
        # Permission for sys.dm_exec_cached_plans: VIEW SERVER STATE on SQL Server 2019 and
        # earlier; VIEW SERVER PERFORMANCE STATE on SQL Server 2022 and later, which VIEW SERVER
        # STATE implies (GRANT Server Permissions). The reader already holds VIEW SERVER STATE;
        # without it the DMV read fails and the runner stores a check error. No
        # sys.configurations row = 'unknown' (not judged).
        # https://learn.microsoft.com/sql/database-engine/configure-windows/optimize-for-ad-hoc-workloads-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-exec-cached-plans-transact-sql
        # https://learn.microsoft.com/sql/t-sql/statements/grant-server-permissions-transact-sql
        "id": "S54", "title": "Single-use plans fill the plan cache while optimize for ad hoc workloads is off",
        "area": "Performance",
        "sql": """SELECT CAST(x.opt AS varchar(11)), CAST(x.opt_cfg AS varchar(11)),
 CAST(CAST(x.single_b / 1048576.0 AS decimal(19, 1)) AS varchar(24)),
 CAST(CAST(x.total_b / 1048576.0 AS decimal(19, 1)) AS varchar(24)),
 CAST(CAST(100.0 * x.single_b / NULLIF(x.total_b, 0) AS decimal(5, 1)) AS varchar(8)),
 CAST(x.single_n AS varchar(20)),
 CASE WHEN x.opt_cfg = 1 THEN 'single-use ad hoc plans fill the cache; the option is configured 1 and waits for RECONFIGURE'
  ELSE 'single-use ad hoc batches fill the cache, the case the option is meant for' END
FROM (
 SELECT c.opt, c.opt_cfg, p.single_b, p.total_b, p.single_n, t.min_bytes, t.min_pct
 FROM (SELECT CAST(value_in_use AS int) AS opt, CAST(value AS int) AS opt_cfg
  FROM sys.configurations WHERE name = 'optimize for ad hoc workloads') c
 CROSS JOIN (SELECT COALESCE(SUM(CAST(size_in_bytes AS bigint)), 0) AS total_b,
  COALESCE(SUM(CASE WHEN usecounts = 1 AND objtype = 'Adhoc' AND cacheobjtype = 'Compiled Plan'
   THEN CAST(size_in_bytes AS bigint) ELSE 0 END), 0) AS single_b,
  COALESCE(SUM(CASE WHEN usecounts = 1 AND objtype = 'Adhoc' AND cacheobjtype = 'Compiled Plan'
   THEN 1 ELSE 0 END), 0) AS single_n
  FROM sys.dm_exec_cached_plans) p
 CROSS JOIN (SELECT CAST(536870912 AS bigint) AS min_bytes, CAST(25 AS bigint) AS min_pct) t
) x
WHERE x.opt = 0 AND x.single_b >= x.min_bytes AND x.single_b * 100 >= x.min_pct * x.total_b
UNION ALL
SELECT 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: no optimize for ad hoc workloads value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'optimize for ad hoc workloads')""",
        "cols": ["optimize_in_use", "optimize_configured", "single_use_mb",
                 "plan_cache_mb", "single_use_pct", "single_use_plans", "note"],
        "unjudged": {"col": "optimize_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "Treat this as a question for the workload owner, not a setting to flip at once: the plan "
               "cache changes all the time, so read it again at a busy time and on another day before you "
               "act. Microsoft describes optimize for ad hoc workloads for workloads with many single-use "
               "ad hoc batches; it is not a rule for every server. With the option on, SQL Server keeps a "
               "small plan stub the first time an ad hoc batch runs and the full plan only when it runs "
               "again, which can free plan cache memory. The cost: you can no longer see the cached "
               "execution plan of a single-use query (Query Store can help). Agree the change with the "
               "owner, record the current value so it can be set back, then run sp_configure 'optimize "
               "for ad hoc workloads', 1 and RECONFIGURE (an advanced option) in an agreed window. No "
               "restart is needed, and it affects only new plans: plans already cached stay until they "
               "age out or the cache is cleared, so do not clear the plan cache just to see the effect "
               "(every query would compile again). The application owner can also cut single-use ad hoc "
               "batches at the source by parameterizing queries that send literal values. Forced "
               "parameterization is a separate, tested database change that can cause "
               "parameter-sensitive plans. Prepared statements are not counted: a use count of 1 on a "
               "prepared plan does not show the statement ran only once. This check reads "
               "sys.configurations and sys.dm_exec_cached_plans once; it does not read query text or plans.",
    },
    {
        # Backup checksum default (server option 'backup checksum default', default 0): a BACKUP
        # that names neither CHECKSUM nor NO_CHECKSUM may skip page-checksum verification (compressed
        # backups use CHECKSUM by default; trace flag 3023 also turns checksums on and is not read). Listed when 0 in use, or when the
        # configured value differs from the value in use (waits for RECONFIGURE). Singleton: at
        # most one row. Reads sys.configurations only (the reader already does); backup history
        # (S26) shows which real backups used checksums, and an explicit NO_CHECKSUM overrides the
        # option, so this row is a server default, not proof about any backup. Fail closed: no
        # sys.configurations row gives an 'unknown' row, stored as a check error (not judged).
        # https://learn.microsoft.com/sql/database-engine/configure-windows/backup-checksum-default
        # https://learn.microsoft.com/sql/t-sql/statements/backup-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/backup-restore/enable-or-disable-backup-checksums-during-backup-or-restore-sql-server
        "id": "S55", "title": "Backup checksum default off, or waiting for RECONFIGURE",
        "area": "Recoverability",
        "sql": """SELECT CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)),
 CASE WHEN c.in_use = 0 AND c.cfg = 0
   THEN 'off: a backup that does not say WITH CHECKSUM may skip page-checksum verification (compressed backups use CHECKSUM by default; trace flag 3023 is not checked)'
  WHEN c.in_use = 0 THEN 'off now; configured on, takes effect at RECONFIGURE'
  ELSE 'on now; configured off, the default turns off at the next RECONFIGURE' END
FROM (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg
 FROM sys.configurations WHERE name = 'backup checksum default') c
WHERE c.in_use = 0 OR c.cfg <> c.in_use
UNION ALL
SELECT 'unknown', 'unknown', 'unknown: no backup checksum default value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'backup checksum default')""",
        "cols": ["bc_in_use", "bc_configured", "note"],
        # bc_in_use is '0' or '1' on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "bc_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "Ask the backup owner first: a job that explicitly says WITH CHECKSUM already uses "
               "checksums. This server default affects only backups that say neither CHECKSUM nor "
               "NO_CHECKSUM, including tools that do not expose those options, such as log shipping "
               "or maintenance plans (Microsoft names them). Microsoft says checksums can affect "
               "workload and backup throughput, so agree a test with the owner. If a backup finds a bad "
               "page, it stops with error 3043 under the default STOP_ON_ERROR, so decide who reacts to "
               "a failed backup before the change. To turn the default on, record the current value, "
               "then in an agreed window run sp_configure 'backup checksum default', 1; RECONFIGURE; "
               "(Microsoft: it takes effect immediately; set the recorded value back if backups cause "
               "trouble). A backup that says NO_CHECKSUM still overrides it. To see which backups "
               "already used checksums, read has_backup_checksums in msdb.dbo.backupset (S26 does this "
               "for the last full backup). A backup checksum does not replace a restore test or "
               "DBCC CHECKDB. A configured value that differs from the value in use waits for "
               "RECONFIGURE. This check reads sys.configurations only: it does not read how backups "
               "are taken or whether any backup used CHECKSUM.",
    },
    {
        # Risky legacy engine settings: priority boost, lightweight pooling (fiber mode), max worker
        # threads and the CPU / I/O affinity masks (including the affinity64 masks). All default to 0.
        # One row per option whose value in use is not 0, or whose configured value differs from
        # the value in use (is_dynamic says whether it waits for RECONFIGURE or a service restart).
        # concern is per row: medium for priority boost and lightweight pooling (Microsoft warns of
        # stability problems), low for the others (specialized settings Microsoft says are rarely
        # needed). Reads sys.configurations only (the reader already does; no new grant). It does not
        # read schedulers or process affinity set by ALTER SERVER CONFIGURATION. Fail closed: when
        # any of the five core options has no sys.configurations row, an 'unknown' row is stored as
        # a check error (not judged). The affinity64 rows are optional.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-priority-boost-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/lightweight-pooling-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-max-worker-threads-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/affinity-mask-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/affinity-input-output-mask-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/affinity64-mask-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/affinity64-input-output-mask-server-configuration-option
        "id": "S56", "title": "Risky legacy engine settings (priority boost, fiber mode, worker threads, affinity)",
        "area": "Configuration",
        "sql": """SELECT c.opt, CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)), '0',
 CASE WHEN c.opt IN ('priority boost', 'lightweight pooling') THEN 'medium' ELSE 'low' END,
 CASE WHEN c.cfg = c.in_use THEN 'none'
  WHEN c.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.in_use = 0 THEN 'default 0 in use; the configured value is not in use yet'
  WHEN c.opt = 'priority boost' THEN 'on: Microsoft says it can interfere with smooth server functioning and is deprecated'
  WHEN c.opt = 'lightweight pooling' THEN 'on (fiber mode): Microsoft recommends avoiding it in any version (stability and compatibility issues)'
  WHEN c.opt = 'max worker threads' THEN 'fixed worker thread limit; the default 0 lets SQL Server size it at startup'
  WHEN c.opt IN ('affinity mask', 'affinity64 mask') THEN 'CPU affinity set; Microsoft says the default affinity is best in most cases'
  ELSE 'I/O affinity set; Microsoft says the default affinity is best in most cases' END
FROM (SELECT CAST(name AS nvarchar(35)) AS opt, CAST(value_in_use AS int) AS in_use,
  CAST(value AS int) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations
 WHERE name IN ('priority boost', 'lightweight pooling', 'max worker threads', 'affinity mask',
  'affinity I/O mask', 'affinity64 mask', 'affinity64 I/O mask')) c
WHERE c.in_use <> 0 OR c.cfg <> c.in_use
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', '0', 'unknown', 'unknown',
 'unknown: priority boost, lightweight pooling, max worker threads, affinity mask or affinity I/O mask has no sys.configurations row'
WHERE (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name IN ('priority boost', 'lightweight pooling',
 'max worker threads', 'affinity mask', 'affinity I/O mask')) < 5
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "medium",
        "fix": "Ask the server owner why each listed option was set before changing anything: some are "
               "set on purpose, for example on Microsoft Support advice or to share a host's CPUs with "
               "other instances. The concern column ranks each row. Microsoft says priority boost can "
               "interfere with smooth server functioning, should be used only in exceptional cases, and "
               "is deprecated. Microsoft recommends avoiding lightweight pooling (fiber mode) in any "
               "version because of known stability and compatibility issues; features such as "
               "hierarchyid, replication and Policy-Based Management do not work properly in fiber mode. "
               "For max worker threads Microsoft says the default 0 is best for most systems; a fixed "
               "value that is too low can leave requests waiting for a worker (THREADPOOL waits), so "
               "test any change against the real workload. Microsoft says the default affinity is best "
               "in most cases and calls affinity a specialized setting; affinity mask is deprecated in "
               "favor of ALTER SERVER CONFIGURATION SET PROCESS AFFINITY, and the same CPU must never be "
               "set in both affinity mask and affinity I/O mask. To change an option, record the current "
               "value and value in use first so it can be set back, then in an agreed window run "
               "sp_configure '<option>', <value>; RECONFIGURE; (advanced options). Change one option at "
               "a time. The pending column says whether a configured value waits for RECONFIGURE or, "
               "for a static option, for a service restart, so plan the restart with the owner. This "
               "check reads sys.configurations only: it does not read the schedulers, process affinity "
               "set by ALTER SERVER CONFIGURATION, or the workload.",
    },
    {
        # More surface-area options (S34 covers xp_cmdshell, Ole Automation, Ad Hoc Distributed
        # Queries, clr enabled and remote admin connections; S57 never repeats them):
        # 'external scripts enabled' (R/Python/other languages via sp_execute_external_script),
        # 'Database Mail XPs' (the server can send mail), 'remote access' (deprecated remote stored
        # procedure calls between instances; default 1) and 'polybase enabled' (external data).
        # One row per option on in use or configured on, with the value in use, the configured value,
        # the default and whether a change waits for RECONFIGURE or a restart. concern is per row:
        # medium for external scripts, low for the rest. Each may be intended, so the note and Fix
        # are conditional. Reads sys.configurations only (no new grant). Fail closed: when
        # 'Database Mail XPs' or 'remote access' has no row, an 'unknown' row is stored as a check
        # error (not judged). 'external scripts enabled' (2016+) and 'polybase enabled' (2019+)
        # are optional: no row means this version has no such option.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/external-scripts-enabled-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/database-mail-xps-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-remote-access-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/polybase/polybase-installation
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        "id": "S57", "title": "More surface-area options on (external scripts, Database Mail, remote access, PolyBase)",
        "area": "Security",
        "sql": """SELECT c.opt, CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)),
 CASE WHEN c.opt = 'remote access' THEN '1' ELSE '0' END,
 CASE WHEN c.opt = 'external scripts enabled' THEN 'medium' ELSE 'low' END,
 CASE WHEN c.cfg = c.in_use THEN 'none'
  WHEN c.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.in_use = 0 THEN 'off in use; configured on, not in use yet'
  WHEN c.opt = 'external scripts enabled' THEN 'on: callers with permission can run R, Python or other language scripts from T-SQL (sp_execute_external_script) when Machine Learning Services or Language Extensions is installed'
  WHEN c.opt = 'Database Mail XPs' THEN 'on: Database Mail can send mail from this server; Agent alerts and job notifications often use it'
  WHEN c.opt = 'remote access' THEN 'on (the default 1): deprecated remote stored procedure calls between SQL Server instances are allowed; linked servers and log shipping status reports can need it'
  ELSE 'on: PolyBase can query external data sources from T-SQL' END
FROM (SELECT CAST(name AS nvarchar(35)) AS opt, CAST(value_in_use AS int) AS in_use,
  CAST(value AS int) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations
 WHERE name IN ('external scripts enabled', 'Database Mail XPs', 'remote access', 'polybase enabled')) c
WHERE c.in_use <> 0 OR c.cfg <> 0
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: Database Mail XPs or remote access has no sys.configurations row'
WHERE (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name IN ('Database Mail XPs', 'remote access')) < 2
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "Each listed option may be on by design, so do not turn one off before you know who uses it. "
               "The concern column ranks each row. For external scripts enabled, find who calls "
               "sp_execute_external_script and which logins hold EXECUTE ANY EXTERNAL SCRIPT; if no one "
               "needs R, Python or other language scripts in the engine, plan to turn it off. For "
               "Database Mail XPs, check the Database Mail profiles and accounts in msdb and the SQL "
               "Agent mail profile first: Agent alerts, operators and job notifications often need it, "
               "and turning it off silences them. For remote access, Microsoft says it is deprecated and "
               "will be removed in a future version, and that it affects servers added with "
               "sp_addlinkedserver as well as sp_addserver: leave it on while linked servers, log "
               "shipping status reports or the LSAlert job use it. Turning it off needs owner review, "
               "a workload test and a service restart; plan any move away from remote stored procedure "
               "calls as separate application work. "
               "For polybase enabled, list the external data sources and tables in each database "
               "(sys.external_data_sources, sys.external_tables) and ask their owners. To change an "
               "option, record the current value and value in use first so it can be set back, then in "
               "an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (Database Mail XPs "
               "is an advanced option). Change one option at a time. The pending column says whether a "
               "configured value waits for RECONFIGURE or, for a static option such as remote access, "
               "for a service restart, so plan the restart with the owner. This check reads "
               "sys.configurations only: it does not read who calls these features, the mail "
               "configuration, linked servers or external data sources.",
    },
    {
        # Server default fill factor: the 'fill factor (%)' option sets how full SQL Server fills
        # each leaf page when an index is created without its own FILLFACTOR (a rebuild without
        # FILLFACTOR keeps the index's stored sys.indexes.fill_factor). The
        # default 0 and 100 are the same in all respects (full pages; Microsoft Learn). At most one
        # row: when the value in use or the configured value is not 0 or 100 (a 0 <-> 100 swap
        # changes nothing, so it is not listed). The option is static (is_dynamic = 0): Microsoft
        # says the server must be restarted before a new value takes effect, so the pending column
        # reads is_dynamic and says what the configured value waits for. Reads sys.configurations
        # only (the reader already does; no new grant). It does not read per-index fill factors
        # (sys.indexes.fill_factor), page splits or page density. Fail closed: no sys.configurations
        # row gives an 'unknown' row, stored as a check error (not judged).
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-fill-factor-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/indexes/specify-fill-factor-for-an-index
        "id": "S58", "title": "Server default fill factor below 100, or a change waiting for a restart",
        "area": "Configuration",
        "sql": """SELECT CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)), '0',
 CASE WHEN c.cfg = c.in_use THEN 'none'
  WHEN c.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.in_use IN (0, 100)
   THEN 'full pages (0 or 100) in use; the configured lower default is not in use yet'
  WHEN c.cfg IN (0, 100)
   THEN 'below 100 in use; configured back to full pages (0 or 100), not in use yet'
  ELSE 'below 100 in use: a new index created without its own FILLFACTOR leaves free space on each leaf page, so it can need more pages, reads and memory' END
FROM (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg,
  CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'fill factor (%)') c
WHERE c.in_use NOT IN (0, 100) OR c.cfg NOT IN (0, 100)
UNION ALL
SELECT 'unknown', 'unknown', '0', 'unknown', 'unknown: no fill factor (%) value in sys.configurations'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'fill factor (%)')""",
        "cols": ["ff_in_use", "ff_configured", "default_value", "pending", "note"],
        # ff_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "ff_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "Ask the server owner why the server default was set before changing it: some teams set "
               "a lower default on purpose to leave room for inserts and reduce page splits. Per-index "
               "FILLFACTOR (CREATE INDEX or ALTER INDEX ... REBUILD WITH (FILLFACTOR = n)) is the usual "
               "tool, because it leaves free space only where an index needs it. Microsoft calls this an "
               "advanced option to be changed only by an experienced database professional. The server "
               "default applies when an index is created without its own FILLFACTOR; a rebuild that "
               "does not name FILLFACTOR keeps the index's stored fill factor, so changing the default "
               "neither rewrites existing pages nor changes existing indexes. Before a change, read "
               "sys.indexes.fill_factor in each database and give an explicit FILLFACTOR to the indexes "
               "that need free space. To change it, record the current value and value in use first so "
               "it can be set back, then in an agreed window run sp_configure 'fill factor', 100; "
               "RECONFIGURE; (advanced option; 0 and 100 are the same). Microsoft says the server must "
               "be restarted before the new value takes effect, so plan the restart with the owner. "
               "Changing an existing index's fill factor needs an explicit ALTER INDEX ... REBUILD WITH "
               "(FILLFACTOR = n): that is separate, owner-approved maintenance that uses log and disk "
               "space and can block. The pending column says whether a configured "
               "value waits for a restart. This check reads sys.configurations only: it does not read "
               "per-index fill factors, page splits or page density.",
    },
    {
        # Delayed durability and legacy automatic checkpoints, per user database (database_id > 4,
        # so master, tempdb, model and msdb are skipped; database snapshots are skipped too, as they
        # carry their source's settings). From sys.databases only (the reader already reads it; no
        # new grant):
        #   delayed_durability 2 = FORCED: single-database commits are delayed durable (concern
        #     medium); cross-database, distributed and change-tracked transactions stay fully durable;
        #   delayed_durability 1 = ALLOWED: a transaction that asks for it is delayed durable
        #     (concern low); 0 = DISABLED, the default, is not listed;
        #   target_recovery_time_in_seconds 0: automatic checkpoints set by the server 'recovery
        #     interval' option (concern low). Indirect checkpoints (60 s) are the default for new
        #     databases since SQL Server 2016; databases created on older versions keep 0.
        # Microsoft: delayed durable commits not yet flushed are lost on a crash or on any
        # shutdown/restart, AG/mirroring secondaries get no durability guarantee for them, and log
        # backups and log shipping carry only hardened transactions. Only ONLINE databases are
        # judged (sys.databases values can be NULL otherwise; S41 lists every database that is not
        # ONLINE). Fail closed: an ONLINE user database whose value is NULL or not documented, or
        # databases with files in sys.master_files but no visible sys.databases row, give an
        # 'unknown' row (stored as a check error). One severity per check, so the low rows are
        # under a medium check; the concern column ranks each row.
        # https://learn.microsoft.com/sql/relational-databases/logs/control-transaction-durability
        # https://learn.microsoft.com/sql/relational-databases/logs/database-checkpoints-sql-server
        # https://learn.microsoft.com/sql/relational-databases/logs/change-the-target-recovery-time-of-a-database-sql-server
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        "id": "S59", "title": "Delayed durability forced or allowed, or legacy automatic checkpoints, in user databases",
        "area": "Recoverability",
        "sql": """SELECT d.name, 'delayed durability',
 CASE WHEN d.delayed_durability = 2 THEN 'FORCED' ELSE 'ALLOWED' END,
 CASE WHEN d.delayed_durability = 2 THEN 'medium' ELSE 'low' END,
 CASE WHEN d.delayed_durability = 2
   THEN 'FORCED: single-database commits are delayed durable (cross-database, distributed and change-tracked ones stay fully durable), so recent commits can be lost on a crash, restart or failover'
  ELSE 'ALLOWED: a transaction that asks for delayed durability can be lost on a crash, restart or failover after its commit; other commits stay fully durable' END
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.delayed_durability IN (1, 2)
UNION ALL
SELECT d.name, 'target recovery time', '0', 'low',
 'legacy automatic checkpoints (paced by the server recovery interval option); indirect checkpoints with 60 seconds are the default for databases created on SQL Server 2016 and later'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.target_recovery_time_in_seconds = 0
UNION ALL
SELECT d.name, '(sys.databases)', 'unknown', 'unknown',
 CASE WHEN d.is_auto_close_on = 1
   AND (d.delayed_durability IS NULL OR d.target_recovery_time_in_seconds IS NULL)
  THEN 'NULL settings with AUTO_CLOSE ON: consistent with a database closed by AUTO_CLOSE; closure itself not measured; delayed durability or target recovery time unknown'
  ELSE 'unknown: delayed durability or target recovery time is NULL or undocumented; cause not established' END
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND (d.delayed_durability IS NULL OR d.delayed_durability NOT IN (0, 1, 2)
  OR d.target_recovery_time_in_seconds IS NULL OR d.target_recovery_time_in_seconds < 0)
UNION ALL
SELECT '(not visible to this login)', '(sys.databases)', 'unknown', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; settings unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1, 2""",
        "cols": ["database", "setting", "value", "concern", "note"],
        # concern is 'medium' or 'low' on every real row, so 'unknown' there can only be a sentinel.
        "unjudged": {"col": "concern", "value": "unknown", "details": True,
                     "error": "not judged: database settings are NULL or invalid, or database coverage is incomplete; "
                              "AUTO_CLOSE can leave closed databases with NULL settings; login permissions are not "
                              "diagnosed. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "medium",
        "fix": "Change nothing until each listed database's owner says whether the setting is intended: delayed "
               "durability and a fixed checkpoint mode can be deliberate choices for throughput. The concern "
               "column ranks each row. For DELAYED_DURABILITY = FORCED, Microsoft says commits return before "
               "their log records are written to disk, except cross-database and distributed transactions and "
               "writes to change-tracked tables, which stay fully durable; committed transactions not yet "
               "flushed are lost on a crash and also on a planned shutdown or restart; availability group and "
               "mirroring secondaries get no durability guarantee for them, and log backups and log shipping "
               "carry only transactions already written to disk. Ask the owner how much recent work the "
               "application can lose. If it can lose none, record the current value so it can be set back, test "
               "the workload with full durability (every commit then waits for its log write, so a write-heavy "
               "workload can slow down), then in an agreed window run ALTER DATABASE <name> SET "
               "DELAYED_DURABILITY = DISABLED. If the owner accepts that loss window and keeps delayed "
               "durability, schedule sys.sp_flush_log in each listed database: it hardens the commits made "
               "before the call, but later commits stay exposed until the next flush, and under FORCED a COMMIT "
               "that asks for full durability is still delayed. For ALLOWED, only transactions that ask for it "
               "(COMMIT ... WITH (DELAYED_DURABILITY = ON) or a natively compiled atomic block) are delayed "
               "durable: find that code with the owner before any change, because DISABLED makes those commits "
               "fully durable and slower. For target recovery time 0, Microsoft says indirect checkpoints with "
               "a 60-second target are the default for databases created on SQL Server 2016 and later, so a "
               "database upgraded or attached from an older version can still use automatic checkpoints paced "
               "by the server recovery interval option. Microsoft also says an online transactional workload "
               "can see performance degradation with indirect checkpoints, because the background writer can "
               "add write load. So record the current value, test with the owner, and only then, in an agreed "
               "window, run ALTER DATABASE <name> SET TARGET_RECOVERY_TIME = 60 SECONDS; it takes effect at "
               "once without a restart; watch write I/O afterwards and set it back if it hurts. Databases that "
               "are not ONLINE are not judged here (S41 lists them). This check reads sys.databases and "
               "sys.master_files only: it does not read which transactions use delayed durability, the recovery "
               "interval option, or actual recovery times.",
    },
    {
        # S60: forced parameterization and row versioning (snapshot isolation, read committed
        # snapshot) in user databases. Read-only; sys.databases (and sys.master_files for the
        # hidden-database sentinel), which the reader already reads, so no new grant.
        #   is_parameterization_forced 1: PARAMETERIZATION FORCED (default SIMPLE).
        #   snapshot_isolation_state 1 ON, 2 PENDING_OFF (IN_TRANSITION_TO_OFF), 3 PENDING_ON
        #     (IN_TRANSITION_TO_ON); 0 OFF is the default and not listed.
        #   is_read_committed_snapshot_on 1: READ_COMMITTED_SNAPSHOT ON (default OFF).
        # Row versions live in the tempdb version store, or in the database's own persistent
        # version store when accelerated database recovery (ADR) is on. All three settings are
        # often deliberate, so every row is low and the wording is conditional. Only ONLINE user
        # databases are judged (S41 lists the rest). Fail closed: an ONLINE user database with a
        # NULL or undocumented value, or databases with files in sys.master_files but no visible
        # sys.databases row, give an 'unknown' row (stored as a check error).
        # https://learn.microsoft.com/sql/relational-databases/query-processing-architecture-guide#forced-parameterization
        # https://learn.microsoft.com/sql/relational-databases/sql-server-transaction-locking-and-row-versioning-guide
        # https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        "id": "S60", "title": "Forced parameterization or row versioning (snapshot isolation, read committed snapshot) in user databases",
        "area": "Performance",
        "sql": """SELECT d.name, 'parameterization', 'FORCED',
 'FORCED: eligible literals in ad hoc queries become parameters (Microsoft lists exceptions), so queries that differ only in values can share one plan that may suit some values badly; may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_parameterization_forced = 1
UNION ALL
SELECT d.name, 'allow snapshot isolation',
 CASE d.snapshot_isolation_state WHEN 1 THEN 'ON' WHEN 2 THEN 'PENDING_OFF' ELSE 'PENDING_ON' END,
 CASE d.snapshot_isolation_state
  WHEN 1 THEN 'ON: transactions may use SNAPSHOT isolation, and changes keep row versions in the version store (tempdb, or this database when ADR is on); may be deliberate'
  WHEN 2 THEN 'PENDING_OFF: being turned off; it waits for the transactions that were active when it was set to finish'
  ELSE 'PENDING_ON: being turned on; it waits for the transactions that were changing data when it was set to finish, and SNAPSHOT transactions cannot use this database until it is ON' END
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.snapshot_isolation_state IN (1, 2, 3)
UNION ALL
SELECT d.name, 'read committed snapshot', 'ON',
 'ON: READ COMMITTED reads use row versions instead of shared locks, so readers and writers block each other less, and changes keep row versions in the version store (tempdb, or this database when ADR is on); may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_read_committed_snapshot_on = 1
UNION ALL
SELECT '(not readable)', '(sys.databases)', 'unknown',
 CONCAT(COUNT(*), ' ONLINE user database(s) have no readable or documented parameterization, snapshot isolation or read committed snapshot value (for example closed by AUTO_CLOSE)')
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND (d.is_parameterization_forced IS NULL OR d.is_parameterization_forced NOT IN (0, 1)
  OR d.snapshot_isolation_state IS NULL OR d.snapshot_isolation_state NOT IN (0, 1, 2, 3)
  OR d.is_read_committed_snapshot_on IS NULL OR d.is_read_committed_snapshot_on NOT IN (0, 1))
HAVING COUNT(*) > 0
UNION ALL
SELECT '(not visible to this login)', '(sys.databases)', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; settings unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1, 2""",
        "cols": ["database", "setting", "value", "note"],
        # value is FORCED, ON, PENDING_ON or PENDING_OFF on every real row, so 'unknown' there
        # can only be a sentinel.
        "unjudged": {"col": "value", "value": "unknown",
                     "error": "not judged: database settings are NULL or invalid, or database coverage is incomplete; "
                              "AUTO_CLOSE can leave closed databases with NULL settings; login permissions are not "
                              "diagnosed. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "low",
        "fix": "Change nothing until each listed database's owner says whether the setting is intended: all three "
               "are often deliberate, and this check only makes them visible. Never turn a listed setting off as "
               "routine cleanup. For PARAMETERIZATION FORCED, Microsoft says it can cut compilations for "
               "workloads with many similar ad hoc queries, but because eligible literals become parameters the optimizer "
               "can choose plans that suit some values badly and is less likely to use indexed views or indexes on "
               "computed columns. If the owner suspects bad plans, compare plans and timings for the affected "
               "queries first; a TEMPLATE plan guide with the PARAMETERIZATION SIMPLE hint can change one query "
               "form without changing the database. Changing the database option changes parameterization for "
               "eligible statements across the database (Microsoft lists exceptions), "
               "and Microsoft says setting it flushes that database's cached plans, so record the current value, "
               "test with the owner, and change it only in an agreed window. For ALLOW_SNAPSHOT_ISOLATION and READ_COMMITTED_SNAPSHOT, "
               "Microsoft says changes keep row versions in the version store: in tempdb, or in the database itself "
               "when accelerated database recovery (ADR) is on. Watch that space: size tempdb (or the database) for "
               "it, and look for long-running transactions, which keep old versions from being cleaned up. Turning "
               "ALLOW_SNAPSHOT_ISOLATION off makes transactions that ask for SNAPSHOT isolation fail. Turning "
               "READ_COMMITTED_SNAPSHOT off makes READ COMMITTED reads take shared locks again, so readers and "
               "writers can block each other, and code written for versioned reads may behave differently; Microsoft "
               "also says the ALTER DATABASE that changes it must be the only connection in the database. So treat "
               "either change as a tested application change with the owner, never a quick fix. A PENDING row is "
               "a change still in progress: check it again later before acting. Databases that are not ONLINE are "
               "not judged here (S41 lists them). This check reads sys.databases and sys.master_files only: it does "
               "not read which sessions use these isolation levels, plan quality, or version store size.",
    },
    {
        # S61: change data capture and replication markers in user databases (low, informational).
        # Read-only; sys.databases (and sys.master_files for the hidden-database sentinel), which
        # the reader already reads, so no new grant.
        #   is_cdc_enabled 1: change data capture is on. The log truncation point does not advance
        #     until the capture process (CDC capture job, or the Log Reader Agent when transactional
        #     replication also runs) has read the changes marked for capture (log_reuse_wait
        #     REPLICATION), even in SIMPLE recovery. Enabling only the database creates no capture job.
        #   is_published 1: transactional or snapshot publication database.
        #   is_merge_published 1: merge publication database.
        #   is_distributor 1: the distribution database of a replication topology.
        #   is_subscribed is not read: Learn says the column is not used and always returns 0.
        # log_reuse_wait_desc is the reason recorded at the last checkpoint, shown as a detail.
        # Every row is low and the wording is conditional: these features are usually deliberate.
        # Only ONLINE user databases are judged (S41 lists the rest). Fail closed: an ONLINE user
        # database with a NULL or undocumented flag, or databases with files in sys.master_files
        # but no visible sys.databases row, give an 'unknown' row (stored as a check error).
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/track-changes/about-change-data-capture-sql-server
        # https://learn.microsoft.com/sql/relational-databases/logs/the-transaction-log-sql-server
        # https://learn.microsoft.com/troubleshoot/sql/database-engine/replication/monitor-long-running-transactions-and-log-growth
        # https://learn.microsoft.com/sql/relational-databases/track-changes/change-data-capture-and-other-sql-server-features
        # https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sys-sp-cdc-help-jobs-transact-sql
        "id": "S61", "title": "Change data capture or replication (publication, merge publication, distribution) in user databases",
        "area": "Configuration",
        "sql": """SELECT d.name, 'change data capture', COALESCE(d.log_reuse_wait_desc, '(not recorded)'),
 'CDC on: the log truncation point does not advance until the capture process has read the changes marked for capture (the CDC capture job, or the Log Reader Agent when transactional replication also runs), so if that process stops, the log can keep growing; may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_cdc_enabled = 1
UNION ALL
SELECT d.name, 'publication', COALESCE(d.log_reuse_wait_desc, '(not recorded)'),
 'transactional or snapshot publication: for transactional publications, log records marked for replication stay in the log until the Log Reader Agent has read them, so if it stops the log can keep growing; may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_published = 1
UNION ALL
SELECT d.name, 'merge publication', COALESCE(d.log_reuse_wait_desc, '(not recorded)'),
 'merge publication: changes are tracked in this database for merge agents; listed so the replication topology is visible; may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_merge_published = 1
UNION ALL
SELECT d.name, 'distribution database', COALESCE(d.log_reuse_wait_desc, '(not recorded)'),
 'distribution database: it stores replicated commands until distribution cleanup removes them, so it can keep growing if agents or cleanup jobs stop; may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_distributor = 1
UNION ALL
SELECT '(not readable)', 'unknown', '(sys.databases)',
 CONCAT(COUNT(*), ' ONLINE user database(s) have no readable or documented change data capture, publication, merge publication or distributor flag (for example closed by AUTO_CLOSE)')
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND (d.is_cdc_enabled IS NULL OR d.is_cdc_enabled NOT IN (0, 1)
  OR d.is_published IS NULL OR d.is_published NOT IN (0, 1)
  OR d.is_merge_published IS NULL OR d.is_merge_published NOT IN (0, 1)
  OR d.is_distributor IS NULL OR d.is_distributor NOT IN (0, 1))
HAVING COUNT(*) > 0
UNION ALL
SELECT '(not visible to this login)', 'unknown', '(sys.databases)',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; flags unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1, 2""",
        "cols": ["database", "feature", "log_reuse_wait", "note"],
        # feature is one of four fixed labels on every real row, so 'unknown' there can only be a
        # sentinel.
        "unjudged": {"col": "feature", "value": "unknown",
                     "error": "not judged: database settings are NULL or invalid, or database coverage is incomplete; "
                              "AUTO_CLOSE can leave closed databases with NULL settings; login permissions are not "
                              "diagnosed. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "low",
        "fix": "Change nothing until each listed database's owner confirms the feature is intended: change data "
               "capture and replication are usually deliberate, and this check only makes them visible. Never "
               "disable change data capture or remove replication as routine cleanup: disabling CDC drops its "
               "change tables and the change data in them, and removing replication breaks the subscribers that "
               "depend on it. For a change data capture database, Microsoft says the log truncation point does "
               "not advance until the capture process has read the changes marked for capture, even in SIMPLE "
               "recovery. If tables are enabled for capture, confirm the applicable capture process is running: "
               "the CDC capture job under SQL Server Agent, or the Log Reader Agent when transactional "
               "replication supplies capture (then there is no separate capture job); database-level CDC "
               "enablement alone need not create a capture job. sys.sp_cdc_help_jobs, run in that database by a "
               "db_owner member, lists the CDC job configuration only, not whether a job is running: check the "
               "Agent job history for that. For a transactional publication, confirm the Log Reader Agent is running (Replication "
               "Monitor). For a distribution database, confirm the distribution agents and the distribution "
               "cleanup job are running and watch its size. The log_reuse_wait column is the reason recorded at "
               "the last checkpoint, not current pressure: a short REPLICATION wait is normal while the capture "
               "process or Log Reader Agent catches up. If REPLICATION stays and the log keeps growing, have the DBA "
               "find why the job stopped and restart it with the owner (D10 also shows log space held in each "
               "database). Never mark transactions as already replicated (sp_repldone) or switch the recovery "
               "model just to free log space: that can lose changes the capture process or subscribers still need. "
               "Databases that are not ONLINE are not judged here (S41 lists them). This check reads "
               "sys.databases and sys.master_files only: it does not read job status, agent history, latency "
               "or log size, and it does not list subscriber databases (sys.databases.is_subscribed is not used "
               "and always returns 0).",
    },
    {
        # S62: asynchronous statistics update (AUTO_UPDATE_STATISTICS_ASYNC) in user databases.
        # Read-only; sys.databases (and sys.master_files for the hidden-database sentinel), which
        # the reader already reads, so no new grant.
        #   is_auto_update_stats_async_on 1: AUTO_UPDATE_STATISTICS_ASYNC ON (default OFF). It has
        #     no effect unless is_auto_update_stats_on is 1, so that case gets its own value.
        # Often deliberate, so every row is low and the wording is conditional. Only ONLINE user
        # databases are judged (S41 lists the rest). Fail closed: an ONLINE user database with a
        # NULL or undocumented value, or databases with files in sys.master_files but no visible
        # sys.databases row, give an 'unknown' row (stored as a check error).
        # https://learn.microsoft.com/sql/relational-databases/statistics/statistics
        # https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        "id": "S62", "title": "Asynchronous statistics update (AUTO_UPDATE_STATISTICS_ASYNC) on in user databases",
        "area": "Configuration",
        "sql": """SELECT d.name,
 CASE WHEN d.is_auto_update_stats_on = 1 THEN 'ON' ELSE 'ON (no effect)' END,
 CASE WHEN d.is_auto_update_stats_on = 1
  THEN 'ON: queries can compile with out-of-date statistics while a background request updates them, so a plan may suit the data badly until then; may be deliberate for more predictable response times'
  ELSE 'ON (no effect): AUTO_UPDATE_STATISTICS is OFF, so this option does nothing until that is on (D12 lists AUTO_UPDATE_STATISTICS OFF)' END
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_auto_update_stats_async_on = 1
UNION ALL
SELECT '(not readable)', 'unknown',
 CONCAT(COUNT(*), ' ONLINE user database(s) have no readable or documented statistics update value (for example closed by AUTO_CLOSE)')
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND (d.is_auto_update_stats_async_on IS NULL OR d.is_auto_update_stats_async_on NOT IN (0, 1)
  OR d.is_auto_update_stats_on IS NULL OR d.is_auto_update_stats_on NOT IN (0, 1))
HAVING COUNT(*) > 0
UNION ALL
SELECT '(not visible to this login)', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; settings unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1""",
        "cols": ["database", "value", "note"],
        # value is ON or 'ON (no effect)' on every real row, so 'unknown' there can only be a
        # sentinel.
        "unjudged": {"col": "value", "value": "unknown",
                     "error": "not judged: database settings are NULL or invalid, or database coverage is incomplete; "
                              "AUTO_CLOSE can leave closed databases with NULL settings; login permissions are not "
                              "diagnosed. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "low",
        "fix": "Change nothing until each listed database's owner says whether the setting is intended: it is "
               "often deliberate, and this check only makes it visible. Never turn it off as routine cleanup. "
               "Microsoft says that with AUTO_UPDATE_STATISTICS_ASYNC, queries compile with the existing "
               "statistics even when they are out of date, and the update follows soon after; it can give more "
               "predictable response times. Microsoft suggests synchronous updates around operations that change "
               "much of the data (a truncate or a large bulk update) unless statistics are updated by hand "
               "afterwards, so if the owner suspects bad plans, update statistics after large data changes "
               "before changing the option. Microsoft also says to set it OFF before putting a database in "
               "SINGLE_USER mode, because its background request holds a connection to the database. On SQL "
               "Server 2022 and later, the ASYNC_STATS_UPDATE_WAIT_AT_LOW_PRIORITY database scoped configuration "
               "can reduce blocking from the background update. An ON (no effect) row means "
               "AUTO_UPDATE_STATISTICS is OFF, so the option does nothing until that is on (D12 lists it). "
               "Record the current value, test with the owner and change the setting only in an agreed window. "
               "Databases that are not ONLINE are not judged here (S41 lists them). This check reads "
               "sys.databases and sys.master_files only: it does not read statistics or their age.",
    },
    {
        # S63: AUTO_CREATE_STATISTICS OFF or RECURSIVE_TRIGGERS ON in user databases. Read-only;
        # sys.databases (and sys.master_files for the hidden-database sentinel), which the reader
        # already reads, so no new grant. Only non-default values are listed, so a clean server
        # lists nothing:
        #   is_auto_create_stats_on 0: AUTO_CREATE_STATISTICS OFF (default ON; concern medium).
        #     Microsoft: OFF can cause suboptimal query plans and degraded query performance.
        #   is_recursive_triggers_on 1: RECURSIVE_TRIGGERS ON (default OFF; concern low). AFTER
        #     triggers may fire themselves recursively; may be deliberate.
        # One severity per check, so the low rows sit under a medium check; the concern column
        # ranks each row. Only ONLINE user databases are judged (S41 lists the rest). Fail closed:
        # an ONLINE user database with a NULL or undocumented value, or databases with files in
        # sys.master_files but no visible sys.databases row, give an 'unknown' row (stored as a
        # check error).
        # https://learn.microsoft.com/sql/t-sql/statements/alter-database-transact-sql-set-options
        # https://learn.microsoft.com/sql/relational-databases/statistics/statistics
        # https://learn.microsoft.com/sql/relational-databases/triggers/create-nested-triggers
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-databases-transact-sql
        "id": "S63", "title": "AUTO_CREATE_STATISTICS OFF or RECURSIVE_TRIGGERS ON in user databases",
        "area": "Configuration",
        "sql": """SELECT d.name, 'auto create statistics', 'OFF', 'medium',
 'OFF: the optimizer does not create the single-column statistics it would use at compile time, so estimates and query plans can be poor; the default is ON'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_auto_create_stats_on = 0
UNION ALL
SELECT d.name, 'recursive triggers', 'ON', 'low',
 'ON: an AFTER trigger can fire itself again through its own changes while the server nested triggers option allows nesting (up to 32 levels); the default is OFF; may be deliberate'
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND d.is_recursive_triggers_on = 1
UNION ALL
SELECT '(not readable)', '(sys.databases)', 'unknown', 'unknown',
 CONCAT(COUNT(*), ' ONLINE user database(s) have no readable or documented auto create statistics or recursive triggers value (for example closed by AUTO_CLOSE)')
FROM sys.databases d
WHERE d.database_id > 4 AND d.source_database_id IS NULL AND COALESCE(d.state, -1) = 0
 AND (d.is_auto_create_stats_on IS NULL OR d.is_auto_create_stats_on NOT IN (0, 1)
  OR d.is_recursive_triggers_on IS NULL OR d.is_recursive_triggers_on NOT IN (0, 1))
HAVING COUNT(*) > 0
UNION ALL
SELECT '(not visible to this login)', '(sys.databases)', 'unknown', 'unknown',
 CONCAT(COUNT(*), ' database(s) have files in sys.master_files but no sys.databases row this login can see; settings unknown')
FROM (SELECT DISTINCT mf.database_id FROM sys.master_files mf
 WHERE NOT EXISTS (SELECT 1 FROM sys.databases d2 WHERE d2.database_id = mf.database_id)) h
HAVING COUNT(*) > 0
ORDER BY 1, 2""",
        "cols": ["database", "setting", "value", "concern", "note"],
        # concern is 'medium' or 'low' on every real row, so 'unknown' there can only be a sentinel.
        "unjudged": {"col": "concern", "value": "unknown",
                     "error": "not judged: database settings are NULL or invalid, or database coverage is incomplete; "
                              "AUTO_CLOSE can leave closed databases with NULL settings; login permissions are not "
                              "diagnosed. "
                              "If a database is hidden from this login, it needs VIEW ANY DATABASE and VIEW ANY DEFINITION"},
        "severity": "medium",
        "fix": "Change nothing until each listed database's owner says whether the setting is intended; this "
               "check only makes it visible. Record the current value first. AUTO_CREATE_STATISTICS OFF "
               "(medium): Microsoft recommends the default ON for most databases and says OFF can cause "
               "suboptimal query plans and degraded query performance. Some vendors turn it off on purpose "
               "and manage statistics themselves, so ask the owner (and the application vendor) first; if they "
               "agree, test ALTER DATABASE ... SET AUTO_CREATE_STATISTICS ON in an agreed window, and expect "
               "some recompiles as new statistics are created. RECURSIVE_TRIGGERS ON (low): an AFTER trigger "
               "can fire itself again through its own changes, which some designs rely on (for example "
               "hierarchy updates). Never turn it off as routine cleanup: first review each AFTER trigger in "
               "the database with its owner, because turning it off changes what those triggers do. Turning it "
               "off prevents only direct recursion of AFTER triggers; Microsoft says indirect recursion also "
               "needs the server nested triggers option set to 0, which is a separate instance-wide change for "
               "the owner. Databases that are not ONLINE are not judged here (S41 lists them). This check "
               "reads sys.databases and sys.master_files only: it does not read statistics, triggers or the "
               "server nested triggers option.",
    },
    {
        # Server tuning options that are usually left at their documented defaults: 'network packet
        # size (B)' (default 4096), 'query governor cost limit' (0 = off), 'query wait (s)' (-1 = 25
        # times the estimated query cost), 'min memory per query (KB)' (1024), 'index create memory
        # (KB)' (0 = self-configuring) and 'user connections' (0 = the maximum 32,767). One row per
        # option whose value in use differs from that default, or whose configured value differs from
        # the value in use, with the value in use, the configured value, the default and whether a
        # change waits for RECONFIGURE or a service restart (is_dynamic). concern is per row: medium
        # for user connections (at the cap, new connections get an error), low for the rest. These
        # are often set on purpose, so the note and Fix are conditional. S56 (priority boost,
        # lightweight pooling, max worker threads, affinity) and S58 (fill factor) are not repeated.
        # Reads sys.configurations only (the reader already does; no new grant). It does not read
        # the workload, connection counts, memory grant waits or client packet sizes. Fail closed:
        # when any of the six options has no sys.configurations row, an 'unknown' row is stored as a
        # check error (not judged).
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-network-packet-size-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-query-governor-cost-limit-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-query-wait-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-min-memory-per-query-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-index-create-memory-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-user-connections-server-configuration-option
        "id": "S64", "title": "Server tuning options away from their defaults (packet size, query governor, memory, connections)",
        "area": "Configuration",
        "sql": """SELECT c.opt, CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)), CAST(c.def AS varchar(11)),
 CASE WHEN c.opt = 'user connections' THEN 'medium' ELSE 'low' END,
 CASE WHEN c.cfg = c.in_use THEN 'none'
  WHEN c.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.in_use = c.def THEN 'default in use; the configured value is not in use yet'
  WHEN c.opt = 'network packet size (B)' THEN 'packet size differs from the default 4096 bytes; Microsoft says the default is best for most applications, and clients can request their own size'
  WHEN c.opt = 'query governor cost limit' THEN 'query governor on: a query whose estimated cost is above this value is not allowed to run (SET QUERY_GOVERNOR_COST_LIMIT changes it for one connection)'
  WHEN c.opt = 'query wait (s)' THEN 'fixed wait in seconds for query memory instead of the default -1 (25 times the estimated query cost); Microsoft does not recommend changing it'
  WHEN c.opt = 'min memory per query (KB)' THEN 'minimum memory grant differs from the default 1024 KB; Microsoft warns that too high a value, especially on a busy server, can make queries wait for memory'
  WHEN c.opt = 'index create memory (KB)' THEN 'fixed initial memory for index-creation sorts instead of the default 0 (self-configuring); Microsoft says the default usually works'
  ELSE 'connection cap: once this many user connections are open, new connections get an error until one closes; the default 0 allows the maximum 32,767' END
FROM (SELECT CAST(name AS nvarchar(35)) AS opt, CAST(value_in_use AS int) AS in_use,
  CAST(value AS int) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CASE CAST(name AS nvarchar(35)) WHEN 'network packet size (B)' THEN 4096 WHEN 'query wait (s)' THEN -1
   WHEN 'min memory per query (KB)' THEN 1024 ELSE 0 END AS def
 FROM sys.configurations
 WHERE name IN ('network packet size (B)', 'query governor cost limit', 'query wait (s)',
  'min memory per query (KB)', 'index create memory (KB)', 'user connections')) c
WHERE c.in_use <> c.def OR c.cfg <> c.in_use
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: network packet size, query governor cost limit, query wait, min memory per query, index create memory or user connections has no sys.configurations row'
WHERE (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name IN ('network packet size (B)',
 'query governor cost limit', 'query wait (s)', 'min memory per query (KB)', 'index create memory (KB)',
 'user connections')) < 6
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "medium",
        "fix": "These options are usually changed on purpose, so ask the server owner why each listed option "
               "was set before changing anything. The concern column ranks each row. For user connections, "
               "compare the cap with the peak number of user connections the applications open: at the cap, "
               "new connections get an error until one closes, and Microsoft says each allowed connection has "
               "overhead, so do not set it too high either. For query governor cost limit, find out which "
               "workload it guards: it refuses queries by estimated cost, so turning it off lets large queries "
               "run, and raising or lowering it changes which queries are refused. For query wait and min "
               "memory per query, Microsoft does not recommend changing query wait, and warns that a high min "
               "memory per query on a busy server can make queries wait for memory (RESOURCE_SEMAPHORE). For "
               "index create memory, Microsoft says the self-configuring default usually works; a larger value "
               "may suit off-peak index builds. For network packet size, Microsoft says the default is best "
               "for most applications; a larger size can help bulk copy or large data transfers, and "
               "encrypted connections allow at most 16,383 bytes. To change an option, record the current "
               "value and value in use first so it can be set back, test against the real workload, then in "
               "an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (advanced options). "
               "Change one option at a time. The pending column says whether a configured value waits for "
               "RECONFIGURE or, for a static option such as user connections, for a service restart, so plan "
               "the restart with the owner. This check reads sys.configurations only: it does not read the "
               "workload, connection counts, memory grant waits or client packet sizes.",
    },
    {
        # Server option 'blocked process threshold (s)' (advanced, dynamic; 0-86,400 seconds; default
        # 0 = no blocked process reports). One row when the value in use or the configured value is
        # not 0, with the value in use, the configured value, the default and whether a change waits
        # for RECONFIGURE (is_dynamic). concern: medium when the value in use or the configured value
        # is 1-4 seconds (Microsoft's best-practice rule wants 0 or 5 seconds or more; low values can
        # substantially increase the number of reports), low at 5 or more (reports are on, usually on
        # purpose so an Extended Events session, trace or alert can collect them). The note and Fix
        # are conditional. Reads sys.configurations only (the reader already does; no new grant). It
        # does not read Extended Events sessions, traces, alerts or blocking. Fail closed: no option
        # row, or a value outside the documented 0-86,400, gives an 'unknown' row, stored as a check
        # error (not judged). S56, S58 and S64 options are not repeated.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/blocked-process-threshold-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/policy-based-management/increase-or-disable-blocked-process-threshold
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        # https://learn.microsoft.com/sql/relational-databases/event-classes/blocked-process-report-event-class
        "id": "S65", "title": "Blocked process threshold on (under 5 seconds is not recommended), or a change waiting",
        "area": "Configuration",
        "sql": """SELECT CAST(c.in_use AS varchar(11)), CAST(c.cfg AS varchar(11)), '0',
 CASE WHEN c.in_use BETWEEN 1 AND 4 OR c.cfg BETWEEN 1 AND 4 THEN 'medium' ELSE 'low' END,
 CASE WHEN c.cfg = c.in_use THEN 'none'
  WHEN c.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.in_use = 0
   THEN 'off (0) in use; the configured value is not in use yet'
  WHEN c.in_use < 5
   THEN 'on below 5 seconds: blocked process reports for tasks blocked this long; Microsoft recommends 0 (off) or 5 seconds or more, as low values can greatly increase the number of reports'
  ELSE 'on: blocked process reports for tasks blocked at least this long; often set on purpose so an Extended Events session, trace or alert can collect them' END
FROM (SELECT CAST(value_in_use AS int) AS in_use, CAST(value AS int) AS cfg,
  CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'blocked process threshold (s)') c
WHERE (c.in_use <> 0 OR c.cfg <> 0)
 AND c.in_use BETWEEN 0 AND 86400 AND c.cfg BETWEEN 0 AND 86400
UNION ALL
SELECT 'unknown', 'unknown', '0', 'unknown', 'unknown',
 'unknown: no blocked process threshold (s) value in sys.configurations, or a value outside 0-86400'
WHERE NOT EXISTS (SELECT 1 FROM sys.configurations c2 WHERE c2.name = 'blocked process threshold (s)'
 AND CAST(c2.value_in_use AS int) BETWEEN 0 AND 86400 AND CAST(c2.value AS int) BETWEEN 0 AND 86400)""",
        "cols": ["bpt_in_use", "bpt_configured", "default_value", "concern", "pending", "note"],
        # bpt_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "bpt_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "medium",
        "fix": "Ask the server owner why the threshold was set before changing it: blocked process reports "
               "are usually turned on on purpose, so a monitoring tool, an Extended Events session, a trace "
               "or a SQL Agent alert can collect them. Find what collects them first (sys.server_event_sessions "
               "for the blocked_process_report event, active traces, alerts) and agree with its owner. The "
               "concern column ranks each row. Under 5 seconds (medium): Microsoft's best-practice rule says "
               "set it to 0 (off) or 5 seconds or more, because low values can greatly increase the number "
               "of reports when many tasks are blocked; a common choice is the lowest value the monitoring "
               "needs, 5 or more. 5 seconds or more (low): no change is needed if the reports are wanted; set "
               "it to 0 only if the owner confirms nothing uses them, since turning it off stops those reports "
               "and any alert that depends on them. Microsoft says reporting is best effort, not real time. "
               "To change it, record the current value and value in use first so it can be set back, then "
               "in an agreed window run sp_configure 'blocked process threshold', <seconds>; RECONFIGURE; "
               "(advanced option; it takes effect without a restart). The pending column says whether a "
               "configured value waits for RECONFIGURE. This check reads sys.configurations only: it does "
               "not read Extended Events sessions, traces, alerts or current blocking.",
    },
    {
        # Server options 'min server memory (MB)' (advanced, dynamic; default 0, which may show as 8
        # or 16 in value_in_use) and 'cursor threshold' (advanced, dynamic; -1 to 2,147,483,647;
        # default -1 = every keyset built synchronously). One row per option away from its default
        # or with a change waiting, with the value in use, the configured value, the default, max
        # server memory in use and configured (min server memory row only; 'n/a' on the cursor row),
        # and whether a change waits for RECONFIGURE (is_dynamic). concern: medium when the minimum in
        # use or configured is equal to or within 10% of max server memory in use or configured
        # (Microsoft does not recommend setting them the same or near the same: once reached, SQL
        # Server does not free memory below the minimum), low otherwise and for cursor threshold
        # (it affects API server cursors only and may be deliberate). The note and Fix are
        # conditional. Reads sys.configurations only (the reader already does; no new grant). S39
        # (max server memory with locked pages), S56, S58, S64 and S65 options are not repeated.
        # Fail closed: a missing option row, or a value outside its documented range, gives an
        # 'unknown' row, stored as a check error (not judged). It does not read memory use, memory
        # pressure, the virtualization host or cursor workloads.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-memory-server-configuration-options
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-cursor-threshold-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        "id": "S66", "title": "Min server memory set (near max server memory is not recommended), or cursor threshold changed",
        "area": "Configuration",
        "sql": """SELECT 'min server memory (MB)', CAST(mn.iu AS varchar(20)), CAST(mn.cfg AS varchar(20)), '0',
 CAST(mx.iu AS varchar(20)), CAST(mx.cfg AS varchar(20)),
 CASE WHEN (NOT (mn.cfg = 0 AND mn.iu IN (0, 8, 16)) AND mn.iu * 10 >= mx.iu * 9)
   OR (mn.cfg <> 0 AND mn.cfg * 10 >= (CASE WHEN mx.cfg = 0 THEN 2147483647 ELSE mx.cfg END) * 9)
  THEN 'medium' ELSE 'low' END,
 CASE WHEN mn.cfg = mn.iu OR (mn.cfg = 0 AND mn.iu IN (0, 8, 16)) THEN 'none'
  WHEN mn.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN (NOT (mn.cfg = 0 AND mn.iu IN (0, 8, 16)) AND mn.iu * 10 >= mx.iu * 9)
   OR (mn.cfg <> 0 AND mn.cfg * 10 >= (CASE WHEN mx.cfg = 0 THEN 2147483647 ELSE mx.cfg END) * 9)
   THEN 'minimum equal to or within 10% of max server memory (in use or configured): if applied and reached, SQL Server does not free memory below the minimum, so it can give back little memory; Microsoft does not recommend setting them the same or near the same; actual memory pressure is not checked'
  WHEN mn.iu IN (0, 8, 16) AND mn.cfg <> mn.iu
   THEN 'configured value not in use yet; the value in use (0, 8 or 16) is the default or a very small minimum'
  ELSE 'minimum set: SQL Server is not guaranteed to reach it, but once reached it does not free memory below it unless the value is lowered; often set on purpose, for example on a virtual machine or with several instances' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'min server memory (MB)') mn
 JOIN (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg
 FROM sys.configurations WHERE name = 'max server memory (MB)') mx ON 1 = 1
WHERE (mn.cfg <> 0 OR mn.iu NOT IN (0, 8, 16))
 AND mn.iu BETWEEN 0 AND 2147483647 AND mn.cfg BETWEEN 0 AND 2147483647
 AND mx.iu BETWEEN 16 AND 2147483647 AND (mx.cfg = 0 OR mx.cfg BETWEEN 16 AND 2147483647)
UNION ALL
SELECT 'cursor threshold', CAST(ct.iu AS varchar(20)), CAST(ct.cfg AS varchar(20)), '-1', 'n/a', 'n/a', 'low',
 CASE WHEN ct.cfg = ct.iu THEN 'none'
  WHEN ct.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN ct.iu = -1
   THEN 'default -1 in use; the configured value is not in use yet'
  WHEN ct.iu = 0
   THEN 'cursor threshold 0: every API server cursor keyset is built asynchronously; Microsoft says small result sets are better built synchronously'
  ELSE 'API server cursor keysets estimated above this many rows are built asynchronously; Microsoft says not to set it too low, as small result sets are better built synchronously; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'cursor threshold') ct
WHERE (ct.iu <> -1 OR ct.cfg <> -1)
 AND ct.iu BETWEEN -1 AND 2147483647 AND ct.cfg BETWEEN -1 AND 2147483647
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: min server memory (MB), max server memory (MB) or cursor threshold has no sys.configurations row, or a value outside its documented range'
WHERE (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'min server memory (MB)'
  AND CAST(c2.value_in_use AS bigint) BETWEEN 0 AND 2147483647
  AND CAST(c2.value AS bigint) BETWEEN 0 AND 2147483647) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'max server memory (MB)'
  AND CAST(c3.value_in_use AS bigint) BETWEEN 16 AND 2147483647
  AND (CAST(c3.value AS bigint) = 0 OR CAST(c3.value AS bigint) BETWEEN 16 AND 2147483647)) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'cursor threshold'
  AND CAST(c4.value_in_use AS bigint) BETWEEN -1 AND 2147483647
  AND CAST(c4.value AS bigint) BETWEEN -1 AND 2147483647) <> 1
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "max_memory_in_use",
                 "max_memory_configured", "concern", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "medium",
        "fix": "These options are usually set on purpose, so ask the server owner why each listed option was "
               "set before changing anything. The concern column ranks each row. Min server memory equal to or "
               "within 10% of max server memory (medium): Microsoft does not recommend setting the two the "
               "same or near the same, because once SQL Server reaches the minimum it does not free memory "
               "below it unless the value is lowered, so it can give back little memory when the operating "
               "system or other services need it (this check does not measure memory pressure). Agree a lower minimum with the owner, sized from the memory the instance "
               "needs for acceptable performance. On a virtual machine, check with the host owner first: "
               "Microsoft says a minimum there protects the buffer pool from host memory pressure. A minimum "
               "well below the maximum (low) is often deliberate, for example on a virtual machine or with "
               "several instances on one server; no change is needed if the owner confirms it. Cursor "
               "threshold (low) affects API server cursors only (SQL Server does not build Transact-SQL "
               "cursors asynchronously); Microsoft says the default -1 suits small cursor sets and not to set "
               "it too low, because small result sets are better built synchronously. Change it only if the "
               "owner confirms no application depends on the current value. To change an option, record the "
               "current value and value in use first so it can be set back, test against the real workload, "
               "then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (advanced options; "
               "both take effect without a restart). Change one option at a time. The pending column says "
               "whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: "
               "it does not read memory use, memory pressure, the virtualization host or cursor workloads.",
    },
    {
        # Server options 'user options' (dynamic; 0-32,767; default 0 = no default SET options) and
        # 'remote query timeout (s)' (dynamic; 0-2,147,483,647 seconds; default 600; 0 = no time-out).
        # One row per option: user options when the value in use or the configured value is not 0
        # (medium: it changes default SET options for new connections; options_in_use and
        # options_configured decode every documented bit, and 0-32,767 holds only documented bits);
        # remote query timeout when the value in use or the configured value is 0 (low: remote queries
        # and remote procedure calls this server sends never time out, unless a linked server sets its
        # own query timeout). Each row shows the value in use, the configured value, the default and
        # whether a change waits for RECONFIGURE (is_dynamic). The note and Fix are conditional. Reads
        # sys.configurations only (the reader already does; no new grant). S56, S57, S58, S64, S65 and
        # S66 options are not repeated. Fail closed: a missing option row, or a value outside its
        # documented range, gives an 'unknown' row, stored as a check error (not judged). It does not
        # read sessions, client drivers, linked server settings or remote query workloads.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-user-options-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-remote-query-timeout-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        # https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-serveroption-transact-sql
        "id": "S67", "title": "User options set (default SET options changed), or remote query timeout off (0)",
        "area": "Configuration",
        "sql": """SELECT 'remote query timeout (s)', CAST(r.iu AS varchar(20)), CAST(r.cfg AS varchar(20)), '600', 'low',
 CASE WHEN r.cfg = r.iu THEN 'none'
  WHEN r.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 'n/a', 'n/a',
 CASE WHEN r.iu = 0
   THEN 'remote query timeout 0: remote queries and remote procedure calls this server sends never time out, unless a linked server sets its own query timeout; the default is 600 seconds; may be deliberate for long remote work'
  ELSE 'time-out in use; the configured 0 (no time-out) is not in use yet' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'remote query timeout (s)') r
WHERE (r.iu = 0 OR r.cfg = 0)
 AND r.iu BETWEEN 0 AND 2147483647 AND r.cfg BETWEEN 0 AND 2147483647
UNION ALL
SELECT 'user options', CAST(u.iu AS varchar(20)), CAST(u.cfg AS varchar(20)), '0', 'medium',
 CASE WHEN u.cfg = u.iu THEN 'none'
  WHEN u.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN u.iu = 0 THEN 'none' ELSE SUBSTRING(CONCAT('',
  CASE WHEN (u.iu & 1) <> 0 THEN '; DISABLE_DEF_CNST_CHK' ELSE '' END,
  CASE WHEN (u.iu & 2) <> 0 THEN '; IMPLICIT_TRANSACTIONS' ELSE '' END,
  CASE WHEN (u.iu & 4) <> 0 THEN '; CURSOR_CLOSE_ON_COMMIT' ELSE '' END,
  CASE WHEN (u.iu & 8) <> 0 THEN '; ANSI_WARNINGS' ELSE '' END,
  CASE WHEN (u.iu & 16) <> 0 THEN '; ANSI_PADDING' ELSE '' END,
  CASE WHEN (u.iu & 32) <> 0 THEN '; ANSI_NULLS' ELSE '' END,
  CASE WHEN (u.iu & 64) <> 0 THEN '; ARITHABORT' ELSE '' END,
  CASE WHEN (u.iu & 128) <> 0 THEN '; ARITHIGNORE' ELSE '' END,
  CASE WHEN (u.iu & 256) <> 0 THEN '; QUOTED_IDENTIFIER' ELSE '' END,
  CASE WHEN (u.iu & 512) <> 0 THEN '; NOCOUNT' ELSE '' END,
  CASE WHEN (u.iu & 1024) <> 0 THEN '; ANSI_NULL_DFLT_ON' ELSE '' END,
  CASE WHEN (u.iu & 2048) <> 0 THEN '; ANSI_NULL_DFLT_OFF' ELSE '' END,
  CASE WHEN (u.iu & 4096) <> 0 THEN '; CONCAT_NULL_YIELDS_NULL' ELSE '' END,
  CASE WHEN (u.iu & 8192) <> 0 THEN '; NUMERIC_ROUNDABORT' ELSE '' END,
  CASE WHEN (u.iu & 16384) <> 0 THEN '; XACT_ABORT' ELSE '' END), 3, 400) END,
 CASE WHEN u.cfg = 0 THEN 'none' ELSE SUBSTRING(CONCAT('',
  CASE WHEN (u.cfg & 1) <> 0 THEN '; DISABLE_DEF_CNST_CHK' ELSE '' END,
  CASE WHEN (u.cfg & 2) <> 0 THEN '; IMPLICIT_TRANSACTIONS' ELSE '' END,
  CASE WHEN (u.cfg & 4) <> 0 THEN '; CURSOR_CLOSE_ON_COMMIT' ELSE '' END,
  CASE WHEN (u.cfg & 8) <> 0 THEN '; ANSI_WARNINGS' ELSE '' END,
  CASE WHEN (u.cfg & 16) <> 0 THEN '; ANSI_PADDING' ELSE '' END,
  CASE WHEN (u.cfg & 32) <> 0 THEN '; ANSI_NULLS' ELSE '' END,
  CASE WHEN (u.cfg & 64) <> 0 THEN '; ARITHABORT' ELSE '' END,
  CASE WHEN (u.cfg & 128) <> 0 THEN '; ARITHIGNORE' ELSE '' END,
  CASE WHEN (u.cfg & 256) <> 0 THEN '; QUOTED_IDENTIFIER' ELSE '' END,
  CASE WHEN (u.cfg & 512) <> 0 THEN '; NOCOUNT' ELSE '' END,
  CASE WHEN (u.cfg & 1024) <> 0 THEN '; ANSI_NULL_DFLT_ON' ELSE '' END,
  CASE WHEN (u.cfg & 2048) <> 0 THEN '; ANSI_NULL_DFLT_OFF' ELSE '' END,
  CASE WHEN (u.cfg & 4096) <> 0 THEN '; CONCAT_NULL_YIELDS_NULL' ELSE '' END,
  CASE WHEN (u.cfg & 8192) <> 0 THEN '; NUMERIC_ROUNDABORT' ELSE '' END,
  CASE WHEN (u.cfg & 16384) <> 0 THEN '; XACT_ABORT' ELSE '' END), 3, 400) END,
 CASE WHEN u.iu <> 0
   THEN 'default SET options changed for new connections; a client driver or a SET statement can override them, so query results, plan reuse and use of indexed views or filtered indexes can differ from what applications expect; may be deliberate'
  ELSE '0 in use; the configured value is not in use yet' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'user options') u
WHERE (u.iu <> 0 OR u.cfg <> 0)
 AND u.iu BETWEEN 0 AND 32767 AND u.cfg BETWEEN 0 AND 32767
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: user options or remote query timeout (s) has no sys.configurations row, more than one row, or a value outside its documented range'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'user options') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'user options'
  AND CAST(c2.value_in_use AS bigint) BETWEEN 0 AND 32767
  AND CAST(c2.value AS bigint) BETWEEN 0 AND 32767) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'remote query timeout (s)') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'remote query timeout (s)'
  AND CAST(c4.value_in_use AS bigint) BETWEEN 0 AND 2147483647
  AND CAST(c4.value AS bigint) BETWEEN 0 AND 2147483647) <> 1
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "concern", "pending",
                 "options_in_use", "options_configured", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "medium",
        "fix": "These options are often set on purpose, so ask the server owner why each listed option was set "
               "before changing anything. The concern column ranks each row. User options not 0 (medium): it "
               "sets default SET options for new connections (the options_in_use column names them). A client "
               "driver or a SET statement can still override them, so the effect depends on each application; "
               "Microsoft says IMPLICIT_TRANSACTIONS in user options affects dblib connections only and has no "
               "effect on ODBC or OLE DB connections. SQL Server refuses to set user options other than 0 while the "
               "instance has contained databases (Msg 12830), so this row is not expected on such a server. "
               "Before changing it, list the applications that connect to "
               "this server and test each against the planned value: turning an option off can change query "
               "results, error handling and transactions for an application that relied on it without setting it "
               "itself. Remote query timeout 0 (low): remote queries and remote procedure calls this server "
               "sends (linked servers) never time out, unless a linked server sets its own query timeout, so a "
               "stuck remote server can hold a session and its locks indefinitely; the default is 600 seconds. "
               "Agree a limit with the owners of the linked server jobs, longer than the longest expected remote "
               "query, since a time-out stops those queries. To change an option, record the current value and "
               "value in use first so it can be set back, test against the real workload, then in an agreed "
               "window run sp_configure '<option>', <value>; RECONFIGURE; (both take effect without a restart; "
               "user options applies only to new connections). Change one option at a time. The pending column "
               "says whether a configured value waits for RECONFIGURE. This check reads sys.configurations only: "
               "it does not read sessions, client drivers, linked server settings or remote query workloads.",
    },
    {
        # Server options 'default language' (dynamic, not advanced; default 0 = us_english; 0-9999 in
        # the Learn options table, only langids in sys.syslanguages can be set) and 'two digit year
        # cutoff' (advanced, dynamic; default 2049; 1753-9999). One row per option away from its
        # default or with a change waiting for RECONFIGURE, with the value in use, the configured
        # value, the default and (default language row only) the language in use and configured as
        # named by sys.syslanguages (alias, dateformat, datefirst), or the bare langid when no
        # sys.syslanguages row is visible. Both rows are low concern: the settings change how date
        # strings convert (two-digit years; date format and first day of the week for new logins)
        # and the language of server messages, and may be deliberate. The note and Fix are
        # conditional. Reads sys.configurations and sys.syslanguages only (no new grant). S56, S58,
        # S64, S65, S66 and S67 options are not repeated. Fail closed: an option with no row, more
        # than one row, or a value outside its documented range gives an 'unknown' row, stored as
        # a check error (not judged). It does not read logins' own default languages, contained
        # database languages, client session settings or application date handling.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-default-language-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-two-digit-year-cutoff-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        # https://learn.microsoft.com/sql/relational-databases/system-compatibility-views/sys-syslanguages-transact-sql
        "id": "S68", "title": "Default language or two digit year cutoff changed (date strings can convert differently), or a change waiting",
        "area": "Configuration",
        "sql": """SELECT 'default language', CAST(l.iu AS varchar(11)), CAST(l.cfg AS varchar(11)), '0',
 COALESCE((SELECT MIN(CONCAT(s.alias, ' (langid ', CAST(s.langid AS varchar(11)), ', dateformat ', s.dateformat,
   ', datefirst ', CAST(s.datefirst AS varchar(11)), ')')) FROM sys.syslanguages s WHERE s.langid = l.iu),
  CONCAT('langid ', CAST(l.iu AS varchar(11)), ' (no sys.syslanguages row visible)')),
 COALESCE((SELECT MIN(CONCAT(s.alias, ' (langid ', CAST(s.langid AS varchar(11)), ', dateformat ', s.dateformat,
   ', datefirst ', CAST(s.datefirst AS varchar(11)), ')')) FROM sys.syslanguages s WHERE s.langid = l.cfg),
  CONCAT('langid ', CAST(l.cfg AS varchar(11)), ' (no sys.syslanguages row visible)')),
 CASE WHEN l.cfg = l.iu THEN 'none'
  WHEN l.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN l.iu = 0
   THEN 'us_english (0) in use; the configured language is not in use yet; once applied, logins created afterwards without DEFAULT_LANGUAGE get it'
  ELSE 'logins created without DEFAULT_LANGUAGE get this language; it sets their date format and first day of the week and the language of server messages, so a date string such as 01/02/2026 can convert to another date than on a us_english server; existing logins keep their own language and a client can set another per session; may be deliberate' END
FROM (SELECT CAST(value_in_use AS int) AS iu, CAST(value AS int) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'default language') l
WHERE (l.iu <> 0 OR l.cfg <> 0)
 AND l.iu BETWEEN 0 AND 9999 AND l.cfg BETWEEN 0 AND 9999
UNION ALL
SELECT 'two digit year cutoff', CAST(y.iu AS varchar(11)), CAST(y.cfg AS varchar(11)), '2049', 'n/a', 'n/a',
 CASE WHEN y.cfg = y.iu THEN 'none'
  WHEN y.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN y.iu = 2049
   THEN 'default 2049 in use; the configured value is not in use yet'
  ELSE CONCAT('two-digit years in date strings convert to years ', CAST(y.iu - 99 AS varchar(11)), ' to ',
   CAST(y.iu AS varchar(11)), ' (default 2049: 1950 to 2049), so the same string can give another century than on a default server; Microsoft recommends four-digit years; may be deliberate, for example to match OLE Automation clients, which use 2030') END
FROM (SELECT CAST(value_in_use AS int) AS iu, CAST(value AS int) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'two digit year cutoff') y
WHERE (y.iu <> 2049 OR y.cfg <> 2049)
 AND y.iu BETWEEN 1753 AND 9999 AND y.cfg BETWEEN 1753 AND 9999
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: default language or two digit year cutoff has no single sys.configurations row, or a value outside its documented range'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'default language') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'default language'
  AND CAST(c2.value_in_use AS int) BETWEEN 0 AND 9999 AND CAST(c2.value AS int) BETWEEN 0 AND 9999) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'two digit year cutoff') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'two digit year cutoff'
  AND CAST(c4.value_in_use AS int) BETWEEN 1753 AND 9999 AND CAST(c4.value AS int) BETWEEN 1753 AND 9999) <> 1
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "language_in_use",
                 "language_configured", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "These options are often set on purpose, so ask the server owner why each listed option was set "
               "before changing anything, and find which applications send date strings. Two digit year cutoff: "
               "it decides the century of two-digit years in date strings SQL Server converts (the default 2049 "
               "reads 50 as 1950 and 49 as 2049); Microsoft says leave it at the default for backward "
               "compatibility and use four-digit years. Changing it back changes how existing two-digit strings "
               "convert, so test against the real applications first. Default language: it applies only to logins "
               "created afterwards without DEFAULT_LANGUAGE; existing logins keep their own language (see "
               "sys.server_principals.default_language_name), and a client can set another per session. The "
               "language sets the date format, the first day of the week and the language of server messages. "
               "Changing the option does not change existing logins; change a login's language only with its "
               "owner (ALTER LOGIN ... WITH DEFAULT_LANGUAGE). In code, prefer language-independent date "
               "strings (yyyymmdd, or yyyy-mm-ddThh:mm:ss) so results do not depend on either setting. To change "
               "an option, record the current value and value in use first so it can be set back, then in an "
               "agreed window run sp_configure '<option>', <value>; RECONFIGURE; (two digit year cutoff is an "
               "advanced option; both take effect without a restart). The pending column says whether a "
               "configured value waits for RECONFIGURE. This check reads sys.configurations and "
               "sys.syslanguages only: it does not read logins' own languages, contained database languages, "
               "client session settings or application date handling.",
    },
    {
        # Server options 'remote login timeout (s)' (dynamic; default 10; 0 = wait without a time-out),
        # 'access check cache bucket count' (advanced, dynamic; default 0 = SQL Server manages it) and
        # 'access check cache quota' (advanced, dynamic; default 0 = SQL Server manages it). The valid
        # range is read from the minimum and maximum columns of each option's own sys.configurations
        # row, never hard-coded (published maximums differ by source and version). One row per option: remote login timeout
        # when the value in use or the configured value is 0 (outgoing linked server logins wait without
        # a time-out unless a linked server sets its own connect timeout); each access check cache
        # option when the value in use or the configured value is not 0 (Microsoft recommends changing
        # them only when Microsoft support directs). Each row shows the value in use, the configured
        # value, the default and whether a change waits for RECONFIGURE (is_dynamic). All rows are low
        # concern and may be deliberate; the note and Fix are conditional. Reads sys.configurations only
        # (the reader already does; no new grant). S56, S58 and S64-S68 options are not repeated. Fail
        # closed: an option with no row, more than one row, or a value outside the minimum and maximum on
        # its own row (or a NULL minimum or maximum) gives an 'unknown' row, stored as a check error (not judged). It does not read linked server
        # settings, the cache's actual size or memory use, or remote login workloads.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-remote-login-timeout-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/access-check-cache-server-configuration-options
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        # https://learn.microsoft.com/sql/relational-databases/system-stored-procedures/sp-serveroption-transact-sql
        "id": "S69", "title": "Remote login timeout off (0), or access check cache sizes set by hand, or a change waiting",
        "area": "Configuration",
        "sql": """SELECT 'access check cache bucket count', CAST(b.iu AS varchar(20)), CAST(b.cfg AS varchar(20)), '0',
 CASE WHEN b.cfg = b.iu THEN 'none'
  WHEN b.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN b.iu = 0
   THEN '0 (SQL Server manages it) in use; the configured value is not in use yet'
  ELSE 'number of hash buckets of the access check result cache set by hand (0 lets SQL Server manage it; on SQL Server 2016 and later that means 256); Microsoft recommends changing it only when Microsoft support directs, with bucket count to quota at 1:4; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'access check cache bucket count') b
WHERE (b.iu <> 0 OR b.cfg <> 0)
 AND b.iu BETWEEN b.lo AND b.hi AND b.cfg BETWEEN b.lo AND b.hi
UNION ALL
SELECT 'access check cache quota', CAST(q.iu AS varchar(20)), CAST(q.cfg AS varchar(20)), '0',
 CASE WHEN q.cfg = q.iu THEN 'none'
  WHEN q.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN q.iu = 0
   THEN '0 (SQL Server manages it) in use; the configured value is not in use yet'
  ELSE 'number of entries the access check result cache holds set by hand (0 lets SQL Server manage it; on SQL Server 2016 and later that means 1,024); Microsoft recommends changing it only when Microsoft support directs, with bucket count to quota at 1:4; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'access check cache quota') q
WHERE (q.iu <> 0 OR q.cfg <> 0)
 AND q.iu BETWEEN q.lo AND q.hi AND q.cfg BETWEEN q.lo AND q.hi
UNION ALL
SELECT 'remote login timeout (s)', CAST(r.iu AS varchar(20)), CAST(r.cfg AS varchar(20)), '10',
 CASE WHEN r.cfg = r.iu THEN 'none'
  WHEN r.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN r.iu = 0
   THEN 'remote login timeout 0: logins this server makes to linked servers wait without a time-out, unless a linked server sets its own connect timeout, so an unreachable remote server can hold the session; the default is 10 seconds; may be deliberate'
  ELSE 'time-out in use; the configured 0 (no time-out) is not in use yet' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'remote login timeout (s)') r
WHERE (r.iu = 0 OR r.cfg = 0)
 AND r.iu BETWEEN r.lo AND r.hi AND r.cfg BETWEEN r.lo AND r.hi
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: remote login timeout (s), access check cache bucket count or access check cache quota has no single sys.configurations row, or a value outside the minimum and maximum on its own row'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'access check cache bucket count') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'access check cache bucket count'
  AND CAST(c2.value_in_use AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.value AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'access check cache quota') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'access check cache quota'
  AND CAST(c4.value_in_use AS bigint) BETWEEN CAST(c4.minimum AS bigint) AND CAST(c4.maximum AS bigint)
  AND CAST(c4.value AS bigint) BETWEEN CAST(c4.minimum AS bigint) AND CAST(c4.maximum AS bigint)) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c5 WHERE c5.name = 'remote login timeout (s)') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c6 WHERE c6.name = 'remote login timeout (s)'
  AND CAST(c6.value_in_use AS bigint) BETWEEN CAST(c6.minimum AS bigint) AND CAST(c6.maximum AS bigint)
  AND CAST(c6.value AS bigint) BETWEEN CAST(c6.minimum AS bigint) AND CAST(c6.maximum AS bigint)) <> 1
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "These options are usually left at their defaults, so ask the server owner why each listed option "
               "was set before changing anything. Remote login timeout 0: logins this server makes to linked "
               "servers wait without a time-out unless a linked server sets its own connect timeout "
               "(sp_serveroption 'connect timeout'; see connect_timeout in sys.servers), so an unreachable "
               "remote server can hold a session and any locks it has; the default is 10 seconds. Agree a "
               "limit with the owners of the linked server jobs, longer than the slowest expected remote login, "
               "since a time-out makes that login fail. Access check cache bucket count or quota not 0: 0 lets "
               "SQL Server size the access check result cache itself, and Microsoft recommends changing these "
               "options only when Microsoft support directs, with bucket count to quota at 1:4. Find out "
               "whether support asked for the value and whether that reason still holds before setting it back "
               "to 0: a smaller cache can raise CPU use when permissions are checked again, and a larger one "
               "uses more memory. To change an option, record the current value and value in use first so it "
               "can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; "
               "(both access check cache options are advanced options; all three take effect without a "
               "restart). Change one option at a time. The pending column says whether a configured value "
               "waits for RECONFIGURE. This check reads sys.configurations only: it does not read linked server "
               "settings, the access check cache's actual size or memory use, or remote login workloads.",
    },
    {
        # Server options 'max text repl size (B)' (dynamic; -1 to 2,147,483,647 bytes; default 65,536;
        # -1 = no limit other than the data type's) and 'media retention' (advanced, dynamic; 0-365 days;
        # default 0). One row per option when the value in use or the configured value is not the
        # default. Max text repl size caps the LOB data (text, ntext, varchar(max), nvarchar(max),
        # varbinary(max), json, xml, image) one INSERT, UPDATE, WRITETEXT or UPDATETEXT can add to a
        # replicated or captured column; it applies to transactional replication and change data capture
        # only (snapshot and merge replication ignore it); a larger change fails with Msg 7139. Media
        # retention is the expiration BACKUP gives a backup set written without RETAINDAYS or EXPIREDATE;
        # a later BACKUP WITH INIT (NOSKIP, the default) onto media holding an unexpired backup set stops
        # unless SKIP or FORMAT is used. Each row shows the value in use, the configured value, the
        # default and whether a change waits for RECONFIGURE (is_dynamic). All rows are low concern and
        # may be deliberate; the note and Fix are conditional. Reads sys.configurations only (the reader
        # already does; no new grant). S56, S58 and S64-S69 options are not repeated. Fail closed: an
        # option with no row, more than one row, or a value outside its documented range gives an
        # 'unknown' row, stored as a check error (not judged). It does not read backup history, backup
        # files, publications, capture instances or LOB sizes.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-max-text-repl-size-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-the-media-retention-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        # https://learn.microsoft.com/sql/t-sql/statements/backup-transact-sql
        "id": "S70", "title": "Media retention set, or max text repl size changed (LOB replication limit), or a change waiting",
        "area": "Configuration",
        "sql": """SELECT 'max text repl size (B)', CAST(t.iu AS varchar(20)), CAST(t.cfg AS varchar(20)), '65536',
 CASE WHEN t.cfg = t.iu THEN 'none'
  WHEN t.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN t.iu = 65536
   THEN 'default 65536 in use; the configured value is not in use yet'
  WHEN t.iu = -1
   THEN 'no size limit (-1) other than the data type''s for LOB data one INSERT, UPDATE, WRITETEXT or UPDATETEXT adds to a replicated or captured column; applies to transactional replication and change data capture only; may be deliberate'
  WHEN t.iu < 65536
   THEN 'below the default 65536 bytes: one INSERT, UPDATE, WRITETEXT or UPDATETEXT that adds more LOB data than this to a replicated or captured column fails (Msg 7139); applies to transactional replication and change data capture only; may be deliberate'
  ELSE 'above the default 65536 bytes: one INSERT, UPDATE, WRITETEXT or UPDATETEXT can add up to this much LOB data to a replicated or captured column; applies to transactional replication and change data capture only; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'max text repl size (B)') t
WHERE (t.iu <> 65536 OR t.cfg <> 65536)
 AND t.iu BETWEEN -1 AND 2147483647 AND t.cfg BETWEEN -1 AND 2147483647
UNION ALL
SELECT 'media retention', CAST(m.iu AS varchar(20)), CAST(m.cfg AS varchar(20)), '0',
 CASE WHEN m.cfg = m.iu THEN 'none'
  WHEN m.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN m.iu = 0
   THEN 'default 0 (no retention) in use; the configured value is not in use yet'
  ELSE CONCAT('backup sets written without RETAINDAYS or EXPIREDATE expire ', CAST(m.iu AS varchar(20)),
   ' day(s) after the backup; until then a BACKUP WITH INIT onto the same media stops instead of overwriting them unless it uses SKIP or FORMAT, so a scheduled job that reuses a backup file can fail; appending (NOINIT) is not stopped; may be deliberate') END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn
 FROM sys.configurations WHERE name = 'media retention') m
WHERE (m.iu <> 0 OR m.cfg <> 0)
 AND m.iu BETWEEN 0 AND 365 AND m.cfg BETWEEN 0 AND 365
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: max text repl size (B) or media retention has no single sys.configurations row, or a value outside its documented range'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'max text repl size (B)') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'max text repl size (B)'
  AND CAST(c2.value_in_use AS bigint) BETWEEN -1 AND 2147483647 AND CAST(c2.value AS bigint) BETWEEN -1 AND 2147483647) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'media retention') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'media retention'
  AND CAST(c4.value_in_use AS bigint) BETWEEN 0 AND 365 AND CAST(c4.value AS bigint) BETWEEN 0 AND 365) <> 1
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "These options are usually left at their defaults (max text repl size 65536 bytes, media retention "
               "0 days), so ask the server owner why each listed option was set before changing anything. Media "
               "retention: BACKUP gives every backup set written without RETAINDAYS or EXPIREDATE this many days "
               "before it expires, and a later BACKUP WITH INIT onto media that still holds an unexpired backup "
               "set stops instead of overwriting it unless it uses SKIP or FORMAT. Check with the backup owner "
               "which jobs reuse backup files and how long backups must be kept. Do not add SKIP or FORMAT to a "
               "job just to get past the stop: both overwrite the backups the setting was meant to keep, so first "
               "confirm that copies exist elsewhere. The setting only stops SQL Server from overwriting; it does "
               "not stop files being deleted or replaced outside SQL Server, and a backup's RETAINDAYS or "
               "EXPIREDATE overrides it. Max text repl size: it applies only to transactional replication and "
               "change data capture. A value below the largest LOB change the replicated or captured columns get "
               "makes that INSERT or UPDATE fail (Msg 7139); -1 or a large value lets large LOB changes through, "
               "which the log, the distribution database and change tables then carry. Agree a value with the "
               "replication or change data capture owner from the real largest values before changing it. To "
               "change an option, record the current value and value in use first so it can be set back, then in "
               "an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (media retention is an "
               "advanced option; both take effect without a restart). Change one option at a time. The pending "
               "column says whether a configured value waits for RECONFIGURE. This check reads sys.configurations "
               "only: it does not read backup history, backup files or their expiration dates, publications, "
               "capture instances or LOB sizes.",
    },
    {
        # Server options 'automatic soft-NUMA disabled' (advanced, static: a change takes effect at the
        # next service start; 0-1; default 0) and 'PH timeout (s)' (advanced; default 60 seconds). The
        # valid range is read from the minimum and maximum columns of each option's own
        # sys.configurations row, never hard-coded. One row per option when the value in use or the
        # configured value is not the default. Automatic soft-NUMA: with 0, SQL Server 2016 and later
        # split a hardware NUMA node or socket with more than eight physical cores into soft-NUMA nodes
        # at startup; 1 turns that off (manual soft-NUMA through the registry needs it off, so 1 can be
        # deliberate). Learn says to change it with ALTER SERVER CONFIGURATION SET SOFTNUMA, and a
        # change needs a restart. PH timeout is how long the full-text protocol handler waits to connect
        # to a database before it reports a time-out for that row (the full-text gatherer retries the
        # row later). Each row shows the value in use, the configured value, the default and whether a
        # change waits for RECONFIGURE or a service restart (is_dynamic). All rows are low concern and
        # may be deliberate; the note and Fix are conditional. Reads sys.configurations only (the reader
        # already does; no new grant). S56, S58 and S64-S70 options are not repeated. Fail closed: an
        # option with no row, more than one row, or a value outside the minimum and maximum on its own
        # row (or a NULL minimum or maximum), or an is_dynamic other than 0 or 1 (it decides the pending
        # column) gives an 'unknown' row, stored as a check error (not judged). It does not read core counts, NUMA nodes, schedulers, the error log, full-text
        # catalogs or crawl logs.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/soft-numa-sql-server
        # https://learn.microsoft.com/sql/t-sql/statements/alter-server-configuration-transact-sql
        # https://learn.microsoft.com/sql/database-engine/configure-windows/ph-timeout-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        "id": "S71", "title": "Automatic soft-NUMA turned off, or PH timeout (full-text) changed, or a change waiting",
        "area": "Configuration",
        "sql": """SELECT 'automatic soft-NUMA disabled', CAST(s.iu AS varchar(20)), CAST(s.cfg AS varchar(20)), '0',
 CASE WHEN s.cfg = s.iu THEN 'none'
  WHEN s.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN s.iu = 0
   THEN 'automatic soft-NUMA in use (0); the configured value is not in use yet'
  ELSE 'automatic soft-NUMA is off (1 in use): if a hardware NUMA node or socket has more than eight physical cores, SQL Server does not split it into smaller soft-NUMA nodes at startup, which can concentrate scheduler and memory contention on that node; no effect with eight or fewer cores per node; manual soft-NUMA (registry) needs it off; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'automatic soft-NUMA disabled') s
WHERE (s.iu <> 0 OR s.cfg <> 0)
 AND s.iu BETWEEN s.lo AND s.hi AND s.cfg BETWEEN s.lo AND s.hi AND s.dyn IN (0, 1)
UNION ALL
SELECT 'PH timeout (s)', CAST(p.iu AS varchar(20)), CAST(p.cfg AS varchar(20)), '60',
 CASE WHEN p.cfg = p.iu THEN 'none'
  WHEN p.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN p.iu = 60
   THEN 'default 60 in use; the configured value is not in use yet'
  WHEN p.iu < 60
   THEN CONCAT('the full-text protocol handler waits ', CAST(p.iu AS varchar(20)), ' second(s), less than the default 60, to connect to a database before it reports a time-out for the row (the full-text gatherer retries it later), so slow connections can cause more time-outs during full-text population; only matters where full-text indexes are populated; may be deliberate')
  ELSE CONCAT('the full-text protocol handler waits ', CAST(p.iu AS varchar(20)), ' second(s), more than the default 60, to connect to a database before it reports a time-out for the row; Microsoft suggests a higher value when connections time out because of temporary network issues; only matters where full-text indexes are populated; may be deliberate') END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'PH timeout (s)') p
WHERE (p.iu <> 60 OR p.cfg <> 60)
 AND p.iu BETWEEN p.lo AND p.hi AND p.cfg BETWEEN p.lo AND p.hi AND p.dyn IN (0, 1)
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: automatic soft-NUMA disabled or PH timeout (s) has no single sys.configurations row, or a value outside the minimum and maximum on its own row, or no is_dynamic 0 or 1'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'automatic soft-NUMA disabled') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'automatic soft-NUMA disabled'
  AND CAST(c2.value_in_use AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.value AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.is_dynamic AS int) IN (0, 1)) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'PH timeout (s)') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'PH timeout (s)'
  AND CAST(c4.value_in_use AS bigint) BETWEEN CAST(c4.minimum AS bigint) AND CAST(c4.maximum AS bigint)
  AND CAST(c4.value AS bigint) BETWEEN CAST(c4.minimum AS bigint) AND CAST(c4.maximum AS bigint)
  AND CAST(c4.is_dynamic AS int) IN (0, 1)) <> 1
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "These options are usually left at their defaults (automatic soft-NUMA disabled 0, PH timeout 60 "
               "seconds), so ask the server owner why each listed option was set before changing anything. "
               "Automatic soft-NUMA disabled 1: it matters only when a hardware NUMA node or socket has more than "
               "eight physical cores; check the error log at startup and sys.dm_os_nodes for the node layout. It "
               "may be deliberate: manual soft-NUMA set in the registry needs automatic soft-NUMA off, and some "
               "owners turn it off after their own tests. Do not change it only because it is listed. A pending "
               "row (configured value not in use) is applied at the next service start, including an unplanned "
               "restart, so agree with the owner which value should be in use before that happens. To change it, "
               "record the current value and value in use first so it can be set back, then in an agreed window "
               "follow Microsoft's order: stop SQL Server Agent, run ALTER SERVER CONFIGURATION SET SOFTNUMA ON "
               "(or OFF), restart the SQL Server service, then start SQL Server Agent (if Agent stops between the "
               "change and the restart, it can set the change back). Compare the workload before and after. PH "
               "timeout: it is how long the full-text protocol handler waits to connect to a database before it "
               "reports a time-out for a row, which the full-text gatherer retries later; it matters only where "
               "full-text indexes are populated. Microsoft suggests a higher value when those connections time "
               "out because of temporary network issues, so a raised value is often deliberate. Check the "
               "full-text crawl logs for connection time-outs with the full-text owner before changing it, then "
               "record the current value and run sp_configure 'PH timeout (s)', <value>; RECONFIGURE; in an "
               "agreed window (it is an advanced option). Change one option at a time. The pending column says "
               "whether a configured value waits for RECONFIGURE or a service restart. This check reads "
               "sys.configurations only: it does not read core counts, NUMA nodes, schedulers, the error log, "
               "full-text catalogs or crawl logs.",
    },
    {
        # Server options 'ADR Cleaner Thread Count' (advanced; default 1; minimum 1; a SQL Server 2019
        # build may or may not have the row, and CU32 has none; Learn says the setting is used from SQL
        # Server 2022 and in Azure SQL Managed Instance; 2019 cleanup stays single-threaded, and the note
        # and Fix say so) and 'ADR Preallocation
        # Factor' (advanced; default 4; minimum 0). Both serve accelerated database recovery (ADR): the
        # cleaner removes page versions that are no longer needed from the persistent version store (PVS),
        # and the preallocation factor sets how many chunks of PVS pages (commonly 512 pages each) a
        # background thread allocates ahead of user DML. The valid range is read from the minimum and
        # maximum columns of each option's own sys.configurations row, never hard-coded. One row per
        # option when the value in use or the configured value is not the default. Each row shows the
        # value in use, the configured value, the default, whether a change waits for RECONFIGURE or a
        # service restart (is_dynamic), and adr_databases: how many databases this login can see in
        # sys.databases with is_accelerated_database_recovery_on = 1 (the settings matter only for those).
        # Names are not listed, so a row stays one line whatever the database names. All rows are low
        # concern and may be deliberate; the note and Fix are conditional. Reads sys.configurations and
        # sys.databases only (the reader already does; no new grant). S56, S58 and S64-S71 options are not
        # repeated, and 'ADR cleaner retry timeout (min)' is not read. Fail closed: an option with no row,
        # more than one row, a value outside the minimum and maximum on its own row (or a NULL minimum or
        # maximum), or an is_dynamic other than 0 or 1 gives an 'unknown' row, stored as a check error (not
        # judged). One exception: on major version 15 (SQL Server 2019) a build can lack the 'ADR Cleaner
        # Thread Count' row (seen on CU32). Then an 'absent' marker row is returned, the preallocation
        # factor is judged alone, and the result keeps its rows plus an error that names the missing
        # setting, so it is never a clean pass. Before SQL Server 2019 neither the options nor the
        # sys.databases column exist: 'absent_on' answers 'not on this version' without sending the SQL
        # (which cannot compile there). It does not read PVS size, cleaner activity, Extended Events or
        # CPU use.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/adr-cleaner-thread-count-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/adr-preallocation-factor-server-configuration-option
        # https://learn.microsoft.com/sql/relational-databases/accelerated-database-recovery-troubleshoot
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        "id": "S72", "title": "ADR cleaner thread count or ADR preallocation factor changed, or a change waiting",
        "area": "Configuration",
        "sql": """SELECT 'ADR Cleaner Thread Count', CAST(t.iu AS varchar(20)), CAST(t.cfg AS varchar(20)), '1',
 CASE WHEN t.cfg = t.iu THEN 'none'
  WHEN t.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CAST(a.n AS varchar(20)),
 CASE WHEN t.iu = 1
   THEN 'default 1 in use; the configured value is not in use yet'
  ELSE CONCAT('the ADR cleaner may use up to ', CAST(t.iu AS varchar(20)), ' threads (default 1; never more than the logical CPUs) to remove page versions that are no longer needed from the persistent version store; more threads can clean faster but use more CPU; the setting is used from SQL Server 2022 and in Azure SQL Managed Instance, so on SQL Server 2019 cleanup stays single-threaded whatever the value; Microsoft advises small steps, and only after checking that cleanup is not slowed or blocked by the workload; matters only for databases with accelerated database recovery on (adr_databases); may be deliberate') END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'ADR Cleaner Thread Count') t
CROSS JOIN (SELECT COUNT(*) AS n FROM sys.databases WHERE is_accelerated_database_recovery_on = 1) a
WHERE (t.iu <> 1 OR t.cfg <> 1)
 AND t.iu BETWEEN t.lo AND t.hi AND t.cfg BETWEEN t.lo AND t.hi AND t.dyn IN (0, 1)
UNION ALL
SELECT 'ADR Preallocation Factor', CAST(p.iu AS varchar(20)), CAST(p.cfg AS varchar(20)), '4',
 CASE WHEN p.cfg = p.iu THEN 'none'
  WHEN p.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CAST(a.n AS varchar(20)),
 CASE WHEN p.iu = 4
   THEN 'default 4 in use; the configured value is not in use yet'
  WHEN p.iu = 0
   THEN 'ADR preallocation factor 0 in use; Microsoft documents 0 as a known issue on SQL Server 2019 CU12 and earlier and recommends the designed default 4; matters only for databases with accelerated database recovery on (adr_databases); may be deliberate'
  WHEN p.iu < 4
   THEN CONCAT('ADR preallocation factor ', CAST(p.iu AS varchar(20)), ' in use, below the default 4: the background thread preallocates fewer persistent version store pages at a time (commonly ', CAST(p.iu AS varchar(20)), ' chunks of 512 pages), so user DML may allocate more of those pages itself, which can slow it; matters only for databases with accelerated database recovery on (adr_databases); may be deliberate')
  ELSE CONCAT('ADR preallocation factor ', CAST(p.iu AS varchar(20)), ' in use, above the default 4: the background thread preallocates more persistent version store pages at a time (commonly ', CAST(p.iu AS varchar(20)), ' chunks of 512 pages); Microsoft warns that a value set too high can contend with other allocations and reduce overall performance; matters only for databases with accelerated database recovery on (adr_databases); may be deliberate') END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'ADR Preallocation Factor') p
CROSS JOIN (SELECT COUNT(*) AS n FROM sys.databases WHERE is_accelerated_database_recovery_on = 1) a
WHERE (p.iu <> 4 OR p.cfg <> 4)
 AND p.iu BETWEEN p.lo AND p.hi AND p.cfg BETWEEN p.lo AND p.hi AND p.dyn IN (0, 1)
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: ADR Cleaner Thread Count or ADR Preallocation Factor has no single sys.configurations row, or a value outside the minimum and maximum on its own row, or no is_dynamic 0 or 1'
WHERE (((SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'ADR Cleaner Thread Count') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'ADR Cleaner Thread Count'
  AND CAST(c2.value_in_use AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.value AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.is_dynamic AS int) IN (0, 1)) <> 1)
 AND (COALESCE(CAST(SERVERPROPERTY('ProductMajorVersion') AS int), 0) <> 15
  OR (SELECT COUNT(*) FROM sys.configurations a1 WHERE a1.name = 'ADR Cleaner Thread Count') <> 0))
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'ADR Preallocation Factor') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'ADR Preallocation Factor'
  AND CAST(c4.value_in_use AS bigint) BETWEEN CAST(c4.minimum AS bigint) AND CAST(c4.maximum AS bigint)
  AND CAST(c4.value AS bigint) BETWEEN CAST(c4.minimum AS bigint) AND CAST(c4.maximum AS bigint)
  AND CAST(c4.is_dynamic AS int) IN (0, 1)) <> 1
UNION ALL
SELECT '(sys.configurations)', 'absent', 'absent', 'absent', 'absent', 'absent', 'not on this version'
WHERE COALESCE(CAST(SERVERPROPERTY('ProductMajorVersion') AS int), 0) = 15
 AND (SELECT COUNT(*) FROM sys.configurations a2 WHERE a2.name = 'ADR Cleaner Thread Count') = 0
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "pending", "adr_databases", "note"],
        "part": {"col": "value_in_use", "value": "absent",
                 "error": "partly judged: ADR Cleaner Thread Count is not on this version of SQL Server; "
                          "only ADR Preallocation Factor was judged"},
        "absent_on": {"majors": [13, 14],
                      "error": "not on this version: ADR Cleaner Thread Count and ADR Preallocation Factor "
                               "need SQL Server 2019 or later"},
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: settings metadata is missing or invalid, or database coverage is incomplete; "
                              "this does not establish a login permission failure"},
        "severity": "low",
        "fix": "These options are usually left at their defaults (ADR Cleaner Thread Count 1, ADR Preallocation "
               "Factor 4), so ask the server owner why each listed option was set before changing anything. Both "
               "matter only for databases with accelerated database recovery on; the adr_databases column counts "
               "them (list them with SELECT name FROM sys.databases WHERE is_accelerated_database_recovery_on = 1). "
               "Do not change an option only because it is listed. ADR Cleaner Thread Count above 1: Microsoft "
               "documents this setting for SQL Server 2022 and later and Azure SQL Managed Instance; on a SQL "
               "Server 2019 build that has the option row, the cleaner stays single-threaded, so the value has "
               "no effect there. Where it applies, Microsoft suggests raising it only when the persistent version store shrinks too slowly, in small steps "
               "(for example 2, then 4), and only after checking that cleanup is not slowed or blocked by long "
               "transactions or other workload causes (see Monitor and troubleshoot accelerated database "
               "recovery); more threads use more CPU, so a raised value can be deliberate on servers with many "
               "ADR databases. ADR Preallocation Factor: a higher value can help when the "
               "tx_version_optimized_insert_stats Extended Event shows foreground_allocation_percent well above "
               "zero, but Microsoft warns that a value set too high can contend with other allocations and "
               "reduce overall performance; take a performance baseline first. Microsoft recommends resetting "
               "a 0 left by the SQL Server 2019 CU12 and earlier known issue to the designed default 4. To "
               "change either option, record the current value and value in use first so it can be set back, "
               "then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; (both are advanced "
               "options), change one option at a time, and compare the persistent version store size and the "
               "workload before and after. The pending column says whether a configured value waits for "
               "RECONFIGURE or a service restart. This check reads sys.configurations and sys.databases only: "
               "it does not read persistent version store size, cleaner activity, Extended Events or CPU use.",
    },
    {
        # Server options 'allow polybase export' (default 0; minimum 0, maximum 1; SQL Server 2016 and later;
        # Learn: takes effect without a restart) and 'hadoop connectivity' (default 0; legacy PolyBase Hadoop
        # setting; Learn says a change needs RECONFIGURE and then a SQL Server service restart, and that
        # Hadoop is no longer supported in PolyBase from SQL Server 2022). allow polybase export lets data
        # leave the server: on SQL Server 2022 and later CREATE EXTERNAL TABLE AS SELECT (CETAS) needs it to
        # write CSV or Parquet files to an external data source; on SQL Server 2019 and earlier it lets data
        # be exported to Hadoop or Azure Blob Storage through external tables. One row per option when the
        # value in use or the configured value is not 0, with the value in use, the configured value, the
        # default, a concern (medium for the export path, low for the legacy Hadoop setting), whether a
        # change waits for RECONFIGURE or a service restart (is_dynamic) and a conditional note. S57 lists
        # 'polybase enabled' (whether PolyBase can query external data at all); S73 never reads it and S57
        # never reads these two. The valid range is read from the minimum and maximum columns of each
        # option's own sys.configurations row, never hard-coded. Fail closed: no single 'allow polybase
        # export' row, more than one 'hadoop connectivity' row, a value outside its own row's range (or a
        # NULL minimum or maximum), or an is_dynamic other than 0 or 1 gives an 'unknown' row, stored as a
        # check error (not judged). 'hadoop connectivity' is optional: a version without the row lists
        # nothing for it. Reads sys.configurations only (the reader already does; no new grant). It does
        # not read external data sources, external tables, file formats, permissions or exported data.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/allow-polybase-export
        # https://learn.microsoft.com/sql/database-engine/configure-windows/polybase-connectivity-configuration-transact-sql
        # https://learn.microsoft.com/sql/t-sql/statements/create-external-table-as-select-transact-sql
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        "id": "S73", "title": "PolyBase export allowed (data can be written out of the server), or legacy Hadoop connectivity set",
        "area": "Security",
        "sql": """SELECT 'allow polybase export', CAST(e.iu AS varchar(20)), CAST(e.cfg AS varchar(20)), '0', 'medium',
 CASE WHEN e.cfg = e.iu THEN 'none'
  WHEN e.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN e.iu = 0
   THEN 'off (0) in use; configured on, not in use yet'
  ELSE 'on: PolyBase export is allowed, a path for data to leave this server; on SQL Server 2022 and later, CREATE EXTERNAL TABLE AS SELECT (CETAS) can write query results to CSV or Parquet files at an external data source, and on SQL Server 2019 and earlier, data can be exported to Hadoop or Azure Blob Storage through external tables; callers also need the documented CETAS permissions; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'allow polybase export') e
WHERE (e.iu <> 0 OR e.cfg <> 0)
 AND e.iu BETWEEN e.lo AND e.hi AND e.cfg BETWEEN e.lo AND e.hi AND e.dyn IN (0, 1)
UNION ALL
SELECT 'hadoop connectivity', CAST(h.iu AS varchar(20)), CAST(h.cfg AS varchar(20)), '0', 'low',
 CASE WHEN h.cfg = h.iu THEN 'none'
  WHEN h.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN h.iu = 0
   THEN 'off (0) in use; a configured value is not in use yet'
  ELSE CONCAT('hadoop connectivity ', CAST(h.iu AS varchar(20)), ' in use (default 0): the value selects which Hadoop or Azure Blob Storage data source types PolyBase may connect to, so a Hadoop-type external data source was likely set up; Microsoft says Hadoop is no longer supported in PolyBase from SQL Server 2022, and that a change needs RECONFIGURE and then a SQL Server service restart before the run value is accurate; may be deliberate') END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'hadoop connectivity') h
WHERE (h.iu <> 0 OR h.cfg <> 0)
 AND h.iu BETWEEN h.lo AND h.hi AND h.cfg BETWEEN h.lo AND h.hi AND h.dyn IN (0, 1)
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: allow polybase export has no single sys.configurations row, or hadoop connectivity has more than one, or a value is outside the minimum and maximum on its own row, or no is_dynamic 0 or 1'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'allow polybase export') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'allow polybase export'
  AND CAST(c2.value_in_use AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.value AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.is_dynamic AS int) IN (0, 1)) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'hadoop connectivity') > 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'hadoop connectivity')
  <> (SELECT COUNT(*) FROM sys.configurations c5 WHERE c5.name = 'hadoop connectivity'
  AND CAST(c5.value_in_use AS bigint) BETWEEN CAST(c5.minimum AS bigint) AND CAST(c5.maximum AS bigint)
  AND CAST(c5.value AS bigint) BETWEEN CAST(c5.minimum AS bigint) AND CAST(c5.maximum AS bigint)
  AND CAST(c5.is_dynamic AS int) IN (0, 1))
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "medium",
        "fix": "Both options are 0 by default and may be on by design, so ask the server owner why each listed "
               "option was set before changing anything, and do not turn one off only because it is listed. The "
               "concern column ranks each row. allow polybase export: it is a path for data to leave this "
               "server, so find out who exports data and where to. In each database, list the external data "
               "sources, file formats and tables (sys.external_data_sources, sys.external_file_formats, "
               "sys.external_tables) and ask their owners which jobs or users write through them; check which "
               "logins hold ADMINISTER BULK OPERATIONS, ALTER ANY EXTERNAL DATA SOURCE and ALTER ANY EXTERNAL "
               "FILE FORMAT, which CETAS also needs. If no one needs to export, plan to turn it off; jobs that "
               "use CREATE EXTERNAL TABLE AS SELECT or write to external tables then fail, so agree that with "
               "their owners first. hadoop connectivity: Microsoft says Hadoop is no longer supported in "
               "PolyBase from SQL Server 2022; on SQL Server 2019 and earlier, check the external data sources "
               "with TYPE = HADOOP and their owners before changing it. A hadoop connectivity change needs "
               "RECONFIGURE and then a SQL Server service restart, and Microsoft says the PolyBase Engine and "
               "Data Movement services then have to be started again by hand, so plan the restart with the "
               "owner. To change an option, record the current value and value in use first so it can be set "
               "back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; and change "
               "one option at a time. The pending column says whether a configured value waits for "
               "RECONFIGURE or a service restart. S57 lists polybase enabled. This check reads "
               "sys.configurations only: it does not read external data sources, external tables, file "
               "formats, permissions or exported data.",
    },
    {
        # Missing-row edition diagnosis is limited to Express (EngineEdition 4),
        # ProductVersion 17.0.4025.3. Other builds/editions remain unknown.
        # https://learn.microsoft.com/en-us/sql/t-sql/functions/serverproperty-transact-sql
        # https://learn.microsoft.com/en-us/sql/sql-server/editions-and-components-of-sql-server-2025
        "id": "S74", "title": "Tempdb memory-optimized metadata or backup compression algorithm advisory",
        "area": "Configuration",
        # Read only these two options; require exactly one valid row for each, including total row counts.
        # Ranges come from each row, not a version-specific guessed maximum. Algorithm 1 is the default
        # MS_XPRESS, not a nondefault/risky setting. On major version 15 (SQL Server 2019) the backup
        # compression algorithm row does not exist: an 'absent' marker row is returned, the tempdb
        # setting is judged alone, and the result keeps its rows plus an error that names the missing
        # setting. Before 2019 'absent_on' answers 'not on this version'. Any other missing row is not
        # judged.
        # https://learn.microsoft.com/sql/relational-databases/databases/tempdb-database
        # https://learn.microsoft.com/sql/database-engine/configure-windows/view-or-configure-the-backup-compression-algorithm-server-configuration-option
        "sql": """SELECT 'tempdb metadata memory-optimized', CAST(t.iu AS varchar(20)), CAST(t.cfg AS varchar(20)),
 CASE WHEN t.iu = 0 THEN 'off' ELSE 'on' END,
 CASE WHEN t.cfg = 0 THEN 'off' ELSE 'on' END,
 CASE WHEN t.cfg = t.iu THEN 'none'
  WHEN t.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 'memory-optimized tempdb metadata can reduce metadata latch contention; review memory consumption and feature limits with the owner; may be deliberate; configured on is not proof it is in use'
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized') t
WHERE (t.iu <> 0 OR t.cfg <> 0)
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized') = 1
 AND t.iu BETWEEN t.lo AND t.hi AND t.cfg BETWEEN t.lo AND t.hi AND t.dyn IN (0, 1)
UNION ALL
SELECT 'backup compression algorithm', CAST(b.iu AS varchar(20)), CAST(b.cfg AS varchar(20)),
 CASE b.iu WHEN 0 THEN 'MS_XPRESS baseline (0: no explicit algorithm selection)'
  WHEN 1 THEN 'MS_XPRESS (default algorithm)' WHEN 2 THEN 'Intel QAT (QAT_DEFLATE)'
  WHEN 3 THEN 'ZSTD (SQL Server 2025+)'
  ELSE CONCAT('unassessed algorithm ', CAST(b.iu AS varchar(20))) END,
 CASE b.cfg WHEN 0 THEN 'MS_XPRESS baseline (0: no explicit algorithm selection)'
  WHEN 1 THEN 'MS_XPRESS (default algorithm)' WHEN 2 THEN 'Intel QAT (QAT_DEFLATE)'
  WHEN 3 THEN 'ZSTD (SQL Server 2025+)'
  ELSE CONCAT('unassessed algorithm ', CAST(b.cfg AS varchar(20))) END,
 CASE WHEN b.cfg = b.iu THEN 'none'
  WHEN b.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 'algorithm selection advisory only: 1 is default MS_XPRESS, 0 is no explicit algorithm selection; this does not prove whether backups use compression or which algorithm a backup used; may be deliberate; monitor workload and test restore compatibility before changing'
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'backup compression algorithm') b
WHERE (b.iu <> 0 OR b.cfg <> 0)
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'backup compression algorithm') = 1
 AND b.iu BETWEEN b.lo AND b.hi AND b.cfg BETWEEN b.lo AND b.hi AND b.dyn IN (0, 1)
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: tempdb metadata memory-optimized or backup compression algorithm has no single valid sys.configurations row (NULL, outside its own minimum/maximum, or is_dynamic not 0 or 1)'
WHERE (((SELECT COUNT(*) FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized'
  AND CAST(value_in_use AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(value AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(is_dynamic AS int) IN (0, 1)) <> 1)
 AND NOT (COALESCE(CAST(SERVERPROPERTY('EngineEdition') AS int), 0) = 4
 AND COALESCE(CAST(SERVERPROPERTY('ProductVersion') AS varchar(128)), '') = '17.0.4025.3'
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized') = 0))
 OR (((SELECT COUNT(*) FROM sys.configurations WHERE name = 'backup compression algorithm') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'backup compression algorithm'
  AND CAST(value_in_use AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(value AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(is_dynamic AS int) IN (0, 1)) <> 1)
 AND (COALESCE(CAST(SERVERPROPERTY('ProductMajorVersion') AS int), 0) <> 15
  OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'backup compression algorithm') <> 0))
UNION ALL
SELECT 'tempdb metadata memory-optimized', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'not in this edition: tempdb metadata memory-optimized is absent on SQL Server Express 17.0.4025.3 (EngineEdition 4); that option is not judged; no feature use measured'
WHERE COALESCE(CAST(SERVERPROPERTY('EngineEdition') AS int), 0) = 4
 AND COALESCE(CAST(SERVERPROPERTY('ProductVersion') AS varchar(128)), '') = '17.0.4025.3'
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized') = 0
UNION ALL
SELECT '(sys.configurations)', 'absent', 'absent', 'absent', 'absent', 'absent', 'not on this version'
WHERE COALESCE(CAST(SERVERPROPERTY('ProductMajorVersion') AS int), 0) = 15
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'backup compression algorithm') = 0
ORDER BY 1""",
        "part": {"col": "value_in_use", "value": "absent",
                 "error": "partly judged: backup compression algorithm is not on this version of SQL Server; "
                          "only tempdb metadata memory-optimized was judged"},
        "absent_on": {"majors": [13, 14],
                      "error": "not on this version: tempdb metadata memory-optimized needs SQL Server 2019 "
                               "or later, and backup compression algorithm SQL Server 2022 or later"},
        "unjudged": {"col": "value_in_use", "value": "unknown", "details": True,
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "cols": ["option", "value_in_use", "configured", "in_use_detail", "configured_detail", "pending", "note"],
        "severity": "low",
        "fix": "Ask the owner why each option was selected; do not disable solely because it is listed. "
               "Memory-optimized tempdb metadata may improve metadata latch contention; monitor workload and "
               "memory consumption, and review version-specific feature limits before changing it. A static "
               "change needs an owner-planned service restart, not an immediate restart. For backup compression "
               "algorithm, 1 is default MS_XPRESS and 0 means no explicit algorithm selection (MS_XPRESS baseline); "
               "this does not prove whether backups use compression or which algorithm existing backups used. "
               "2 identifies Intel QAT (QAT_DEFLATE); verify supported platform, libraries and offload capability "
               "before choosing it. 3 identifies ZSTD (SQL Server 2025+); other in-range numbers are unassessed, "
               "not assumed to be QAT. Check the backup jobs and restore targets with their owners, monitor "
               "workload CPU and backup duration, and test restore compatibility on the intended restore servers "
               "before an owner-approved change. Record configured and in-use values first so they can be set "
               "back, change one option at a time in an agreed window, and follow the version-specific "
               "configuration instructions. The pending column follows is_dynamic: dynamic changes wait for "
               "RECONFIGURE, static changes for a service restart. This check reads only the two configuration "
               "rows, not feature usage, memory pressure, hardware capability or backup history.",
    },
    {
        # Server options 'column encryption enclave type' (SQL Server 2019 and later, Windows only; Learn
        # table: minimum 0, maximum 2, default 0, needs a Database Engine restart; 0 = no secure enclave,
        # 1 = virtualization-based security (VBS); Learn says SQL Server does not support Intel SGX
        # enclaves, so any other value is unassessed, never assumed to be SGX) and 'openrowset
        # auto_create_statistics' (seen on SQL Server 2022 and later builds; no Microsoft Learn page
        # documents it; 1 is the value new installs report, and the PolyBase performance page says SQL
        # Server 2022 and later create missing column statistics for OPENROWSET queries automatically and
        # synchronously). One row per option away from its default (enclave type not 0, openrowset
        # auto_create_statistics not 1) in use or configured, with both values, the default, decoded
        # details, whether a change waits for RECONFIGURE or a service restart (is_dynamic) and a
        # conditional note. The valid range is read from the minimum and maximum columns of each option's
        # own sys.configurations row, never hard-coded. Fail closed: no single 'openrowset
        # auto_create_statistics' row, more than one 'column encryption enclave type' row, a value outside
        # its own row's range (or a NULL minimum or maximum), or an is_dynamic other than 0 or 1 gives an
        # 'unknown' row, stored as a check error (not judged). 'column encryption enclave type' is
        # optional: Learn says it is Windows only, so a build without the row lists nothing for it. Reads
        # sys.configurations only (the reader already does; no new grant). It does not read
        # sys.dm_column_encryption_enclave, column encryption keys, attestation settings, OPENROWSET
        # queries or statistics.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/configure-column-encryption-enclave-type
        # https://learn.microsoft.com/sql/relational-databases/security/encryption/always-encrypted-enclaves
        # https://learn.microsoft.com/sql/relational-databases/polybase/polybase-performance
        # https://learn.microsoft.com/sql/database-engine/configure-windows/server-configuration-options-sql-server
        "id": "S75", "title": "Always Encrypted enclave type set, or OPENROWSET automatic statistics turned off",
        "area": "Configuration",
        "sql": """SELECT 'column encryption enclave type', CAST(e.iu AS varchar(20)), CAST(e.cfg AS varchar(20)), '0',
 CASE e.iu WHEN 0 THEN 'no secure enclave' WHEN 1 THEN 'VBS (virtualization-based security)'
  ELSE CONCAT('unassessed enclave type ', CAST(e.iu AS varchar(20))) END,
 CASE e.cfg WHEN 0 THEN 'no secure enclave' WHEN 1 THEN 'VBS (virtualization-based security)'
  ELSE CONCAT('unassessed enclave type ', CAST(e.cfg AS varchar(20))) END,
 CASE WHEN e.cfg = e.iu THEN 'none'
  WHEN e.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN e.iu = 0
   THEN 'no secure enclave in use; a configured enclave type is not in use yet'
  ELSE 'informational: an enclave type for Always Encrypted with secure enclaves is in use; this does not prove the enclave started (Microsoft says sys.dm_column_encryption_enclave then has exactly one row) or that any column uses it; client drivers must also turn on enclave computations, and Microsoft lists HGS attestation or no attestation for SQL Server VBS enclaves; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'column encryption enclave type') e
WHERE (e.iu <> 0 OR e.cfg <> 0)
 AND e.iu BETWEEN e.lo AND e.hi AND e.cfg BETWEEN e.lo AND e.hi AND e.dyn IN (0, 1)
UNION ALL
SELECT 'openrowset auto_create_statistics', CAST(o.iu AS varchar(20)), CAST(o.cfg AS varchar(20)), '1',
 CASE o.iu WHEN 0 THEN 'off' WHEN 1 THEN 'on' ELSE CONCAT('unassessed value ', CAST(o.iu AS varchar(20))) END,
 CASE o.cfg WHEN 0 THEN 'off' WHEN 1 THEN 'on' ELSE CONCAT('unassessed value ', CAST(o.cfg AS varchar(20))) END,
 CASE WHEN o.cfg = o.iu THEN 'none'
  WHEN o.dyn = 1 THEN 'configured value waits for RECONFIGURE'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN o.iu = 0
   THEN 'off in use: OPENROWSET queries over external files may then run without automatically created column statistics, which can give the optimizer poorer estimates; Microsoft Learn has no page for this option, so its exact scope is not documented; automatic creation is synchronous, so it may be off on purpose; may be deliberate'
  WHEN o.iu = 1 THEN 'on (1) in use; a configured value is not in use yet'
  ELSE 'unassessed value in use; Microsoft Learn has no page for this option; may be deliberate' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg, CAST(is_dynamic AS int) AS dyn,
  CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'openrowset auto_create_statistics') o
WHERE (o.iu <> 1 OR o.cfg <> 1)
 AND o.iu BETWEEN o.lo AND o.hi AND o.cfg BETWEEN o.lo AND o.hi AND o.dyn IN (0, 1)
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: openrowset auto_create_statistics has no single sys.configurations row, or column encryption enclave type has more than one, or a value is outside the minimum and maximum on its own row, or no is_dynamic 0 or 1'
WHERE (SELECT COUNT(*) FROM sys.configurations c1 WHERE c1.name = 'openrowset auto_create_statistics') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c2 WHERE c2.name = 'openrowset auto_create_statistics'
  AND CAST(c2.value_in_use AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.value AS bigint) BETWEEN CAST(c2.minimum AS bigint) AND CAST(c2.maximum AS bigint)
  AND CAST(c2.is_dynamic AS int) IN (0, 1)) <> 1
 OR (SELECT COUNT(*) FROM sys.configurations c3 WHERE c3.name = 'column encryption enclave type') > 1
 OR (SELECT COUNT(*) FROM sys.configurations c4 WHERE c4.name = 'column encryption enclave type')
  <> (SELECT COUNT(*) FROM sys.configurations c5 WHERE c5.name = 'column encryption enclave type'
  AND CAST(c5.value_in_use AS bigint) BETWEEN CAST(c5.minimum AS bigint) AND CAST(c5.maximum AS bigint)
  AND CAST(c5.value AS bigint) BETWEEN CAST(c5.minimum AS bigint) AND CAST(c5.maximum AS bigint)
  AND CAST(c5.is_dynamic AS int) IN (0, 1))
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "in_use_detail", "configured_detail",
                 "pending", "note"],
        # value_in_use is an integer on every real row, so 'unknown' there can only be the sentinel.
        "unjudged": {"col": "value_in_use", "value": "unknown",
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        "severity": "low",
        "fix": "Both settings may be deliberate, so ask the server owner why each listed option was set before "
               "changing anything, and do not change one only because it is listed. column encryption enclave "
               "type: it is informational. A nonzero value asks SQL Server to start a secure enclave for "
               "Always Encrypted with secure enclaves at startup (1 is VBS; SQL Server does not support Intel "
               "SGX enclaves, so other values are unassessed). Ask the owner which databases and applications "
               "use enclave computations, and check sys.dm_column_encryption_enclave (exactly one row means the "
               "enclave started) and the SQL Server error log. Do not set it to 0 while any application relies "
               "on enclave computations: those queries then fail. openrowset auto_create_statistics: Microsoft "
               "Learn has no page for this option, so treat its scope as undocumented. With 0, OPENROWSET "
               "queries over external files may run without automatically created column statistics; the "
               "owner may have turned it off to avoid the synchronous statistics creation delay. Ask which jobs "
               "query external files, compare their plans and run times, and test any change outside "
               "production first. To change an option, record the current value and value in use first so it "
               "can be set back, then in an agreed window run sp_configure '<option>', <value>; RECONFIGURE; "
               "and change one option at a time. The pending column says whether a configured value waits for "
               "RECONFIGURE or a service restart; Microsoft says an enclave type change takes effect only after "
               "a restart, so plan that with the owner. This check reads sys.configurations only: it does not "
               "read the enclave DMV, column encryption keys, attestation settings, OPENROWSET queries or "
               "statistics.",
    },
    {
        # Both options are static. No trace files, login statistics or user data are read.
        # https://learn.microsoft.com/sql/database-engine/configure-windows/c2-audit-mode-server-configuration-option
        # https://learn.microsoft.com/sql/database-engine/configure-windows/common-criteria-compliance-enabled-server-configuration-option
        # Missing-row edition diagnosis is limited to Express (EngineEdition 4),
        # ProductVersion 17.0.4025.3. Other builds/editions remain unknown.
        # https://learn.microsoft.com/en-us/sql/t-sql/functions/serverproperty-transact-sql
        # https://learn.microsoft.com/en-us/sql/sql-server/editions-and-components-of-sql-server-2025
        "id": "S76", "title": "C2 audit mode or Common Criteria enabled or pending",
        "area": "Security",
        "sql": """SELECT 'c2 audit mode', CAST(c.iu AS varchar(20)), CAST(c.cfg AS varchar(20)), '0', 'medium',
 CASE WHEN c.cfg = c.iu THEN 'none'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.iu = 0 THEN 'off (0) in use; configured on, not in use yet'
  ELSE 'on: deprecated C2 auditing writes audit records to trace files in the default data directory; if SQL Server cannot write the audit records it can shut down; review performance, storage and retention with the owner' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg,
 CAST(is_dynamic AS int) AS dyn, CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'c2 audit mode') c
WHERE (c.iu <> 0 OR c.cfg <> 0)
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'c2 audit mode') = 1
 AND c.iu BETWEEN c.lo AND c.hi AND c.cfg BETWEEN c.lo AND c.hi AND c.dyn = 0
UNION ALL
SELECT 'common criteria compliance enabled', CAST(c.iu AS varchar(20)), CAST(c.cfg AS varchar(20)), '0', 'low',
 CASE WHEN c.cfg = c.iu THEN 'none'
  ELSE 'configured value waits for a service restart (static option)' END,
 CASE WHEN c.iu = 0 THEN 'off (0) in use; configured on, not in use yet'
  ELSE 'on: Common Criteria changes residual information protection, login statistics and permission precedence (table-level DENY overrides column-level GRANT); may be required by policy; this setting alone does not prove compliance or security' END
FROM (SELECT CAST(value_in_use AS bigint) AS iu, CAST(value AS bigint) AS cfg,
 CAST(is_dynamic AS int) AS dyn, CAST(minimum AS bigint) AS lo, CAST(maximum AS bigint) AS hi
 FROM sys.configurations WHERE name = 'common criteria compliance enabled') c
WHERE (c.iu <> 0 OR c.cfg <> 0)
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'common criteria compliance enabled') = 1
 AND c.iu BETWEEN c.lo AND c.hi AND c.cfg BETWEEN c.lo AND c.hi AND c.dyn = 0
UNION ALL
SELECT '(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'unknown: no single valid row for each C2 and Common Criteria option, values outside their own minimum and maximum, or invalid static metadata'
WHERE (((SELECT COUNT(*) FROM sys.configurations WHERE name = 'common criteria compliance enabled') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'common criteria compliance enabled'
  AND CAST(value_in_use AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(value AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(is_dynamic AS int) = 0) <> 1)
 AND NOT (COALESCE(CAST(SERVERPROPERTY('EngineEdition') AS int), 0) = 4
 AND COALESCE(CAST(SERVERPROPERTY('ProductVersion') AS varchar(128)), '') = '17.0.4025.3'
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'common criteria compliance enabled') = 0))
 OR ((SELECT COUNT(*) FROM sys.configurations WHERE name = 'c2 audit mode') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'c2 audit mode'
  AND CAST(value_in_use AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(value AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
  AND CAST(is_dynamic AS int) = 0) <> 1)
UNION ALL
SELECT 'common criteria compliance enabled', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown',
 'not in this edition: common criteria compliance enabled is absent on SQL Server Express 17.0.4025.3 (EngineEdition 4); that option is not judged; no feature use measured'
WHERE COALESCE(CAST(SERVERPROPERTY('EngineEdition') AS int), 0) = 4
 AND COALESCE(CAST(SERVERPROPERTY('ProductVersion') AS varchar(128)), '') = '17.0.4025.3'
 AND (SELECT COUNT(*) FROM sys.configurations WHERE name = 'common criteria compliance enabled') = 0
ORDER BY 1""",
        "cols": ["option", "value_in_use", "configured", "default_value", "concern", "pending", "note"],
        "unjudged": {"col": "value_in_use", "value": "unknown", "details": True,
                     "error": "not judged: required sys.configurations rows are missing or invalid; edition or build "
                              "differences are possible; login permissions are not diagnosed"},
        # Reports and comparisons split S76 by exact option identity: C2 medium,
        # Common Criteria low. Check-level errors retain the medium fallback.
        "severity": "medium",
        "fix": "Ask the server and security policy owners why each option is set; do not automatically disable "
               "either one because it is listed. The concern column rates C2 medium and Common Criteria low "
               "informational, not a compliance verdict. C2 is deprecated: it writes audit records to trace "
               "files in the default data directory, and SQL Server can shut down if it cannot write those "
               "records, including when the volume fills. Review performance, storage capacity, monitoring "
               "and retention first; do not delete audit evidence to make room without the policy owner. "
               "Plan an owner-approved migration to SQL Server Audit, or to a policy-required Common Criteria "
               "configuration, testing required event coverage and retention rather than assuming either is "
               "a drop-in replacement. Common Criteria may be required by policy: residual information "
               "protection overwrites memory before reuse and can slow performance; login statistics become "
               "available; table-level DENY takes precedence over column-level GRANT (the reverse applies "
               "when this option is off). Test application permissions and workload impact with their owners "
               "before changing it. This setting alone does not prove compliance or security; review the "
               "Microsoft certification guidance, supported edition, platform and additional required scripts "
               "with the policy owner, not as automatic remediation. Record configured and in-use values "
               "before any owner-approved change and plan the service restart both static options require. "
               "A mismatch means pending restart, not proof that a configured value is active. This check "
               "reads sys.configurations only, not trace files, audit delivery, retention, login statistics, "
               "effective permissions or certification requirements.",
    },
    {
        # Post-quantum context (docs/checks.md). Only two verdicts exist. NOT POSSIBLE comes from
        # the SQL Server version or from 2022 on Linux, never from the Windows build in @@VERSION,
        # which can differ from the operating system. Every input is tested with IS NULL first, so
        # a missing value can never fall through to a negative verdict.
        # https://learn.microsoft.com/sql/relational-databases/security/networking/tls-1-3
        # https://learn.microsoft.com/sql/relational-databases/security/networking/tds-8
        # https://learn.microsoft.com/security/saf/foundations/tls-1-3
        # https://learn.microsoft.com/windows/release-health/windows-server-release-info
        "id": "S77", "title": "Hybrid post-quantum TLS: not possible on this version or platform, or unknown",
        "area": "Security",
        "sql": """SELECT CAST(o.major AS varchar(4)), ISNULL(CAST(b.build AS varchar(10)), 'unknown'),
 CASE
  WHEN o.edition IS NULL OR o.edition NOT IN (2, 3, 4) OR o.major IS NULL THEN 'UNKNOWN: edition or version not assessed'
  WHEN o.major < 16 THEN 'NOT POSSIBLE: SQL Server older than 2022 has no TLS 1.3'
  WHEN o.banner LIKE N'%on Linux%' AND o.major = 16 THEN 'NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3'
  WHEN o.banner LIKE N'%on Linux%' THEN 'UNKNOWN: Linux TLS library settings are not visible'
  WHEN o.banner LIKE N'%on Windows%' AND b.build IN (14393, 17763, 20348) THEN 'UNKNOWN: reported Windows Server build has no hybrid groups, confirm the OS on the host'
  ELSE 'UNKNOWN: update level, enabled groups and negotiated group are not visible'
 END
FROM (SELECT CAST(SERVERPROPERTY('EngineEdition') AS int) AS edition,
  CAST(SERVERPROPERTY('ProductMajorVersion') AS int) AS major, @@VERSION AS banner) o
CROSS APPLY (SELECT NULLIF(CHARINDEX(N'(Build ', o.banner), 0) + 7 AS s) p
CROSS APPLY (SELECT TRY_CAST(SUBSTRING(o.banner, p.s, NULLIF(CHARINDEX(N':', o.banner, p.s), 0) - p.s) AS int) AS build) b""",
        "cols": ["major_version", "reported_windows_build", "verdict"], "severity": "info",
        "note": "NOT POSSIBLE: this SQL Server version or platform has no TLS 1.3, so it cannot use hybrid "
                "post-quantum TLS. UNKNOWN: this check cannot tell. T-SQL does not show the TLS version, the "
                "enabled groups or the negotiated group of a connection. The Windows build comes from "
                "@@VERSION and may differ from the operating system.",
    },
    {
        # protocol_version is shown as stored: Microsoft does not document which value means TDS 8.0.
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-objects/sys-dm-exec-connections-transact-sql
        "id": "S78", "title": "Current T-SQL connections: protocol value, encryption and transport",
        "area": "Security",
        "sql": """SELECT CONVERT(varchar(10), CONVERT(binary(4), protocol_version), 1), encrypt_option, net_transport, COUNT(*)
FROM sys.dm_exec_connections
WHERE protocol_type = 'TSQL'
GROUP BY protocol_version, encrypt_option, net_transport""",
        "cols": ["protocol_version", "encrypt_option", "transport", "connections"], "severity": "info",
        "note": "A snapshot of current connections, this collector's own included. protocol_version is shown "
                "as stored and is not translated to a TDS version. encrypt_option says whether a connection "
                "is encrypted, not which TLS version or key exchange group it used.",
    },
    {**PUBLIC_KEYS, "id": "S79", "title": "Certificates and asymmetric keys in master",
     "sql": PUBLIC_KEYS["sql"].replace("DB_NAME()", "N'master'")},
]

DB_CHECKS = [
    {
        "id": "D01", "title": "Large heaps (tables without a clustered index)", "area": "Schema",
        "sql": """SELECT SCHEMA_NAME(t.schema_id) + '.' + t.name, SUM(p.rows)
FROM sys.tables t JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id = 0
WHERE t.is_ms_shipped = 0
GROUP BY t.schema_id, t.name HAVING SUM(p.rows) >= 10000""",
        "cols": ["table", "rows"], "severity": "medium",
        "fix": "Review with the table owner first: some heaps are intentional (staging, bulk-load or "
               "insert-only tables). If a clustered index is wanted, pick a narrow, ever-increasing key, test "
               "it against the real workload, check disk and log space, and create it in an approved "
               "maintenance window: it rewrites the table and rebuilds every nonclustered index, and an "
               "offline build blocks access to the table.",
    },
    {
        "id": "D02", "title": "Duplicate indexes (same key columns)", "area": "Schema",
        "sql": """;WITH k AS (
 SELECT i.object_id, i.index_id, i.name,
  STUFF((SELECT ',' + CAST(ic.column_id AS varchar(10)) + CASE ic.is_descending_key WHEN 1 THEN 'd' ELSE '' END
         FROM sys.index_columns ic WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
         ORDER BY ic.key_ordinal FOR XML PATH('')), 1, 1, '') AS keycols
 FROM sys.indexes i JOIN sys.tables t ON t.object_id = i.object_id
 WHERE t.is_ms_shipped = 0 AND i.index_id > 0 AND i.is_hypothetical = 0)
SELECT OBJECT_SCHEMA_NAME(a.object_id) + '.' + OBJECT_NAME(a.object_id), a.name, b.name, a.keycols
FROM k a JOIN k b ON a.object_id = b.object_id AND a.keycols = b.keycols AND a.index_id < b.index_id""",
        "cols": ["table", "index_a", "index_b", "key_column_ids"], "severity": "medium",
        "fix": "Potential duplicates: the keys match, but INCLUDE columns, filters and uniqueness are not compared. Never drop unique indexes or indexes backing PRIMARY KEY or UNIQUE constraints as part of this cleanup. Compare the full definitions and usage, check index hints that name either index, and obtain owner approval before removing any other index. Each extra index adds overhead to inserts, deletes and key updates.",
    },
    {
        "id": "D03", "title": "Left-prefix overlapping indexes", "area": "Schema",
        "sql": """;WITH k AS (
 SELECT i.object_id, i.index_id, i.name, i.is_unique,
  STUFF((SELECT ',' + CAST(ic.column_id AS varchar(10))
         FROM sys.index_columns ic WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
         ORDER BY ic.key_ordinal FOR XML PATH('')), 1, 1, '') AS keycols
 FROM sys.indexes i JOIN sys.tables t ON t.object_id = i.object_id
 WHERE t.is_ms_shipped = 0 AND i.index_id > 1 AND i.is_hypothetical = 0)
SELECT OBJECT_SCHEMA_NAME(a.object_id) + '.' + OBJECT_NAME(a.object_id), a.name, b.name
FROM k a JOIN k b ON a.object_id = b.object_id AND a.index_id <> b.index_id
 AND b.keycols LIKE a.keycols + ',%' AND a.is_unique = 0""",
        "cols": ["table", "narrower_index", "covered_by"], "severity": "low",
        "fix": "Potential overlap: the wider index can often serve seeks that use the narrower one, but INCLUDE columns and filters are not compared. Never drop unique indexes or indexes backing PRIMARY KEY or UNIQUE constraints as part of this cleanup. Compare the full definitions and usage, check index hints that name either index, and obtain owner approval before removing any other index.",
    },
    {
        "id": "D04", "title": "Untrusted foreign keys / check constraints", "area": "Schema",
        "sql": """SELECT OBJECT_SCHEMA_NAME(parent_object_id) + '.' + OBJECT_NAME(parent_object_id), name, 'FK'
FROM sys.foreign_keys WHERE is_not_trusted = 1 AND is_disabled = 0
UNION ALL
SELECT OBJECT_SCHEMA_NAME(parent_object_id) + '.' + OBJECT_NAME(parent_object_id), name, 'CHECK'
FROM sys.check_constraints WHERE is_not_trusted = 1 AND is_disabled = 0""",
        "cols": ["table", "constraint", "kind"], "severity": "low",
        "fix": "Re-validate WITH CHECK CHECK CONSTRAINT in a change window so the optimizer can trust it.",
    },
    {
        "id": "D05", "title": "Write-only indexes (writes, no reads since startup)", "area": "Schema",
        "sql": """SELECT OBJECT_SCHEMA_NAME(i.object_id) + '.' + OBJECT_NAME(i.object_id), i.name,
 s.user_updates, s.user_seeks + s.user_scans + s.user_lookups
FROM sys.indexes i
JOIN sys.dm_db_index_usage_stats s ON s.object_id = i.object_id AND s.index_id = i.index_id AND s.database_id = DB_ID()
WHERE i.index_id > 1 AND i.is_primary_key = 0 AND i.is_unique_constraint = 0
  AND OBJECTPROPERTY(i.object_id, 'IsMsShipped') = 0
  AND s.user_seeks + s.user_scans + s.user_lookups = 0 AND s.user_updates > 0""",
        "cols": ["table", "index", "writes", "reads"], "severity": "low",
        "fix": "Zero recorded reads do not prove an index is unnecessary. Never drop unique indexes or indexes backing PRIMARY KEY or UNIQUE constraints as part of this cleanup. Observe usage over a full business cycle of uptime (month-end included), accounting for usage-counter resets. Compare the full definitions, including INCLUDE columns and filters, check index hints that name the index, and obtain owner approval before removing any other index.",
    },
    {
        "id": "D06", "title": "Database file sizes", "area": "Inventory",
        "sql": """SELECT name, type_desc, size/128, CASE max_size WHEN -1 THEN 'unlimited' ELSE CAST(max_size/128 AS varchar(20)) END
FROM sys.database_files""",
        "cols": ["file", "type", "size_mb", "max_mb"], "severity": "info",
    },
    {
        # Orphaned users: a login-based user whose SID has no login in sys.server_principals.
        # Same test as Microsoft Learn "Troubleshoot orphaned users" (authentication_type_desc
        # = 'INSTANCE'); contained users (DATABASE) and users WITHOUT LOGIN (NONE) are skipped.
        # Readable with VIEW ANY DEFINITION; runs in user databases only.
        "id": "D07", "title": "Orphaned database users (no matching login)", "area": "Security",
        "sql": """SELECT TOP (50) dp.name, dp.type_desc
FROM sys.database_principals dp
LEFT JOIN sys.server_principals sp ON sp.sid = dp.sid
WHERE sp.sid IS NULL AND dp.authentication_type_desc = 'INSTANCE'
  AND dp.principal_id > 4
ORDER BY dp.name""",
        "cols": ["user", "type"], "severity": "low",
        "fix": "For each user, map it to the right login with ALTER USER <user> WITH LOGIN = <login>. "
               "Check schemas and all other owned securables (including roles, certificates and keys), "
               "permissions for which the user is the grantor, and EXECUTE AS use before considering a drop. "
               "If any exist, or you cannot verify these dependencies and application use, leave the user unchanged. "
               "Only if nobody needs it, it owns no schema or other securable, and none of those dependencies "
               "exist may you drop the user as a separately approved, tested change. If it owns a schema, leave it in "
               "place: do not change the owner or drop anything as part of this cleanup. Changing a schema "
               "owner drops every permission on the schema itself and on objects in it that have no explicit "
               "owner (grants, denies and grant options), so treat it as a separate, tested change that "
               "records those permissions first, restores them after, and checks application access. "
               "Do not use the deprecated sp_change_users_login. Built-in users (dbo, guest, "
               "INFORMATION_SCHEMA, sys) are not listed. Windows users are not listed (they can still get in "
               "through a Windows group login).",
    },
    {
        # guest with CONNECT lets every login without its own user enter the database as guest.
        # User databases only (the runner skips master, tempdb, msdb and model). Granted or
        # granted WITH GRANT OPTION ('G', 'W') counts; an explicit DENY does not. guest is
        # always principal_id 2, so a case-sensitive database collation cannot hide it.
        "id": "D08", "title": "guest user can connect (CONNECT granted)", "area": "Security",
        "sql": """SELECT dp.name, p.state_desc
FROM sys.database_permissions p
JOIN sys.database_principals dp ON dp.principal_id = p.grantee_principal_id
WHERE p.class = 0 AND p.type = 'CO' AND p.state IN ('G', 'W') AND p.grantee_principal_id = 2""",
        "cols": ["user", "state"], "severity": "medium",
        "fix": "Run REVOKE CONNECT FROM guest in this database (Microsoft's best-practice rule for user "
               "databases), after you confirm no application relies on guest access. Logins that need "
               "the database then get their own database user and roles.",
    },
    {
        # sys.dm_db_log_info: one row per virtual log file (VLF) of the current database
        # (SQL Server 2016 SP2 and later). Needs VIEW SERVER STATE, or VIEW DATABASE
        # PERFORMANCE STATE on SQL Server 2022+. Many VLFs, from many small log growths,
        # slow startup, restore and backup. Microsoft logs error 9017 at 10,000 VLFs
        # (2012+); this kit flags earlier, above 1,000, a common DBA rule of thumb.
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-db-log-info-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/errors-events/mssqlserver-9017-database-engine-error
        "id": "D09", "title": "Too many virtual log files (VLFs > 1000)", "area": "Configuration",
        "sql": """SELECT COUNT(li.vlf_sequence_number), CAST(SUM(li.vlf_size_mb) AS decimal(12,1))
FROM sys.dm_db_log_info(DB_ID()) li
HAVING COUNT(li.vlf_sequence_number) > 1000""",
        "cols": ["vlf_count", "log_mb"], "severity": "low",
        "fix": "Plan this with the database owner as an approved maintenance change. Check first for "
               "availability groups, log shipping, replication or mirroring, and keep the log-backup chain: "
               "in FULL recovery take a normal log backup (never switch to SIMPLE just to shrink, which "
               "breaks the chain); in SIMPLE run a CHECKPOINT. Then, in a quiet window, shrink the log file "
               "and grow it back to the size it really needs in one or a few large steps "
               "(ALTER DATABASE ... MODIFY FILE (NAME = ..., SIZE = ...)). Set a fixed growth in MB, not "
               "a tiny or percent growth, so it does not come back. Check the VLF count again after.",
    },
    {
        # sys.databases.log_reuse_wait_desc: reason recorded at the last checkpoint.
        # NOTHING and CHECKPOINT are routine; any other value (LOG_BACKUP, ACTIVE_TRANSACTION,
        # REPLICATION, AVAILABILITY_REPLICA, ...) can make the log grow until it is full
        # (error 9002). It is a point-in-time value: a short ACTIVE_TRANSACTION can be normal.
        # https://learn.microsoft.com/sql/relational-databases/logs/the-transaction-log-sql-server
        "id": "D10", "title": "Log space held (log_reuse_wait_desc not NOTHING/CHECKPOINT)",
        "area": "Recoverability",
        "sql": """SELECT d.log_reuse_wait_desc, d.recovery_model_desc
FROM sys.databases d
WHERE d.database_id = DB_ID() AND d.log_reuse_wait_desc NOT IN ('NOTHING', 'CHECKPOINT')""",
        "cols": ["log_reuse_wait", "recovery_model"], "severity": "medium",
        "fix": "Act on the reason shown. LOG_BACKUP: schedule regular log backups (see S03). Switching to "
               "SIMPLE recovery is a DBA decision for the whole recovery plan: it breaks the log-backup "
               "chain and is not allowed with log shipping, availability groups or mirroring. ACTIVE_TRANSACTION: find the long open transaction "
               "(sys.dm_tran_database_transactions) and have its owner commit or end it. REPLICATION or "
               "AVAILABILITY_REPLICA: check that the log reader or secondary is running and caught up. "
               "Short REPLICATION or AVAILABILITY_REPLICA waits, LOG_SCAN and DATABASE_SNAPSHOT_CREATION can be "
               "normal. This is the reason recorded at the last checkpoint, not a measure of log pressure: "
               "run the check again to see if the reason stays.",
    },
    {
        # sys.database_query_store_options: one row for the current database (SQL Server
        # 2016+). Needs VIEW DATABASE STATE (2016-2019) or VIEW DATABASE PERFORMANCE STATE
        # (2022+); VIEW SERVER STATE covers both. Flags Query Store OFF (0), READ_ONLY (1)
        # or ERROR (3), and any desired_state that differs from actual_state (Query Store
        # can switch to READ_ONLY on its own, e.g. at its size limit). READ_WRITE (2) and a
        # requested READ_CAPTURE_SECONDARY (4, Query Store for secondary replicas) pass.
        # https://learn.microsoft.com/sql/relational-databases/system-catalog-views/sys-database-query-store-options-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/performance/best-practice-with-the-query-store#Verify
        "id": "D11", "title": "Query Store OFF, READ_ONLY, ERROR or actual mode differs from requested",
        "area": "Configuration",
        "sql": """SELECT q.desired_state_desc, q.actual_state_desc, q.readonly_reason,
 CONCAT(
  CASE WHEN q.readonly_reason & 1 <> 0 THEN 'database read-only; ' ELSE '' END,
  CASE WHEN q.readonly_reason & 2 <> 0 THEN 'single-user; ' ELSE '' END,
  CASE WHEN q.readonly_reason & 4 <> 0 THEN 'emergency mode; ' ELSE '' END,
  CASE WHEN q.readonly_reason & 8 <> 0 THEN 'secondary replica; ' ELSE '' END,
  CASE WHEN q.readonly_reason & 65536 <> 0 THEN 'size limit reached; ' ELSE '' END,
  CASE WHEN q.readonly_reason & 131072 <> 0 THEN 'statement-count memory limit; ' ELSE '' END,
  CASE WHEN q.readonly_reason & 262144 <> 0 THEN 'pending-persistence memory limit (temporary); ' ELSE '' END,
  CASE WHEN q.readonly_reason & 524288 <> 0 THEN 'database disk-size limit; ' ELSE '' END,
  CASE WHEN q.readonly_reason & ~983055 <> 0
       THEN CONCAT('unknown bits ', q.readonly_reason & ~983055, '; ') ELSE '' END) AS readonly_detail,
 q.current_storage_size_mb, q.max_storage_size_mb
FROM sys.database_query_store_options q
WHERE q.actual_state IN (0, 1, 3) OR q.desired_state <> q.actual_state""",
        "cols": ["desired_state", "actual_state", "readonly_reason", "readonly_detail", "storage_mb", "max_storage_mb"],
        "severity": "low",
        "fix": ("Agree any change with the database owner first. OFF: Query Store is off by default before "
                "SQL Server 2022, and restored or upgraded databases keep their old setting; to start capture "
                "run `ALTER DATABASE [name] SET QUERY_STORE = ON (OPERATION_MODE = READ_WRITE)` and watch the "
                "overhead. READ_ONLY when READ_WRITE was requested: the readonly_detail column decodes every "
                "bit of readonly_reason. Database read-only, single-user, emergency and secondary replica can "
                "be expected: do not change them just to restart capture. Size limit reached: check free disk "
                "first, then the owner may raise MAX_STORAGE_SIZE_MB and keep SIZE_BASED_CLEANUP_MODE = AUTO. "
                "Statement-count or pending-persistence memory limit: often temporary; check again later "
                "before changing anything. Database disk-size limit: the database itself is full, a capacity "
                "question for the owner. Unknown bits: look them up in Microsoft's "
                "sys.database_query_store_options page before acting. Set OPERATION_MODE = READ_WRITE again "
                "only when no remaining reason is an expected state of the database. READ_ONLY on request: "
                "someone chose it, so ask before changing it. ERROR: set OPERATION_MODE = READ_WRITE and "
                "check again; on SQL Server 2017+ Microsoft names sp_query_store_consistency_check. Do not "
                "run SET QUERY_STORE CLEAR or CLEAR ALL as routine cleanup: it deletes the captured history "
                "that forced plans and Query Store hints rely on, so treat it as a separate owner decision."),
    },
    {
        # Statistics health of the current database, three kinds of row:
        # 1. AUTO_UPDATE_STATISTICS OFF (sys.databases.is_auto_update_stats_on = 0): plans keep
        #    using out-of-date statistics until someone updates them by hand.
        # 2. 'not readable': sys.dm_db_stats_properties returns an EMPTY rowset (no error) when
        #    the login may not view a statistics object, so a missing row is counted and shown,
        #    never read as healthy. Needs SELECT on the statistics columns, table ownership,
        #    db_owner or db_ddladmin (Microsoft Learn, Permissions).
        # 3. 'stale': user-table statistics last updated more than 7 server-local calendar days
        #    ago whose modification_counter has reached Microsoft's SQL Server 2016+ (compat 130)
        #    auto-update threshold for the row count at that update: 500 for <= 500 rows, else
        #    MIN(500 + 0.20 * n, SQRT(1000 * n)). Below compatibility 130 the engine waits for
        #    500 + 20 %, so D12 uses that there; trace flag 2371 (which lowers it) is not read,
        #    so on such a database D12 can only under-report, never flag early.
        #    last_updated NULL (empty table, no statistics blob) is skipped; memory-optimized
        #    tables are skipped (their counter has a different meaning); indexed views are not read.
        # https://learn.microsoft.com/sql/relational-databases/system-dynamic-management-views/sys-dm-db-stats-properties-transact-sql
        # https://learn.microsoft.com/sql/relational-databases/statistics/statistics#auto_update_statistics-option
        "id": "D12", "title": "Stale statistics (7 days, past auto-update threshold) or AUTO_UPDATE_STATISTICS OFF",
        "area": "Performance",
        "sql": """;WITH st AS (
 SELECT t.schema_id, t.name AS table_name, s.name AS stats_name, s.no_recompute,
  p.stats_id AS p_stats_id, p.last_updated, p.rows AS stats_rows, p.modification_counter
 FROM sys.tables t
 JOIN sys.stats s ON s.object_id = t.object_id
 OUTER APPLY sys.dm_db_stats_properties(s.object_id, s.stats_id) p
 WHERE t.is_ms_shipped = 0 AND t.is_memory_optimized = 0)
SELECT TOP (50) x.issue, x.table_name, x.stats_name, x.last_updated, x.stats_rows, x.modifications
FROM (
 SELECT 0 AS ord, CAST(0 AS bigint) AS sort_mods, 'AUTO_UPDATE_STATISTICS OFF' AS issue, '' AS table_name,
  '' AS stats_name, '' AS last_updated, '' AS stats_rows, '' AS modifications
 FROM sys.databases d WHERE d.database_id = DB_ID() AND d.is_auto_update_stats_on = 0
 UNION ALL
 SELECT 1, CAST(0 AS bigint), 'statistics not readable by this login', '', '', '',
  CAST(COUNT(st.stats_name) AS varchar(20)), ''
 FROM st WHERE st.p_stats_id IS NULL HAVING COUNT(st.stats_name) > 0
 UNION ALL
 SELECT 2, st.modification_counter,
  CASE WHEN st.no_recompute = 1 THEN 'stale (NORECOMPUTE)' ELSE 'stale' END,
  SCHEMA_NAME(st.schema_id) + '.' + st.table_name, st.stats_name,
  CONVERT(varchar(19), st.last_updated, 120), CAST(st.stats_rows AS varchar(20)),
  CAST(st.modification_counter AS varchar(20))
 FROM st
 WHERE st.p_stats_id IS NOT NULL AND st.last_updated IS NOT NULL AND st.stats_rows IS NOT NULL
  AND st.last_updated < DATEADD(day, -7, GETDATE())
  AND st.modification_counter >= CASE WHEN st.stats_rows <= 500 THEN 500
   WHEN (SELECT d.compatibility_level FROM sys.databases d WHERE d.database_id = DB_ID()) < 130
    THEN 500 + 0.20 * st.stats_rows
   WHEN 500 + 0.20 * st.stats_rows < SQRT(1000.0 * st.stats_rows) THEN 500 + 0.20 * st.stats_rows
   ELSE SQRT(1000.0 * st.stats_rows) END
) x
ORDER BY x.ord, x.sort_mods DESC, x.table_name, x.stats_name""",
        "cols": ["issue", "table", "statistic", "last_updated", "rows_at_update", "modifications"],
        # The report names each database where this row appears and how many statistics
        # were skipped (column 4 holds the count), so partial coverage is never read as full.
        "partial_marker": "statistics not readable by this login", "partial_count_col": 4,
        "severity": "low",
        "fix": ("Agree any change with the database owner first. AUTO_UPDATE_STATISTICS OFF: ask why; some "
                "vendor applications or maintenance jobs manage statistics themselves. If nothing updates them on "
                "a schedule and the vendor does not require OFF, run `ALTER DATABASE [name] SET "
                "AUTO_UPDATE_STATISTICS ON` in a change window. Stale: with automatic updates ON, statistics "
                "past the threshold are only refreshed when a query compiles against them, so a stale row can be "
                "harmless if nothing reads it; check whether slow queries use the table first. To refresh one, "
                "run `UPDATE STATISTICS [schema].[table] ([statistic])` in a quiet window: it reads the table "
                "(FULLSCAN reads every row), and plans that use it recompile, which can change them for better "
                "or worse; there is no undo for a statistics update. Stale (NORECOMPUTE): someone turned "
                "automatic updates off for that statistic on purpose; ask before you change it, because an "
                "update without NORECOMPUTE turns them back on. Not readable: this login may not view those "
                "statistics (it needs SELECT on the columns, table ownership, db_owner or db_ddladmin), so the "
                "result is unknown, not clean; do not add the reader to db_owner or db_ddladmin just for this "
                "check. A top-50 list is not a full inventory."),
    },
    {"id": "D13", "title": "Certificates and asymmetric keys", **PUBLIC_KEYS},
]

# Privilege probe: read-only functions only. The runner refuses to run when the
# login holds any of these, because then "read-only" would rest on our code alone.
PRIV_PROBE = {
    "id": "P01", "title": "Login privilege probe",
    "sql": """SELECT IS_SRVROLEMEMBER('sysadmin'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'CONTROL SERVER'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY LOGIN'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER SETTINGS'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY DATABASE'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'CREATE ANY DATABASE'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'SELECT ALL USER SECURABLES'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'IMPERSONATE ANY LOGIN'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY CONNECTION'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER SERVER STATE'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY LINKED SERVER'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY CREDENTIAL'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY SERVER ROLE'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ADMINISTER BULK OPERATIONS'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'SHUTDOWN'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER TRACE'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY EVENT SESSION'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY ENDPOINT'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER RESOURCES'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY AVAILABILITY GROUP'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY SERVER AUDIT'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY EVENT NOTIFICATION'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'EXTERNAL ACCESS ASSEMBLY'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'UNSAFE ASSEMBLY'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'AUTHENTICATE SERVER'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE'),
 HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION')""",
    "cols": ["sysadmin", "control_server", "alter_any_login", "alter_settings", "alter_any_database",
             "create_any_database", "select_all_user_securables", "impersonate_any_login", "alter_any_connection",
             "alter_server_state", "alter_any_linked_server", "alter_any_credential", "alter_any_server_role",
             "administer_bulk_operations", "shutdown", "alter_trace", "alter_any_event_session",
             "alter_any_endpoint", "alter_resources", "alter_any_availability_group", "alter_any_server_audit",
             "alter_any_event_notification", "external_access_assembly", "unsafe_assembly", "authenticate_server",
             "view_server_state", "view_any_definition"],
}
TOO_POWERFUL = ("sysadmin", "control_server", "alter_any_login", "alter_settings", "alter_any_database",
                "create_any_database", "select_all_user_securables", "impersonate_any_login", "alter_any_connection",
                "alter_server_state", "alter_any_linked_server", "alter_any_credential", "alter_any_server_role",
                "administer_bulk_operations", "shutdown", "alter_trace", "alter_any_event_session",
                "alter_any_endpoint", "alter_resources", "alter_any_availability_group", "alter_any_server_audit",
                "alter_any_event_notification", "external_access_assembly", "unsafe_assembly", "authenticate_server")

# Per-database probe, run in master, msdb and each user database before any check
# there. Any 1 = the login can change that database (owner, writer, DDL or security
# role, an msdb Agent/Mail/SSIS role, a database-wide write permission, or a write,
# execute or alter grant on any non-system object), so the runner refuses unless
# overridden. Roles that do not exist in a database count as 0.
DB_PRIV_PROBE = {
    "id": "P02", "title": "Database privilege probe",
    "sql": """SELECT ISNULL(IS_ROLEMEMBER('db_owner'), 0), ISNULL(IS_ROLEMEMBER('db_datawriter'), 0),
 ISNULL(IS_ROLEMEMBER('db_ddladmin'), 0), ISNULL(IS_ROLEMEMBER('db_securityadmin'), 0),
 ISNULL(IS_ROLEMEMBER('db_accessadmin'), 0),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CONTROL'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'ALTER'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'INSERT'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'UPDATE'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'DELETE'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'TAKE OWNERSHIP'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'EXECUTE'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'ALTER ANY USER'),
 HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'ALTER ANY ROLE'),
 ISNULL(IS_ROLEMEMBER('SQLAgentOperatorRole'), 0) | ISNULL(IS_ROLEMEMBER('SQLAgentUserRole'), 0)
  | ISNULL(IS_ROLEMEMBER('DatabaseMailUserRole'), 0) | ISNULL(IS_ROLEMEMBER('db_ssisadmin'), 0)
  | ISNULL(IS_ROLEMEMBER('db_ssisoperator'), 0),
 CASE WHEN EXISTS (
  SELECT 1 FROM sys.database_permissions p
  LEFT JOIN sys.all_objects o ON p.class = 1 AND o.object_id = p.major_id
  WHERE p.state IN ('G', 'W') AND p.class IN (1, 3, 4, 5, 6, 10, 24, 25)
    AND p.type IN ('IN', 'UP', 'DL', 'EX', 'AL', 'CL', 'TO', 'IM')
    AND NOT (p.class = 1 AND ISNULL(o.is_ms_shipped, 0) = 1)
    AND NOT (p.class = 1 AND ISNULL(OBJECT_SCHEMA_NAME(p.major_id), '') IN ('sys', 'INFORMATION_SCHEMA'))
    AND NOT (p.class = 3 AND p.major_id IN (SCHEMA_ID('sys'), SCHEMA_ID('INFORMATION_SCHEMA')))
    AND (p.grantee_principal_id = DATABASE_PRINCIPAL_ID()
         OR ISNULL(IS_ROLEMEMBER(USER_NAME(p.grantee_principal_id)), 0) = 1)
 ) THEN 1 ELSE 0 END""",
    "cols": ["db_owner", "db_datawriter", "db_ddladmin", "db_securityadmin", "db_accessadmin", "control",
             "alter", "insert", "update", "delete", "take_ownership", "execute", "alter_any_user",
             "alter_any_role", "msdb_agent_mail_ssis_role", "object_or_schema_write_grant"],
}
# System databases probed with DB_PRIV_PROBE before anything runs (tempdb: everyone can write there).
PROBE_SYSTEM_DBS = ("master", "msdb", "model")
