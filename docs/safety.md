# How the kit stays safe

Back to the [README](../README.md).

- **Read-only by design.** Every check is a single `SELECT` over catalog views, DMVs,
  `msdb.dbo.backupset`, `msdb.dbo.suspect_pages` and named columns of the msdb SQL Agent
  job tables. No `DBCC`, no `xp_`/`sp_` calls, no writes, and no user table rows.
- **Three layers of safety.**
  1. Server-enforced (the real boundary): run it as the least-privilege login from
     `sql/grant-reader.sql`. That login cannot read user table rows, change data or change
     settings. It CAN see metadata: other sessions' query text in the plan cache
     (`VIEW SERVER STATE`) and the source of views, procedures and functions
     (`VIEW ANY DEFINITION`). If your code keeps secrets in procedure source or query
     literals, treat the login and the raw `results.json` as sensitive.
  2. Tool-enforced: the tool probes its own login first and **refuses to run** if the login is
     sysadmin or holds a server permission that can change logins, settings, connections,
     linked servers, credentials, traces, event sessions, endpoints or databases, or if it is
     owner, writer, DDL or security admin, holds a database-wide write permission, or has a
     write, execute or alter grant on any non-system object or schema in `master`, `msdb`,
     `model` or any user database it would check. In `msdb` the SQL Agent, Database Mail and
     SSIS roles count as powerful too (override: `--allow-powerful-login`). A probe it cannot
     read counts as powerful.
  3. Code guard (defence in depth): every query must start with `SELECT`/`WITH` and pass a
     deny-list (no comments, no `;` after the start, no `GO`, no sqlcmd `:`/`!!` commands or
     `$(var)`, no write, exec, transaction, lock or control-flow keywords). sqlcmd also runs
     with `-X1 -x` (sqlcmd commands and variables off). The Windows entry point
     [leaves out `-X1` for a SQL login](windows.md#how-it-differs-from-linux-and-macos). The guard
     is a check on our own hard-coded queries, not a sandbox for untrusted SQL.
- **Report text is escaped.** Names and query text come from the server, so the report
  HTML-escapes them, escapes Markdown punctuation, breaks bare URL and e-mail autolinks
  (GitHub style) and shows bidi control characters as `�`: a database or index named like a
  link, an `<img>` tag or `http://...` shows as plain text. A name with a line break cannot
  add a fake row: the tool checks sqlcmd's row count and reports the check as unparsable.
- **Query text is redacted.** The "top queries" section replaces string, number and hex
  literals with `?`, so data inside queries does not end up in the report
  (opt out with `--full-query-text`).
- **No dependencies.** Python 3.8+ standard library plus Microsoft's `sqlcmd`. Runs on Linux
  and macOS. `python3 -m sqlhc` feeds SQL through `/dev/stdin`, so on Windows use WSL, or see
  [Windows without WSL](windows.md) (Python 3.13+, tested in two setups only).
- **Passwords never on the command line.** The password comes from the `SQLCMDPASSWORD`
  environment variable, or use Windows authentication (`-E`).
