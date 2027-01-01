# SQL Server 2017 end of support: what to check on the old server first

Support for SQL Server 2017
[ends on 12 October 2027](https://learn.microsoft.com/en-us/lifecycle/end-of-support/end-of-support-2027).
Before you plan the move, find out what state the old server is in. Backups that nobody has restored,
jobs that already fail and logins that exist only on that server are easier to deal with now than on the
night of the move.

This page covers which build you have, what ends on that date, your choices, and what to check. Three
queries are printed in full, so you can start without any tool. Codes such as S23 are check ids of
[sql-healthcheck-kit](../README.md), our free read-only tool with 84 checks
([all of them are listed here](checks.md)). It looks at a server before a move. It doesn't move anything.

We read the Microsoft pages linked here on 31 December 2026. Dates and offers can change, so open the
link before you decide.

## Which version and build do you have?

This is the kit's S01 query. On 2017 it needs the
[`VIEW SERVER STATE` permission](https://learn.microsoft.com/en-us/sql/relational-databases/system-dynamic-management-views/sys-dm-os-sys-info-transact-sql?view=sql-server-ver17):

```sql
-- S01
SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)),
 CAST(SERVERPROPERTY('ProductLevel') AS varchar(30)),
 CAST(SERVERPROPERTY('Edition') AS varchar(60)),
 (SELECT cpu_count FROM sys.dm_os_sys_info),
 (SELECT physical_memory_kb/1024 FROM sys.dm_os_sys_info),
 (SELECT DATEDIFF(hour, sqlserver_start_time, SYSDATETIME()) FROM sys.dm_os_sys_info)
```

The columns are version, level, edition, CPUs, memory in MB and hours since the last start. If you don't
have that permission, Microsoft lists
[other ways to find the version](https://learn.microsoft.com/en-us/troubleshoot/sql/releases/find-my-sql-version).

A version that starts with `14.0` is SQL Server 2017. The level says `RTM` even on a patched server,
because [2017 never got service packs](https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2017).
Look at the full version number instead, and compare it with Microsoft's
[list of 2017 builds](https://support.microsoft.com/en-us/servicing/sql/sql-server-2017/kb4047329-build-versions).
On the day we read it, the newest builds were from 8 December 2026:

| Your updates so far | Newest build | Article |
|---|---|---|
| Cumulative updates (CU31, then security updates) | 14.0.3580.5 | KB5136062 |
| Security updates only, no cumulative update | 14.0.2160.6 | KB5136063 |

CU31 was
[the last cumulative update for 2017](https://learn.microsoft.com/en-us/troubleshoot/sql/releases/servicing-models-sql-server).
Security updates still come out, so install them until you move.

## What ends, and what doesn't

Mainstream support [ended in October 2022](https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2017). What runs now is extended support, which
[includes only security updates](https://learn.microsoft.com/en-us/sql/sql-server/end-of-support/sql-server-end-of-support-overview?view=sql-server-ver17).
After 12 October 2027 there will be, in Microsoft's words,
[no new security updates, non-security updates, or assisted support](https://learn.microsoft.com/en-us/lifecycle/overview/product-end-of-support-overview).

It is an end of updates and help. None of the pages we read says that the server stops working on that
day. Microsoft's online self-help articles stay available for
[at least 12 months after the end of support](https://learn.microsoft.com/en-us/lifecycle/policies/fixed).

**Don't count on Extended Security Updates (ESU).** This is Microsoft's program for security updates after
the end of support. A general Microsoft page says that it is there for
[certain legacy products, for up to 3 years](https://learn.microsoft.com/en-us/lifecycle/overview/product-end-of-support-overview).
The SQL Server page says that ESUs are
[available for 2014 and 2016](https://learn.microsoft.com/en-us/sql/sql-server/end-of-support/sql-server-extended-security-updates?view=sql-server-ver17)
and doesn't name 2017. The [lifecycle page of 2017](https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2017)
lists none either. That was the state on 31 December 2026. It doesn't tell you what Microsoft will offer
later, so ask your Microsoft contact if your plan depends on it.

## Your choices

- **Move to a new server with a newer version.** You restore the databases there and keep the old server
  until you trust the new one. Most of the list below is about this route.
- **Upgrade in place.** On Windows, Setup can upgrade 2017 directly to
  [2022](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver17)
  or [2025](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2025?view=sql-server-ver17).
  Check there that your edition is listed. You then have no old instance next to it to go back to.
- **Move to Azure.** Microsoft lists Azure SQL Managed Instance, Azure SQL Database and SQL Server on an
  Azure virtual machine as
  [options](https://learn.microsoft.com/en-us/sql/sql-server/end-of-support/sql-server-end-of-support-overview?view=sql-server-ver17).
- **Stay on 2017.** After 12 October 2027 the normal security updates stop. If you must stay, look again at
  what Microsoft says about ESU by then, decide it on purpose and write down who agreed.

Extended support ends in January 2030 for
[2019](https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2019), in January 2033 for
[2022](https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2022) and in January 2036 for
[2025](https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2025).

Three things can rule out a choice early:

- **There is no way back by backup.** A backup
  [can't be restored to an earlier version](https://learn.microsoft.com/en-us/sql/t-sql/statements/restore-statements-transact-sql?view=sql-server-ver17)
  than the one that made it. Once users write to the new server, going back means losing or copying that
  data.
- **Windows may be too old.** SQL Server 2025
  [doesn't support Windows Server 2016](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/install/windows/use-sql-server-in-windows).
  Windows Server 2016 itself
  [reaches its end of support on 12 January 2027](https://learn.microsoft.com/en-us/lifecycle/end-of-support/end-of-support-2027).
- **Web edition is gone.** It
  [isn't available in SQL Server 2025](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2025?view=sql-server-ver17).

If a software vendor wrote the application, ask now which versions they support.

## What to check on the old server

### 1. Backups that restore

S02 lists databases with no full backup in the last 7 days, and S03 lists databases in the FULL recovery
model with no log backup in 24 hours. S26 lists, among other things, databases whose last full backup
has no checksum or is marked as damaged. The S02 query is printed in
[what to check first on an inherited server](inherited-sql-server.md#1-can-you-get-the-data-back).

None of these proves that a backup restores. Restore a copy of each database onto a test system and
[run `DBCC CHECKDB` on it](https://learn.microsoft.com/en-us/sql/relational-databases/backup-restore/back-up-and-restore-of-sql-server-databases#test-your-backups).
If the test system runs the version you want to move to, you also learn how long the restore takes and
whether the application works there.

Transparent data encryption (TDE) needs its own plan. Usually a certificate protects the database, and then
you need [the certificate and its private key](https://learn.microsoft.com/en-us/sql/relational-databases/security/encryption/transparent-data-encryption)
on the other server, or you can't open the database there. S29 lists such certificates when this server has
no record of a private key export. TDE can also use an asymmetric key from an external key provider (EKM).
S29 doesn't see those, so ask whoever runs the key provider.

### 2. Damage that is already there

Look for damage before you move, while you still have older backups. S22 lists pages that failed with an
823 or 824 error. S23 lists databases with no good `DBCC CHECKDB` in 7 days:

```sql
-- S23
SELECT d.name,
 CASE WHEN x.t IS NULL THEN 'UNKNOWN' WHEN x.t < '19000102' THEN 'NEVER'
      ELSE CONVERT(varchar(19), x.t, 120) END
FROM sys.databases d
CROSS APPLY (SELECT CAST(DATABASEPROPERTYEX(d.name, 'LastGoodCheckDbTime') AS datetime) AS t) x
WHERE d.name <> 'tempdb' AND d.state = 0 AND d.source_database_id IS NULL
  AND (x.t IS NULL OR x.t < DATEADD(day, -7, GETDATE()))
```

`UNKNOWN` on 2017 can mean an old build: the date is available
[from CU9](https://learn.microsoft.com/en-us/sql/t-sql/functions/databasepropertyex-transact-sql?view=sql-server-ver17).
`CHECKDB`
[checks all the objects in the database and needs space in tempdb](https://learn.microsoft.com/en-us/sql/t-sql/database-console-commands/dbcc-checkdb-transact-sql?view=sql-server-ver17),
so run it in a quiet window.

### 3. Logins and users

Users are stored in the database and
[move with it](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/security/transfer-logins-passwords-between-instances).
Logins are stored in `master` and don't. A user without
its login is an
[orphaned user](https://learn.microsoft.com/en-us/sql/sql-server/failover-clusters/troubleshoot-orphaned-users-sql-server)
and can't sign in. D07 lists them for one database:

```sql
-- D07
SELECT TOP (50) dp.name, dp.type_desc
FROM sys.database_principals dp
LEFT JOIN sys.server_principals sp ON sp.sid = dp.sid
WHERE sp.sid IS NULL AND dp.authentication_type_desc = 'INSTANCE'
  AND dp.principal_id > 4
ORDER BY dp.name
```

Run it in each database twice: on the old server now, and on the new server after the restore. If a user is
only on the second list, check whether its login is missing on the new server. The lists are a hint and not
proof: the query stops at 50 rows, leaves out Windows users, and shows only what your login may see.
Microsoft describes how to
[transfer logins and passwords](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/security/transfer-logins-passwords-between-instances)
so that the ids still match.

Don't copy old problems across. S08 lists sysadmin members (without names that start with
`NT SERVICE\` or `##`), and S09 lists SQL logins with the password policy off. S33 lists databases whose owner
has no login, or is an enabled login other than `sa`. When you restore a database on another server, the login
that runs the restore
[becomes the owner](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17),
so write down the current owners.

### 4. Jobs

SQL Server Agent jobs are stored in `msdb`. You can't bring them along with a backup, because backups of
`master`, `model` and `msdb`
[can't be restored on a newer version](https://learn.microsoft.com/en-us/sql/t-sql/statements/restore-statements-transact-sql?view=sql-server-ver17).
You have to
[re-create the jobs](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17),
with the logins and proxies that they use.

S24 lists up to 20 jobs that failed in the last 7 days, as far as the job history goes back, so you don't
blame the new server for them later. S25 lists up to 50 enabled jobs with no enabled schedule; ask whether
anyone still needs those. S49 lists some of the proxies.
The kit doesn't list every job. For that, look at Jobs under SQL Server Agent in SQL Server Management
Studio (SSMS).

### 5. Linked servers

Linked servers are also [outside the database](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17),
so you have to set them up again on a new server. If you go to 2025, test each one: Microsoft
warns that existing linked servers
[might fail after the upgrade](https://learn.microsoft.com/en-us/sql/database-engine/breaking-changes-to-database-engine-features-in-sql-server-2025?view=sql-server-ver17),
because the newer driver has different defaults for encryption.

S43 lists only linked servers where every login without its own mapping shares one fixed remote login. For
the full list, look at Linked Servers under Server Objects in SSMS. Check the other servers too, because
they may have a link that points to this one.

### 6. Database and server settings

- **Compatibility level.** A restored database
  [keeps its level](https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-database-transact-sql-compatibility-level?view=sql-server-ver17)
  if the new version still allows it. S05 lists databases that are below the server's own level today.
  Microsoft's order is to
  [upgrade first, collect a baseline with Query Store, then raise the level](https://learn.microsoft.com/en-us/sql/relational-databases/performance/query-store-usage-scenarios?view=sql-server-ver17).
  D11 lists databases where Query Store is off or not working as requested.
- **Risky database options.** S04 lists `AUTO_SHRINK`, `AUTO_CLOSE`, a page verify option other than
  `CHECKSUM`, and `TRUSTWORTHY`. Agree on each change with the database owner and test it. Leave
  `TRUSTWORTHY` off on the new server unless an application needs it. If one does, you
  [may have to turn it on again](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17).
- **Server settings.** These are [outside the database](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17)
  too. S07 lists a few that are at their defaults today. Save the whole of `sys.configurations` yourself.
- **Things that hide in `master`.** S44 and S45 list enabled server triggers. S53 lists procedures that are
  marked to run at every start, and shows whether the server acts on that mark.
- **Replication and change data capture.** S61 lists the databases that use them. Replication settings
  [can't be preserved](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17)
  when you restore on another server, so plan time for this.

Microsoft has a
[longer list of what lives outside a database](https://learn.microsoft.com/en-us/sql/relational-databases/databases/manage-metadata-when-making-a-database-available-on-another-server?view=sql-server-ver17).
Read it before a move to a new server.

## Microsoft's tools for the move

The kit doesn't look for code that breaks on a newer version. Microsoft's tool for that is the
[migration component in SSMS](https://learn.microsoft.com/en-us/ssms/migrate/upgrade-sql-server). It
assesses a database against the target version, and it can copy databases and logins to the new server. It
needs SSMS 21 or later with the Hybrid and Migration workload, and a sysadmin login. It doesn't support
databases with TDE.

Older guides name the Data Migration Assistant. Microsoft
[retired it on 16 July 2025](https://learn.microsoft.com/en-us/sql/dma/dma-assesssqlonprem?view=sql-server-ver17).

## Run all the checks at once

The kit runs from your own computer and installs no code on the server. A sysadmin creates a small reader
login once. The report lists each finding with a fix. Start with the
[quick start](../README.md#quick-start), or with [Windows without WSL](windows.md).

What to expect on SQL Server 2017:

- S35 lists the server as past mainstream support today. That is correct, and it is not an alarm.
- S72, S74 and S75 are not judged, because they read settings that 2017 doesn't have. The report lists them
  as check errors and the exit code is 1.
- We tested one 2017 build (CU31), in a Linux container. On 28 December 2026, 81 of the 84 checks gave the
  expected answer there. S43, S72 and S74 could not be tested in that run and gave the expected answer in a
  second one, after a change to S72 and S74. This is our own report: the output is not in the repository.
- That lab had no failed job and no job without a schedule. For S24 and S25 we only know that they ran on
  2017.
- We have not run it on SQL Server 2017 on Windows.

After the move, run the kit on the new server as well, and read the two reports side by side.
