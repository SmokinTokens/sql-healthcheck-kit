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
- The kit, release 0.4.0 or newer. Release 0.3.1 and older do not have this entry point:

  ```powershell
  git clone --branch v0.4.0 https://github.com/SmokinTokens/sql-healthcheck-kit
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

## Put labels on names

**This tool was tested in one Windows setup only.** Read
[what was tested](#the-label-tool). Check the rights of the list yourself, as shown below, or use the
tool in WSL.

The label tool replaces database names before you share a report.
[The guide for your DBA](run-the-collector.md#put-labels-on-names-optional-tool) explains its options and
what it does not hide. It needs Python 3.13 or newer. Use a normal PowerShell window, not one that you
started as administrator: a folder made there can be closed to your normal windows.

```powershell
python -m sqlhc.label report-myserver --out report-myserver-labelled --all-databases
```

The tool writes the real names to `report-myserver-labelled-labels-DO-NOT-SEND.json`. Only you, the
administrators of this machine and Windows itself get rights to that file. Look at them:

```powershell
icacls report-myserver-labelled-labels-DO-NOT-SEND.json
```

You must see three entries and no more: your own account, `NT AUTHORITY\SYSTEM` and
`BUILTIN\Administrators`, each with `(F)` and without `(I)`. Another Windows language shows other names
for the last two. If you see something else, delete the list and use WSL.

For a second run, give the list to the tool, so that each name gets the same label again:

```powershell
python -m sqlhc.label report-myserver-2 --out report-myserver-2-labelled --old-list report-myserver-labelled-labels-DO-NOT-SEND.json
```

Zip the new folder, not the first one and not the list:

```powershell
Compress-Archive -Path report-myserver-labelled -DestinationPath healthcheck-myserver.zip
```

**Where the list can be.** The tool looks at the drive before it writes a name. It stops, and leaves
nothing behind, when the list would be:

- on a drive without access rights, such as FAT32 or exFAT (many USB sticks);
- on a network drive or share, because another computer decides there who can read it.

Then use `--list` with a file on a local NTFS drive, for example in your user folder. `--list` can be on
another drive than the report.

**When you move or copy the list.** The tool cannot protect a file that you put in another place:

- A move to another folder on the same drive keeps the rights.
- A move to another drive makes a new file with the rights of the new folder. A copy does that too, also
  on the same drive. Others may be able to read it there.
- On FAT32 or exFAT the rights are gone.
- A backup, or a folder that is synchronized (for example OneDrive), makes copies with their own rights.

So leave the list where it is. If you must move it, look at the rights again with `icacls`. Microsoft
describes [these rules](https://learn.microsoft.com/en-us/troubleshoot/windows-client/windows-security/permissions-on-copying-moving-files).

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
- The label tool (`sqlhc.label`) keeps its list private with Windows access rights in place of Unix file
  rights. See [Put labels on names](#put-labels-on-names).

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
- A remote server, or a server certificate that is checked over a network. Only a Linux client was tested
  that way: see [how this was tested](connection-edges.md#how-this-was-tested).
- Another Windows language.
- Windows PowerShell 5.1.
- SQL Server on Windows other than these two, and updates for SQL Server 2022.
- Windows 10 or 11, and a server with many databases.
- The `-C` and `--trust-cert` options, and a comparison of two runs.
- Whether each check finds a problem there. The runs planted only the problems that are named above.

### The label tool

Tested on 31 December 2026, on English Windows Server 2025 with Python 3.13 and a local drive. The first run used
an invented report and did not record the file system of the drive. A later run used the report of the SQL Server
2022 Developer test above, and its drive was NTFS. An automated script ran the tool as an administrator and as a
Windows user without administrator rights:

- The list had the three entries that this page names, and no more. Windows itself was asked.
- Another Windows user without administrator rights could not read the list of the administrator, also
  not after a move on the same drive.
- An existing file was refused and not opened.
- The tool refused a FAT32 drive, a network share and a hidden stream of a file, and left nothing behind.
- An interruption, started by the test program, left no file behind.

**Not covered:**

- Windows 10 or 11, or another Windows language.
- A list on a second NTFS drive.
- Ctrl+C typed in a real console window.
- A normal window of a user who is also an administrator.
