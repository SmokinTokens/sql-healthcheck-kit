# How to run the read-only health check (guide for your DBA)

This guide is for the person who runs the check on your SQL Server. It takes about
15 minutes. You run everything yourself. The check connects only to the SQL Server that
you name, and it sends the report to nobody. You decide who gets the files.

- **You have an order with us:** the email about your order says which files to send, and
  how. Where it differs from this guide, follow the email. If a step fails, reply with the
  error text, without passwords. We never connect to your server.
- **You use the kit on your own:** you can skip step 5. If a step fails, see
  [connection problems](connection-edges.md), or ask in the
  [issue form](https://github.com/SmokinTokens/sql-healthcheck-kit/issues/new/choose). It is
  public, so take out names, paths and passwords first.

What the check does: it reads settings, metadata and backup history. It does not read
the rows in your tables. It does not change data or settings. The login you create in
step 2 cannot do those things: SQL Server itself refuses them.

## What you need

- A Linux or macOS machine (or Windows with WSL) that can reach the SQL Server. For Windows without
  WSL there is a [separate page](windows.md). That way is tested in two setups only.
- Python 3.8 or newer: `python3 --version`.
- Microsoft's ODBC `sqlcmd` from `mssql-tools18`: `sqlcmd -?` should print
  "SQL Server Command Line Tool". (The newer Go `sqlcmd` does not work with a SQL login: it ignores
  `SQLCMDPASSWORD` under `-X1`. The tool detects it and stops with a message. It also stops for a SQL login when it cannot tell which `sqlcmd` it has.)
- A sysadmin login for steps 2 and 6 only. The check itself does not use it.
- This kit, unpacked: step 1 of the [Quick start](../README.md#quick-start) has the commands. Run all
  commands from the kit folder.

## Step 1. Pick a time

Any time works, because the check is a set of short `SELECT`s (a few seconds in our lab).
Two things make the report better:

- Run it when the server has been up for at least 7 days. Performance numbers reset at
  each restart.
- Run it after a normal work day, not right after maintenance.

## Step 2. Create the reader login (sysadmin, once)

Pick a password with 12 or more characters and no single quote (`'`). Type it at the
prompt, so it stays out of your shell history:

```sh
read -rs HC_PW && export HC_PW
sqlcmd -S myserver -E -i sql/grant-reader.sql
```

Replace `myserver` with your server (`host`, `host,port` or `host\instance`). Put a
named instance in single quotes, for example `-S 'sql01\prod'`: without them the shell
drops the backslash. Do the same in every command below. `-E` uses
your Windows/Kerberos login. With a SQL sysadmin login instead, use `-U youradmin` and
type its password when sqlcmd asks.

Certificate error ("certificate chain was issued by an authority that is not
trusted")? sqlcmd 18 encrypts the connection and checks the server's certificate by
default. Use a certificate from a CA your machine trusts, and connect with the name
that is in the certificate. `-C` for sqlcmd and `--trust-cert` for the collector skip
this identity check. Use them only in an isolated, disposable test lab, never for a
production server. See [Connection problems](connection-edges.md).

When it works, it prints nothing at all. That silence is the success signal; the confirm step below proves the permissions.
Any line that starts with `Msg` is an error: stop, and fix the cause before step 3.
If a login named `hc_reader` already exists from an earlier check, run step 6 first.

To confirm, run:

```sh
sqlcmd -S myserver -E -Q "SELECT pe.permission_name FROM sys.server_permissions pe JOIN sys.server_principals p ON p.principal_id = pe.grantee_principal_id WHERE p.name = 'hc_reader'"
```

You should see exactly these four: `CONNECT ANY DATABASE`, `CONNECT SQL`,
`VIEW ANY DEFINITION`, `VIEW SERVER STATE`. The script also gives the login read access
to 11 tables in `msdb`:

- All of `dbo.backupset` (backup history).
- Only named columns of 10 SQL Server Agent tables:
  - Jobs and schedules: `sysjobs`, `sysjobhistory`, `sysjobschedules`, `sysschedules`.
  - Alerts and operators: `sysalerts`, `sysnotifications`, `sysoperators`.
  - Proxies: `sysproxies`, `sysproxysubsystem`, `sysproxylogin`.

These columns hold job names and run results, alert settings, and which login or role may
use a proxy (as a SID). The login cannot read job step output, job owners, operator names
or e-mail addresses, or credential secrets. `sql/grant-reader.sql` lists every column.

## Step 3. Run the check as the reader login

```sh
export SQLCMDPASSWORD="$HC_PW"
python3 -m sqlhc --server myserver --user hc_reader --out report-myserver
```

For an isolated, disposable test lab only, add `--trust-cert` if you chose `-C` in step 2.

It prints one line like this:
`{"report": ".../report.md", ..., "counts": {"high": 3, "medium": 7, "low": 5}, "errors": 0, ...}`

- `errors: 0` and exit code 0: done.
- That line is printed, but `errors` is more than 0 (exit code 1): some checks failed.
  The report says `INCOMPLETE` at the top and lists them under "Check errors". Read those
  lines in step 4 (most are raw server messages). If you can fix the cause, run again with a
  new folder name.
- No such line, only an error message: the run did not finish. Do not send that
  folder, even if some files are in it. Common causes are a wrong server name, a wrong
  password, a certificate error (see `--trust-cert`) or a full disk. Fix the cause and
  run again with a new folder name, for example `--out report-myserver-2`.
- "refusing to run": no report was written. Read the message, because it says which case it is:
  - "login holds" or "login can change": the login has more rights than it needs (for
    example it is in sysadmin). Use the `hc_reader` login from step 2.
  - "could not read the rights of the login": the reason stands in the brackets. It can be a
    lost connection, so test the connection first (see [Connection problems](connection-edges.md)).
    Then check that step 2 finished without errors.

  Then run again. Do not use `--allow-powerful-login`. If it still refuses, ask for help as the
  start of this guide says.

The folder `report-myserver/` now holds three files:

| File | What it is |
|---|---|
| `report.md` | The report as text |
| `report.html` | The same report for a browser. It has no scripts and loads nothing from the network |
| `results.json` | The raw results behind the report |

## Step 4. Read the report, and remove what you do not want to share

Open `report.html` in a browser and read it. It holds:

- Server version, edition, CPU count, memory and uptime.
- Names of your databases, tables, indexes and logical files; file sizes; row counts
  for some large tables (heaps).
- Names of logins that are in sysadmin, have password policy off, or (for `sa`) are enabled.
- Wait statistics.
- The text of the top queries by CPU, first 110 characters each. Values in the queries
  (strings, numbers) are replaced with `?`.
- Under "Check errors" (if any): the raw error message from the server, up to 200
  characters each.

The checks do not collect table rows, file paths on disk, or the server name you
typed. They do not read password hashes. But two sections can still hold sensitive
text, so read both before you send anything:

- The top-queries section. It holds real query text. The masking of values is
  best-effort, not a guarantee: a query can still show a password, key or name, for
  example inside a comment. If you see one, remove that query from all three files.
- The "Check errors" section. A raw server message can contain a name or a path.

`results.json` holds everything in the report, plus the result of the login's
permission check, the version of this kit and the start time in UTC. The report tables
show at most 15 rows each; `results.json` keeps
all rows each check returned, not only the first 15. (Each check still has its own
filters and limits: for example, the sysadmin check leaves out built-in system
logins.) Open it in a text
editor and read it too before you send it. It has no rows from your own tables.

If a name is sensitive (for example a database named after a client), you can edit it.
Replace it with a code, such as `DB1`, in all three files. Use the same code everywhere,
so that the findings still match up. If you prefer not to share `results.json`,
send only `report.md` and `report.html`. An order with us needs `results.json`.

## Put labels on names (optional tool)

This tool does the replacing for you, so you do not have to edit the files by hand. It works on
your machine only: no network, no SQL Server. Run it before you change anything else in the files.

```sh
python3 -m sqlhc.label report-myserver --out report-myserver-labelled --all-databases
```

It writes a new folder with the same three files and does not change the first folder.

- The SIDs in check S49 (long values that start with `0x`) always become `SID1`, `SID2`, ...
- `--all-databases` turns each user database into `DB1`, `DB2`, ... and its file names into
  `DB1_FILE1`, ... For some databases only, use `--database NAME`, once for each name. On a first run
  without these two options, database names stay as they are. For a name with a space at its start
  or end, give the space too, in quotes, as `skipped_dbs` in `results.json` shows it.
- If the tool stops with a message, it wrote nothing. It takes only a `results.json` that this
  version of the kit wrote and that nobody edited.

**Do not send the list of labels.** The tool writes it next to the new folder, as
`report-myserver-labelled-labels-DO-NOT-SEND.json` (another place: `--list FILE`). It holds the real
names, and only you can read it. Keep it. For a second run, give it to the tool, so that each name
gets the same label again:

```sh
python3 -m sqlhc.label report-myserver-2 --out report-myserver-2-labelled --old-list report-myserver-labelled-labels-DO-NOT-SEND.json
```

The second run writes a new, longer list. Keep that one for the next time.

v0.3.0 cut the spaces at the start and end of a database name, so its list can hold the shorter name.
The tool then stops and asks you to choose that database with `--database` and the spaces, or to use
`--all-databases`. The database gets a new label. A saved label never moves to another name.

**The new files are not anonymous.** The tool does not hide:

- logins, users, owners, roles, credentials, proxies, audits, endpoints and linked servers;
- schemas, tables, indexes, columns, constraints, statistics, triggers, procedures, keys and
  certificates;
- job names, query text, and drive or mount point names;
- the instance name, which can be part of the service name in S36 and S47;
- the text under "Check errors", which can hold any name, also the server name. One exception: the error of
  S59 lists databases, and they get their labels there too. If the tool cannot tell for sure where a name
  ends, it leaves the databases and causes out of that error and says so.

It prints where a labelled name is still in the files, for example in query text. It also
looks for the name without the spaces at its start and end, but it cannot find a short form or another
spelling of a name. So read the new files, and remove what you do not want to share.

**Send the new folder, not the first one.** The commands in step 5 zip the first folder, which still
has the real names. Use this command in their place, and leave out a file that you do not share:

```sh
python3 -m zipfile -c healthcheck-myserver.zip report-myserver-labelled/results.json report-myserver-labelled/report.md report-myserver-labelled/report.html
```

## Step 5. Send the file

Zip the folder:

```sh
python3 -m zipfile -c healthcheck-myserver.zip report-myserver/
```

If you chose NOT to share `results.json`, zip only the two reports instead:

```sh
python3 -m zipfile -c healthcheck-myserver.zip report-myserver/report.md report-myserver/report.html
```

Check what is in the zip before you send it:
`python3 -m zipfile -l healthcheck-myserver.zip`. Send the zip only through a channel
that your company allows, for example its file-share link. Do not post it in
a public place.

## Step 6. Remove the reader login (sysadmin)

First clear the reader password from your shell. Otherwise sqlcmd would try it for
your admin login too:

```sh
unset HC_PW SQLCMDPASSWORD
sqlcmd -S myserver -E -i sql/remove-reader.sql
```

With a SQL sysadmin login, use `-U youradmin` instead of `-E`, as in step 2.

To confirm it is gone (this should print 0):

```sh
sqlcmd -S myserver -E -Q "SELECT COUNT(*) FROM sys.server_principals WHERE name = 'hc_reader'"
```

## What happens next

The kit's report has a fix in plain language for each finding. It is advice, not a script.
Your DBA reviews each fix, tests it on a non-production server, and applies it in your own
change window. After that you can run the check again and [compare the two runs](compare.md).

If you have an order with us, the signed agreement and statement of work say what you get,
when, and what we do with your files. We do not change anything on your server.
