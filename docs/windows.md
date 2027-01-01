# Windows without WSL

Back to the [README](../README.md).

`python -m sqlhc.win_sqlcmd` runs the health check on Windows itself. It takes the same options as
`python3 -m sqlhc`, except `--docker`, which is for the lab. If you use WSL, you do not need it.

It is new and has run in two setups only. Read [what was tested](#what-was-tested) before you use it.

## What you need

- Python 3.13 or newer. With an older version the tool stops, because it cannot keep its temporary SQL
  file private on Windows.
- Microsoft's ODBC `sqlcmd.exe` with English messages. The newer Go `sqlcmd` does not work with a SQL
  login.
- The kit from the `main` branch. Release 0.3.1 and older do not have this entry point:

  ```powershell
  git clone https://github.com/SmokinTokens/sql-healthcheck-kit
  cd sql-healthcheck-kit
  ```

## Run it

The commands are for PowerShell 7.1 or newer. Replace `myserver` with your server.

If you get a certificate error, use a server certificate that this machine trusts, and the server name
that is in it. `-C` (`sqlcmd`) and `--trust-cert` (the check) skip that test of the server's identity. Use
them only in an isolated, disposable test lab
([encryption and certificates](connection-edges.md#2-encryption-and-certificates)).

1. Your DBA creates the reader login (sysadmin needed once). The password must not contain a single
   quote (`'`).

   ```powershell
   $env:HC_PW = Read-Host "Password for hc_reader" -MaskInput
   sqlcmd -S myserver -E -b -i sql\grant-reader.sql
   $LASTEXITCODE
   ```

   It worked only if it printed no error and the last line is `0`. **If not, stop: do not run step 2, and
   do not remove any login.** With `Msg 50001` or `Msg 50002`, an `hc_reader` was there before, and
   `remove-reader.sql` would drop it. After another error, let your DBA look at what exists first.

2. Run the check:

   ```powershell
   $env:SQLCMDPASSWORD = $env:HC_PW
   python -m sqlhc.win_sqlcmd --server myserver --user hc_reader --out report-myserver
   ```

   If the first `sqlcmd` on your path is the Go one, add `--sqlcmd` with the full path of the ODBC
   `sqlcmd.exe`.

3. Clear the password, also when a step failed:

   ```powershell
   Remove-Item Env:HC_PW, Env:SQLCMDPASSWORD -ErrorAction SilentlyContinue
   ```

4. Remove the login, only if step 1 of this run created it:

   ```powershell
   sqlcmd -S myserver -E -b -i sql\remove-reader.sql
   ```

The tool writes the same three files as on Linux. [The guide for your DBA](run-the-collector.md) explains
how to read them and what to remove before you share them.

## How it differs from Linux and macOS

- Windows has no `/dev/stdin`, so the SQL of each check goes to `sqlcmd` in a short-lived file in a new
  temporary folder. The file holds only the kit's own SQL: no password and no data from the server.
- While it runs, it sets the output code page of the console window to UTF-8 (65001), and it puts the old
  one back at the end, also after an error. Without this, the first answer of `sqlcmd` 16.0.1000.6 in a new
  window came in the old code page, and the tool refused it. Start the tool in a console window: when our
  test started `sqlcmd` without a console, each answer came in the old code page. If Windows does not set the
  page, the tool sends no query and says so; only tests on Linux with a simulated console cover this. All programs in one window
  share the code page, so do not start other programs in that window during a run. A program that changes
  the code page while a query runs can spoil that answer. The tool refuses bytes that are not UTF-8, but
  a letter that the other code page does not have can arrive as `?`, which the tool cannot see. If two
  runs share a window and end in the wrong order, or if the process is killed, the window can stay in
  UTF-8. `chcp` shows the code page and sets it.
- With a SQL login, `sqlcmd` runs without `-X1`, because `SQLCMD.EXE` 15.0.1300.359 ignores
  `SQLCMDPASSWORD` with it. The tool gives the same protection itself: it gives `sqlcmd` no `SQLCMD*` or
  `OSQL*` setting except the password, and it refuses SQL with a line that `sqlcmd` would run as its own
  command.
- It refuses output that it cannot read without a change to a name, for example a line break inside a
  name. That check then shows as an error.
- The label tool (`sqlhc.label`) is not for Windows, because it needs Unix file rights to keep its list
  private. Use it in WSL.

## What was tested

Two setups, both on English Windows (Windows Server 2025) with Python 3.13, PowerShell 7.6 and a local
server. They are our own reports: their output is not in this repository. Both used an automated script,
not the commands on this page as written.

### SQL Server 2022 Developer with a Windows login

Tested on 31 December 2026.

- A new local Windows user without administrator rights, with Windows authentication. His login had the
  rights from `sql/grant-reader.sql`.
- SQL Server 2022 Developer (16.0.1000.6) with SQL Server Agent, without updates.
- ODBC `SQLCMD.EXE` 16.0.1000.6.

The run made a full report without a check error. Names with letters outside ASCII came back unchanged. The
run had planted four problems, and the report showed each one: an untrusted constraint (D04), a failed job
(S24), a job without a schedule (S25) and an alert whose only operator is disabled (S32). A second check, with Agent
stopped, showed that too (S47).

### SQL Server 17.0 Express with a SQL login

One run on 30 December 2026.

- A SQL login: the reader login from `sql/grant-reader.sql`.
- A local server: SQL Server 17.0 Express (LocalDB, 17.0.4025.3) on the same machine.
- ODBC `SQLCMD.EXE` 15.0.1300.359.

The run made a full report, and a
table and a constraint name with letters outside ASCII came back unchanged. S74 and S76 each
reported that one of their two settings is not in this edition, and judged the other one. So the exit code
was 1.
The rights of the login were not the cause: do not give it more rights for this.

LocalDB creates databases with `AUTO_CLOSE` on. While the test database was closed, S59 reported an error that
names the database and `AUTO_CLOSE`. The script then switched `AUTO_CLOSE` off for the full run.

### What no run covered

**Not covered:**

- A domain login.
- A remote server, or a server certificate that is checked over a network.
- Another Windows language.
- Windows PowerShell 5.1.
- SQL Server on Windows other than these two, and updates for SQL Server 2022.
- Windows 10 or 11, and a server with many databases.
- The `-C` and `--trust-cert` options, and a comparison of two runs.
- Whether each check finds a problem there. The runs planted only the problems that are named above.
