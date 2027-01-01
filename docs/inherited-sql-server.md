# You inherited a SQL Server. What to check first

Someone left, or a client handed you "the database box", and now a SQL Server is yours. You may not
be allowed to install anything on it yet, and perhaps nobody can say when a backup was last restored.

Below is an order to check things in, and what each answer does and doesn't tell you. It is the order
that the report's own summary uses: first data you can't get back, then security. The examples use
[sql-healthcheck-kit](../README.md), our free read-only tool with 84 checks. Codes such as S02 are its
check ids, and [all of them are listed here](checks.md). Two of the queries are printed in full below,
so you can start without the tool. All sample output comes from a demo database with planted defects.

If you are allowed to install stored procedures, use Brent Ozar's
[First Responder Kit](https://github.com/BrentOzarULTD/SQL-Server-First-Responder-Kit) as well. It goes
far deeper than ours.

## Get a login that can't change anything

Don't use a sysadmin login for this. The tool refuses to run as one. Ask whoever has that access to run
`sql/grant-reader.sql` once. It creates a login called `hc_reader` with three server permissions:

- `VIEW SERVER STATE`, for the dynamic management views
- `VIEW ANY DEFINITION`, for catalog metadata
- `CONNECT ANY DATABASE`, to reach each database's catalog views

It also gets read access in `msdb` to backup history and to named columns of 10 SQL Server Agent
tables: jobs, schedules, alerts, operators and proxies. The script lists every column.

`hc_reader` can't read rows in user tables, change data or change settings. Tell the server's owner what
it can see, though: other sessions' query text, and the source of views and procedures. If someone
hard-coded a password in a procedure, this login can read it.

## Run the checks

You need Python 3.8 or newer and Microsoft's ODBC `sqlcmd` from `mssql-tools18`, on Linux, macOS or WSL.
Download the kit from its [releases page](https://github.com/SmokinTokens/sql-healthcheck-kit/releases)
and unpack it. Pick a password without a single quote (`'`), because `sqlcmd` pastes it into the script
as text. Then, in the kit folder:

```sh
read -rs HC_PW && export HC_PW
sqlcmd -S myserver -E -i sql/grant-reader.sql      # run by a sysadmin

export SQLCMDPASSWORD="$HC_PW"
python3 -m sqlhc --server myserver --user hc_reader --out report-myserver
```

If the first `sqlcmd` prints a line that starts with `Msg`, stop there and fix that first. The
[step-by-step guide](run-the-collector.md) covers named instances and certificate errors.

Open `report-myserver/report.html`. Check whether it says that it skipped any databases, such as one in
`RESTRICTED_USER` mode. Then go through the findings in the order below.

## 1. Can you get the data back?

Start with S02 and S03. S02 lists databases with no full backup in the last 7 days. S03 lists databases
in the FULL recovery model with no log backup in 24 hours. From the sample:

| database | last_log_backup |
|---|---|
| DemoShop | NEVER |

You can ask the backup question by hand. This is the S02 query:

```sql
-- S02
SELECT d.name, d.recovery_model_desc,
 ISNULL(CONVERT(varchar(19), MAX(b.backup_finish_date), 120), 'NEVER')
FROM sys.databases d
LEFT JOIN msdb.dbo.backupset b ON b.database_name = d.name AND b.type = 'D'
WHERE d.name <> 'tempdb' AND d.state = 0
GROUP BY d.name, d.recovery_model_desc
HAVING MAX(b.backup_finish_date) IS NULL OR MAX(b.backup_finish_date) < DATEADD(day, -7, GETDATE())
```

`NEVER` means that the backup history kept on this server shows no full backup (S02) or no log backup
(S03) for that database. Another tool may be taking them, or the history may have been purged. Ask
before you panic.

A clean result proves less than you would like, too. Backup history says that a backup finished. It
doesn't say that the file still exists or that it restores. Microsoft is blunt about this:
[you don't have a restore strategy until you test your backups](https://learn.microsoft.com/en-us/sql/relational-databases/backup-restore/back-up-and-restore-of-sql-server-databases#test-your-backups).
The same page says to restore a copy onto a test system, run `DBCC CHECKDB` on it, and write down how
long the restore took.

Then look at what is supposed to take the backups. S47 flags a SQL Server Agent service that isn't
running or won't start by itself, and S24 lists jobs that failed in the last 7 days. Agent keeps 1,000
history rows by default, so on a busy server the failures may already be gone.

If you want an extra backup while you work this out, take it `WITH COPY_ONLY`. Microsoft describes a
copy-only full backup as one that
[doesn't affect the differential base](https://learn.microsoft.com/en-us/sql/relational-databases/backup-restore/copy-only-backups-sql-server).
A regular full backup resets that base for later differentials.

## 2. Is the data intact?

S23 lists databases with no good `DBCC CHECKDB` in 7 days. S22 lists rows in `msdb.dbo.suspect_pages`,
where SQL Server records pages that failed with an 823 or 824 error. Such pages are suspected of being
bad, but [they might actually be fine](https://learn.microsoft.com/en-us/sql/relational-databases/system-tables/suspect-pages-transact-sql).
Treat an S22 row as a reason to run `CHECKDB` and to confirm that you have clean, tested backups.
`CHECKDB` uses tempdb and I/O, so agree on a quiet window for it.

S04 covers risky database options. In the sample it reports this:

| database | options |
|---|---|
| DemoShop | AUTO_SHRINK ON; PAGE_VERIFY NONE; |

With `PAGE_VERIFY NONE`, SQL Server
[writes no checksum with a page and verifies none when it reads the page](https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-database-transact-sql-set-options),
so disk corruption can go unnoticed. Microsoft recommends `CHECKSUM`. SQL Server stores the checksum when
it writes a page, so a page that isn't written again after the change doesn't get one.

`AUTO_SHRINK` is less urgent. Microsoft says
[not to turn it on unless you have a specific requirement](https://learn.microsoft.com/en-us/sql/relational-databases/databases/shrink-a-database).
Shrinking generally fragments indexes, and a database that grows back after each shrink needed the space.

## 3. Who can do what?

S08 lists the members of sysadmin, but leaves out names that start with `NT SERVICE\` or `##`, so it is
not a full access review. This is the query:

```sql
-- S08
SELECT m.name, m.type_desc, CASE m.is_disabled WHEN 1 THEN 'disabled' ELSE 'enabled' END
FROM sys.server_role_members rm
JOIN sys.server_principals r ON r.principal_id = rm.role_principal_id AND r.name = 'sysadmin'
JOIN sys.server_principals m ON m.principal_id = rm.member_principal_id
WHERE m.name COLLATE Latin1_General_CI_AS NOT LIKE 'NT SERVICE\%' AND m.name NOT LIKE '##%'
```

In the sample, one of the four is an application login called `legacy_app`. A sysadmin member can
[do anything on the server, and permissions can't be denied to it](https://learn.microsoft.com/en-us/sql/relational-databases/security/authentication-access/server-level-roles).
Microsoft's advice is to give applications
[the minimum permissions they require](https://learn.microsoft.com/en-us/sql/relational-databases/security/secure-sql-server).
The usual fix is to give the login database roles instead of sysadmin. Test that before you change it.

A Windows group counts as one row here. To see who is in it, a DBA can run
[`xp_logininfo`](https://learn.microsoft.com/en-us/sql/relational-databases/system-stored-procedures/xp-logininfo-transact-sql)
with the group name and `'members'`. It needs more rights than `hc_reader` has, goes one level deep, and
doesn't cover universal groups in Active Directory.

Next, read S09 (SQL logins with the password policy off) and S43. S43 finds linked servers where every
login without its own mapping shares one fixed remote login. Microsoft's caution about that setting is
that [any user on the instance can reach the remote server with that login](https://learn.microsoft.com/en-us/sql/relational-databases/linked-servers/create-linked-servers-sql-server-database-engine),
so check what the remote login is allowed to do there.

## 4. Is it still supported?

S35 compares the version with a table of Microsoft's support dates. Support for SQL Server 2016
[ended on 14 July 2026](https://learn.microsoft.com/en-us/sql/sql-server/end-of-support/extended-security-updates-frequently-asked-questions),
so a 2016 server now gets security updates only if it is covered by Extended Security Updates. The check
can't see whether yours is, so ask.

## What not to rush

Read the rest of the report too, but take your time over these:

- Don't switch a database to SIMPLE recovery to stop its log growing. That breaks the log backup chain.
  Check D10 for the reason the log is being held.
- Don't create every index that S13 suggests. Microsoft says that these suggestions
  [aren't prescriptions to create indexes exactly as suggested](https://learn.microsoft.com/en-us/sql/relational-databases/indexes/tune-nonclustered-missing-index-suggestions).
  Compare them with the indexes you already have.
- Don't drop an index just because D02 calls it a duplicate or D05 says that nobody reads it. D02
  compares key columns only. The counters behind D05
  [start again from zero with the database engine](https://learn.microsoft.com/en-us/sql/relational-databases/system-dynamic-management-objects/sys-dm-db-index-usage-stats-transact-sql),
  so watch them over a full business cycle, month-end included.
- Don't trust performance numbers from a server that restarted recently. The report warns you when uptime
  is under 7 days.

## What this won't tell you

- Whether a backup restores. Only a restore does that.
- What happens tomorrow. One run writes one report, and the tool doesn't watch the server after that.
- Short I/O spikes. S21 shows averages since startup.
- Why an Agent job failed. The tool leaves job messages out on purpose, because they can hold paths or
  data.
- How it behaves on your server. Our main lab is SQL Server 2022. On 28 December 2026 we also ran the 84
  checks on one build each of 2025, 2019 and 2017. On 2025 all 84 gave the expected answer; on 2019 it was
  82 and on 2017 it was 81. The others (S72 and S74, and S43 on 2017) could not be tested in that run. They
  gave the expected answer in a second run, after a change to S72 and S74. This is our own report: the
  output of those runs is not in the repository. For some checks we had no
  planted problem to find, so there we only know that they ran. All of this was in Linux containers. One
  later run on Windows used a local SQL Server 17.0 Express, and another one a local SQL Server 2022 Developer
  ([what was tested](windows.md#what-was-tested)). Other SQL Server versions on Windows, Azure SQL and a
  run over the network have not been tested.
- Everything on older versions. S72, S74 and S75 read settings that are missing from some of them. On our
  2017 build, S72 and S74 report that they are not on this version. On our 2019 build, each judges the
  setting that is there and reports an error for the other one. S75 is not judged on either build. Before
  2016 SP2, D09 errors and S23 shows `UNKNOWN`. S23 does the same on 2017 before CU9.
- Anything at all, if the server forces Strict encryption (TDS 8.0). The tool can't connect to it.

The checks took a few seconds in our small lab. Expect more on a big server, because the catalog checks
grow with the number of objects.

## Before you send the report to anyone

Read it first. Literals in query text are replaced with `?`, but that masking is best-effort, and the
report shows database, login and table names. The kit has a tool that puts labels on the database names.
Run it before you edit anything in the files:

```sh
python3 -m sqlhc.label report-myserver --out report-myserver-labelled --all-databases
```

This writes a new folder in which each user database is `DB1`, `DB2` and so on. The new files are not
anonymous. Logins, tables, job names and query text stay as they are, and the tool tells you where it
still finds a labelled name. Send the new folder, not the first one. Keep the file whose name ends in
`-labels-DO-NOT-SEND.json` to yourself, because it holds the real names.
[The guide](run-the-collector.md#put-labels-on-names-optional-tool) has the full list of what stays
visible.

## Clean up, then check again

Remove the login when you are done. Clear the password first, or `sqlcmd` will try it for the admin login
as well:

```sh
unset HC_PW SQLCMDPASSWORD
sqlcmd -S myserver -E -i sql/remove-reader.sql
```

Keep `results.json` and the kit folder. After the first fixes, create the login again, run the check with
the same kit version into a new folder and compare. Here `first` stands for the folder of the first
report (`report-myserver` above) and `recheck` for the new one:

```sh
python3 -m sqlhc.compare first/results.json recheck/results.json --out compare-out
```

You get a list of what was fixed, what is new and what couldn't be judged, with the reason.
[Compare two runs](compare.md) explains the limits.

## Try it on a throwaway server

With Docker, you can see the whole thing without touching a real server. The lab script never pulls an
image, so pull it first:

```sh
docker pull mcr.microsoft.com/mssql/server:2022-latest
bash lab/run-lab.sh sqlhc-lab lab-out
docker rm -f sqlhc-lab
```

Running the lab accepts the SQL Server Developer Edition licence. Never run `lab/seed-demo.sql` on a real
server, because it plants defects on purpose.

If you would rather pay someone to help with this, see <https://smokintokens.codes/services/>.
