# sql-healthcheck-kit

Read-only health checks for Microsoft SQL Server. One command writes a report of backup gaps, risky
settings, security issues and schema problems, each with a plain-language fix. You get it as
Markdown, as one self-contained HTML file with severity colours, and as JSON.

**See a sample:** [Markdown](docs/sample.md) or [HTML](docs/sample.html) (demo data only).

- **Read-only.** 84 checks, each a single `SELECT`. It never writes and never reads user table rows.
- **Nothing to install on the server.** You need Python 3.8+ and Microsoft's `sqlcmd` on Linux or
  macOS. On Windows, use WSL, or see [Windows without WSL](docs/windows.md) (new, tested in two setups
  only).
- **Least privilege.** It runs as a small reader login and refuses a login with powerful rights.
- **Private by default.** Literals in query text are redacted, and passwords stay off the command line.

The reader login can still see metadata, such as query text and procedure source, so treat the raw
`results.json` as sensitive. [How the kit stays safe](docs/safety.md) has the details.

## Quick start

1. Get the kit. These commands are the same on Linux, macOS and WSL:

   ```sh
   curl -fL -o sqlhc.zip https://github.com/SmokinTokens/sql-healthcheck-kit/archive/refs/tags/v0.4.0.zip
   python3 -m zipfile -e sqlhc.zip .
   cd sql-healthcheck-kit-0.4.0
   python3 -m sqlhc --help      # prints the options if all is well
   ```

   Or use git: `git clone --branch v0.4.0 https://github.com/SmokinTokens/sql-healthcheck-kit`, then
   `cd sql-healthcheck-kit`. Run every command below in this folder.
   [All releases](https://github.com/SmokinTokens/sql-healthcheck-kit/releases) are on GitHub.

2. Install the ODBC [sqlcmd](https://learn.microsoft.com/sql/tools/sqlcmd/sqlcmd-utility) from
   `mssql-tools18`. That is the version the tool is tested with. The newer Go `sqlcmd` is not
   supported with a SQL login ([which sqlcmd to use](docs/connection-edges.md#4-which-sqlcmd-to-use)).

3. Your DBA creates the reader login (sysadmin needed once). The password comes from the
   environment, not the command line:

   ```sh
   read -rs HC_PW && export HC_PW      # type it; it stays out of shell history
   sqlcmd -S myserver -E -i sql/grant-reader.sql
   ```

   - The password must not contain a single quote (`'`): `sqlcmd` pastes `$(HC_PW)` into the
     script as text.
   - The script only creates a new login. If a login or msdb user named `hc_reader` already
     exists, it stops and changes nothing (an old `hc_reader` may hold other rights). Run
     `sql/remove-reader.sql` first if that login is yours.

4. Run the check:

   ```sh
   export SQLCMDPASSWORD="$HC_PW"
   python3 -m sqlhc --server myserver --user hc_reader --out report-myserver
   # Windows auth: python3 -m sqlhc --server myserver -E
   # Self-signed certificate (lab): add --trust-cert
   ```

5. Read `report-myserver/report.md` or open `report-myserver/report.html` in a browser
   (same content; the HTML file has no scripts and loads nothing from the network).

6. Remove the login when done:

   ```sh
   sqlcmd -S myserver -E -i sql/remove-reader.sql
   ```

Exit code: 0 = ran clean, 1 = one or more checks errored (listed in the report).

More help: a [step-by-step guide for your DBA](docs/run-the-collector.md) and
[connection problems](docs/connection-edges.md).

## Tested on

All lab runs used Microsoft's Linux containers, with one build each of 2017, 2019 and 2025:

| SQL Server | Lab result |
|---|---|
| 2022 | 40 of the 84 checks have a recorded [lab proof](docs/lab.md#lab-proofs-and-keeping-them-fresh) |
| 2025 (17.0.5065.9) | 84 of 84 checks gave the expected result |
| 2019 (CU32) | 82 of 84; S72 and S74 could not be tested in that run |
| 2017 (CU31) | 81 of 84; S43, S72 and S74 could not be tested in that run |

- **The 2017, 2019 and 2025 results are our own report.** They come from runs that we did on 28 December
  2026 and 1 January 2027. The output of those runs is not in this repository, so you cannot check it
  here. Only the 2022 lab proofs are recorded.
- S72 and S74 changed after that run. A second run of S43, S72 and S74 gave the expected answers on all
  four versions.
- The queries of S59, S74 and S76 changed again on 30 December 2026. A third run, on 1 January 2027,
  tested only these three and gave the expected answers on all four versions. They also ran in the two
  Windows runs below.
- **On 2017 and 2019, expect exit code 1.** S72, S74 and S75 read settings that are missing there, so the
  report lists them as check errors. On 2019, S72 and S74 still judge the one setting that exists.
- On 2017, 2019 and 2025 the lab had no problem to find for S12, S14, S21, S24, S25, S31, S34, S36, S39,
  S54, S76 and D13. The same is true for S11 on 2019 and 2025, and for S35 and S75 on 2025. These checks
  ran, but the run does not show that they find a problem there.
- Two later runs were on Windows itself, without WSL, each on a local server: a SQL login with SQL Server
  17.0 Express, and a Windows login with SQL Server 2022 Developer. On Express, S74 and S76 could judge only
  one of their two settings. [What was tested](docs/windows.md#what-was-tested) has the limits. These are our own
  reports too.
- **Not tested:** SQL Server on Windows other than these two, Azure SQL, other update levels, and a
  run from macOS, from WSL or over the network.

## Try it on a demo database

This starts a throwaway SQL Server 2022 container with planted defects and runs the check on it. It
needs Docker. Running it accepts the Microsoft SQL Server Developer Edition licence.

```sh
docker pull mcr.microsoft.com/mssql/server:2022-latest   # once
bash lab/run-lab.sh sqlhc-lab lab-out
docker rm -f sqlhc-lab                                   # clean up
```

**Never run `lab/seed-demo.sql` on a real server.** It plants defects on purpose.
[The demo lab](docs/lab.md) explains what the run proves and how lab proofs work.

## Compare two runs

After fixes, run the check again into a new folder, then compare the two JSON files:

```sh
python3 -m sqlhc.compare first/results.json recheck/results.json --out compare-out
```

Each finding is listed as fixed, new, changed, unchanged or unknown. An error is never shown as a
fix. Use the same kit version for both runs. [Compare two runs](docs/compare.md) explains the
limits, for example after a server restart.

## What it checks

| Area | Examples |
|---|---|
| Recoverability | Missing full and log backups, backups without checksums, certificates with no recorded key export |
| Integrity | Suspect pages, overdue `DBCC CHECKDB` |
| Security | Extra sysadmin members, weak login policy, `xp_cmdshell`, linked servers, `guest` access |
| Configuration | Memory, parallelism, tempdb, file growth, risky database options |
| Performance | Slow file I/O, missing indexes, top waits, stale statistics |
| Schema | Heaps, duplicate and unused indexes, untrusted constraints |

**[See all 84 checks](docs/checks.md)**, with severity, what each one reads, its limits and its fix.

## What it does not check (yet)

- **Whether a connection used post-quantum TLS.** T-SQL cannot show it. S77, S78, S79 and D13 give
  [context only](docs/checks.md#post-quantum), and the kit never says a server is quantum-safe.
- **VLF counts before SQL Server 2016 SP2.** D09 then errors: `sys.dm_db_log_info` does not exist
  there, and the old way needs `DBCC LOGINFO`.
- **Last good CHECKDB before SQL Server 2016 SP2.** S23 shows `UNKNOWN` there; the old way needs
  `DBCC DBINFO`.
- **SQL Agent failure messages.** Left out on purpose.
- **I/O latency over a short window.** S21 shows averages since startup only; a two-snapshot delta
  needs `WAITFOR`, which the guard refuses.

Pull requests welcome, as long as every new check stays a single read-only `SELECT`.

## How this compares to the First Responder Kit

If you already run Brent Ozar's
[SQL Server First Responder Kit](https://github.com/BrentOzarULTD/SQL-Server-First-Responder-Kit)
(`sp_Blitz`, `sp_BlitzCache`, `sp_BlitzIndex`, ...), keep running it. It is MIT licensed,
mature and actively maintained, and it is far deeper than this kit: `sp_Blitz` alone has
check IDs up to 277 (CHECKDB age, corruption, TDE certificate backups, Agent jobs, VLFs and
much more), and the other procedures cover plan-cache tuning, index tuning, deadlocks and
live waits. Its `sp_BlitzCache` and `sp_BlitzIndex` (single-table mode) can also build AI
prompts (`@AI = 2`) or call an AI provider (`@AI = 1` on SQL Server 2025 / Azure SQL DB).
This kit does not replace it.

What is different here:

| | This kit | First Responder Kit |
|---|---|---|
| Install on the server | Nothing. Queries are sent from the client | Stored procedures, usually in `master` |
| Checks | 84 single `SELECT` checks | Hundreds of checks across several procedures |
| Login | Least-privilege reader; refuses to run as sysadmin or any write-capable login | Not restricted; some checks need high rights (e.g. trace-flag checks via `DBCC TRACESTATUS`) |
| Output | One Markdown report, one self-contained HTML report, and JSON | Result sets in SSMS, optional output tables |
| Query text | Literals redacted by default | Full query text and plans |

Use this kit when you may not install code on a server (a client's box, a locked-down
production server, an audit) and want a short, read-only report you can hand to a
non-DBA. Use the First Responder Kit for deeper tuning and troubleshooting.

## Want us to read the results for you?

You run the kit yourself. If you would like a written review of its results, ask Smokin' Tokens at
<https://smokintokens.codes/services/>. We never connect to your server. Scope, data handling and
cost are agreed before any work starts. Never send passwords, connection strings, results or
database data with your request.

## Tests

```sh
python3 -m unittest discover -s tests
```

This needs no SQL Server and no extra package.

Offline tests cover the guard (every shipped check passes; writes, `INTO`, `EXEC`,
`OPENROWSET`, `WAITFOR`, stacked statements, `GO` batches, sqlcmd commands, comment tricks,
digit-glued keywords like `1DROP` and quotes hidden in `[..]` or `".."` are refused), the
fail-closed privilege probes (system databases included), the redactor, row-count checks
and report escaping.

## Credits

This kit stands on the work of the SQL Server community. The optional DBA toolkit
(`toolkit/`) installs these tools through [dbatools](https://github.com/dataplat/dbatools).
They are fetched from upstream at install time, unmodified, and are not stored in this
repository:

| Tool | Author | Licence |
|---|---|---|
| [SQL Server First Responder Kit](https://github.com/BrentOzarULTD/SQL-Server-First-Responder-Kit) | Brent Ozar Unlimited and contributors | MIT ([text](third_party_licenses/SQL-Server-First-Responder-Kit-MIT.txt)) |
| [SQL Server Maintenance Solution](https://github.com/olahallengren/sql-server-maintenance-solution) | Ola Hallengren | MIT ([text](third_party_licenses/sql-server-maintenance-solution-MIT.txt)) |
| [sp_WhoIsActive](https://github.com/amachanic/sp_whoisactive) | Adam Machanic | GPL-3.0 ([text](third_party_licenses/sp_WhoIsActive-GPL-3.0.txt)) |

sp_WhoIsActive stays under GPL-3.0; it is not relicensed under this repository's MIT
licence. See [NOTICE](NOTICE) for the full attribution. These names are used only to
identify and credit the tools: their authors do not sponsor or endorse this project, and
it is not affiliated with them.

## License

MIT for this repository's own code. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
Findings are advice; test every fix in a change window first.
