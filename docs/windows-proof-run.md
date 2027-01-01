# Windows proof run: SQL Server Agent, a Windows login and the label tool

This page and `.github/workflows/windows-proof.yml` prepare a run of `python -m sqlhc.win_sqlcmd` on a GitHub Windows
machine.

An earlier run, on 30 December 2026, was green for one setup: a SQL login on LocalDB (SQL Server 17.0 Express). See
[what was tested](windows.md#what-was-tested). This run is for a setup that is closer to a company server: a full SQL Server
2022 with SQL Server Agent, and a Windows login without administrator rights.

The first run of this page, on 31 December 2026, was red: the kit refused its first query with `sqlcmd output is not valid
UTF-8` and made no report. Its label tool parts passed, with an invented report. **The run with the fix has not happened
yet.** See [The first query of a new console](#the-first-query-of-a-new-console).

The same run tries `python -m sqlhc.label` again. See [The label tool](#the-label-tool).

The workflow file and this page stay on a branch. They do not go to `main`.

## How SQL Server gets on the machine

| Way | Agent | For | Against | Choice |
|---|---|---|---|---|
| LocalDB, already in the image | No: [Express has no Agent](https://learn.microsoft.com/en-us/sql/database-engine/configure-windows/configure-windows-service-accounts-and-permissions?view=sql-server-ver17) | No download | Cannot show this setup | No |
| [potatoqualitee/mssqlsuite](https://github.com/potatoqualitee/mssqlsuite/blob/213c0148d35eb6191e5e5de575823737cb7da168/main.ps1), read at `213c0148d35e` | Installed, start mode not set | Short. Uses the same two Microsoft files | Does not check a hash or a signature. Turns on SQL logins and `sa`, and puts the `sa` password on a command line | No |
| [Microsoft's setup](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/install-sql-server-from-the-command-prompt?view=sql-server-ver16) without a person | Yes, with a start mode | We check the files. Windows logins only, so there is no `sa` password | More lines in the workflow | **Yes** |

**The files.** Two files from `download.microsoft.com`, 1.2 GB together. The workflow compares the SHA-256 of both before it
starts anything. It also needs a valid signature of Microsoft on the `.exe` and on the unpacked `setup.exe`. We found no list
of hashes from Microsoft. The hashes in the workflow come from our own download on 31 December 2026.

**The time.** In the public test of mssqlsuite on 22 September 2026, the step that downloads and installs SQL Server 2022 took
[5 min 55 s](https://github.com/potatoqualitee/mssqlsuite/actions/runs/35788433499) on `windows-latest`. We have no time of our
own yet. The job stops after 30 minutes.

**The license.** `/IACCEPTSQLSERVERLICENSETERMS` accepts the
[license terms for SQL Server 2022 Developer, Express, Evaluation](https://www.microsoft.com/content/dam/microsoft/usetm/documents/sql-server/sql-server-2022-developer-express-evaluation/retail-packaged/SQLServer2022_SQLServer2022DeveloperExpressEvaluation_English.pdf).
They allow Developer on "any device, including third party shared devices, to design, develop, test and demonstrate your
programs", and not in production. `/SUPPRESSPRIVACYSTATEMENTNOTICE` does the same for the privacy notice. Who starts the run
accepts both, so read them first.

## The Windows login

The kit refuses a sysadmin, and the user of a GitHub machine
[is an administrator](https://docs.github.com/actions/reference/runners/github-hosted-runners#administrative-privileges). So the run:

1. Makes a local Windows user that is only in the group Users, with a random password. `whoami /groups` must show no
   Administrators.
2. Runs `sql/grant-reader.sql`, writes down the rights of `hc_reader`, and removes it with `sql/remove-reader.sql`.
3. Shows that the Windows user cannot log in yet. Then it makes a login for him with the same grants. These grants are written
   out in the workflow only.
4. Compares the two lists of rights. One right more or less is red.
5. Starts the kit as that user with `--windows-auth`. The server must report his name, no sysadmin, and NTLM or Kerberos.
6. Starts the kit once as the administrator. It must refuse.

`Start-Process -Credential` starts a program as the other user. The password goes to Windows in that call, not on a command
line. Another public project
[does the same on `windows-2025`](https://github.com/lstpsche/telegram-mcp/blob/0de7c4843b7f88d53a3d9c64f615e7237b2a3a35/.github/scripts/windows-user.ps1).

## What is planted, and which check must show it

All names are invented. No mail is sent, and no Database Mail is set up.

| Planted | Check | Must show |
|---|---|---|
| A job that ran and failed | S24 | This job once, enabled, 1 failed run |
| A second job that ran and worked | S24 | Not this job |
| The second job has no schedule | S25 | This job |
| The first job has a schedule, in 2099 | S25 | Not this job |
| Severity 19 alert to an operator that is on | S32 | Not severity 19 |
| Severity 20 alert to an operator that is off | S32 | Severity 20: `enabled alert notifies no enabled operator` |
| No alert for severity 21-25 and errors 823-825 | S32 | These eight: `no enabled alert` |
| Agent runs, start mode Automatic | S47 | Nothing |
| Agent is stopped at the end | S47 | `Stopped`, `Automatic` and the note for that |
| A table and a constraint with letters outside ASCII | D04 | Both names, exactly |

## The first query of a new console

The likely cause of the red run, **not a proven one**: the first `sqlcmd` of a new console writes in the old code page of
that console, although `-f o:65001` is given. The fix in `sqlhc/win_sqlcmd.py` sets the output code page of the console to
65001 while the kit runs, and puts the old one back. The run checks the guess before it relies on it, once as the
administrator and once as the Windows user, each time in new consoles.

| Part in the record | What happens | Must show |
|---|---|---|
| `console: diagnosis` | The test query of the kit 3 times in one new console, without the fix: code page as it comes, 437, 1252, 65001, and once more with no console at all. For each call the record has the raw bytes and `GetConsoleOutputCP` before and after | All calls ran. Right or wrong answers are recorded, not judged |
| `console: old code` | The first query with `sqlhc/win_sqlcmd.py` of public `main` (`e8f89f38`), start page 437 | Refused: `not valid UTF-8` |
| `console: new code` | The first query with the file of this branch, start page 437 | Exit 0, `sqlcmd` started in page 65001, page 437 again afterwards |

If `console: old code` is red because the old file was **not** refused, the guess is wrong, or the fault needs more than a
new console. Then the fix is not shown to help, whatever the other parts say. Read the lines of `console: diagnosis`.

The fix cannot help a program that has no console: there is no code page to set, and each `sqlcmd` gets a console of its
own. The line `three none` of the record shows what happens then.

## The label tool

The label tool writes the real names to a list that only the user, the administrators and Windows itself may read. This run
is about the files `sqlhc/label.py` and `sqlhc/win_private.py` of commit
`0df42fc43cbc7f594cf403aff1f340be73c20b3d`. The record names that commit. The run stops at the start when one of the two files
is different, before it makes a user or installs anything.

The steps use the report of this run. When there is no report, they use an invented one, and the record says so. The run is red
then, but the answers about the label tool are not lost. Each part has its own result, and a fault in one does not stop the
others or hide the results of SQL Server Agent.

| Part in the record | What happens | Must show |
|---|---|---|
| `label: files` | Git hashes of the two files | The same as in the commit |
| `label: real Windows tests as the Windows user` | `RealWindowsTests` as the user without administrator rights: owner and entries of the list, an old file is not opened, nothing is left after an interruption | 3 tests, all passed. A skipped test is red |
| `label: run as administrator`, `label: run as the Windows user` | The command from [the page for Windows](windows.md#put-labels-on-names), once as each user | Exit 0, three files, a label for each database |
| `label: rights, made by the administrator`, `label: rights, made by the Windows user` | `Get-Acl` and `icacls` on the list | Owner is that user, protected, three entries with full rights, none from the folder |
| `label: other user` | The Windows user opens the list of the administrator, and a control file next to it | He reads the control file. The list and its rights are closed to him |
| `label: other user after a move` | The same after a move to another folder on that drive | Still closed, with the same rights. What he can do with a copy is recorded, not judged |
| `label: drive` | `Get-Volume` for the file of each list: the administrator's and the Windows user's | NTFS for both |
| `label: FAT32 drive` | `--list` on a small FAT32 disk file, mounted as `X:` | Exit 2 with the reason, nothing left behind |
| `label: network share` | `--list` on `\\localhost\C$\...` | Exit 2 with the reason, nothing left behind |
| `label: hidden stream` | `--list notes.txt:list.json` | Exit 2 with the reason, nothing left behind |

The job `offline tests on Windows` runs `tests/test_label_windows.py` and `tests/test_label_s59.py`, and in a step of its own
`RealWindowsTests` as administrator. A skipped test is red there too. `tests/test_label.py` stays out: it looks at Unix mode
bits, symbolic links and names that differ only in upper and lower case.

The record shows the account numbers (SIDs) of this machine and the text of the rights. They belong to test accounts that are
gone after the run.

## What a green run shows

For the versions in the record only:

- The kit makes a full report with a Windows login that has no administrator rights, on a full SQL Server 2022 Developer.
- The rights of `sql/grant-reader.sql` are enough for that, also for the Agent tables.
- The four Agent checks above show what was planted, and leave out the cases that are in order.
- The old code is refused on the first query of a new console in code page 437, and the new code is not, in the same run.
- The label tool works for an administrator and for a user without administrator rights, with Python 3.13 on Windows Server
  2025. Its list is closed to another normal user, also after a move on the same drive.
- The label tool refuses a list on FAT32, on a share and in a hidden stream, and leaves nothing behind.
- No check gives an error. The list of expected errors in the workflow is empty. No error is known for this setup, but nobody
  has run it. Each check error ends red, and a person reads it.

It does **not** show:

- a domain login: this is a local user on the same machine
- a remote server, a firewall, or a server certificate that is checked over a network
- another Windows language, Windows 10 or 11, or Windows PowerShell 5.1
- SQL Server 2022 with updates, or another version or edition: this is the first release, without updates
- that an alert fires or that a mail arrives
- a server with many databases or a real load
- a compare with a run from Linux
- for the label tool:
  - a list on a second NTFS drive
  - Python older than 3.13, which the tool refuses
  - a real Ctrl+C in a console: the tests only raise the interruption inside Python
  - a normal window of a user who is an administrator. The administrator here has full rights from the start, and the other
    user has none

## What was tried before

- **Stand-ins on Linux.** The real PowerShell block ran with stand-ins for Windows, setup and `sqlcmd`, once for each planted
  fault. This shows how the workflow judges. **It does not show that Windows, setup, Agent or the Windows login work.** An
  earlier rehearsal passed, and the real run then failed.
- **The console calls of the fix have not run on a real console.** Under Wine a new console had no code page, so only the
  path without a console ran there. The tests on Linux use a stand-in for the two calls.
- **The label tool under Wine**, a Windows look-alike on Linux, with Python 3.13 for Windows. The calls to Windows have the
  right form there. Wine does not keep the protection of the list, so it cannot show that the list is private.
- **A real SQL Server 2022 Developer with Agent, in a Linux container.** The SQL of the workflow ran there: rights, jobs,
  alerts and clean up. The login was a SQL login. Agent alerts do not work on Linux, so S32 was tried with its test for Linux
  switched off.

## Before the run

1. If `main` has changed since this branch was made, bring it in first, so that the result is about that code. A new test that
   starts bash or needs Unix file rights must also go on the list of left-out tests in the workflow.
2. Run `python3 -m pytest -q tests`. All tests must pass.
3. Read the difference to `main`. It must hold only the workflow, this page, the console fix with its test and its lines in
   `docs/windows.md`, and, until it is on `main`, the label tool of the commit above. All of it becomes public with the push.
4. Read the license terms above.

## Start it once

A [manual start](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow) needs the workflow
file on the default branch. A [pull request](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)
does not: it runs when it is opened and after each new push to it. It does not run if there is a merge conflict.

```bash
git push origin HEAD:refs/heads/windows-proof
gh pr create --draft --base main --head windows-proof --title "Windows proof run (do not merge)" \
  --body "One test run on a GitHub Windows machine. This will be closed, not merged."
gh run list --workflow windows-proof.yml --branch windows-proof
gh run watch RUN_ID --exit-status
gh run download RUN_ID --name windows-proof --dir windows-proof-result
```

`RUN_ID` is the number from `gh run list`. The pull request also starts the normal `ci-ok` check.

## Read the result

Read `record.md`, also shown on the page of the run. The job `real run on Windows` decides about the kit. Wait until both jobs
are complete.

| You see | It means | Do |
|---|---|---|
| Green | The kit works on the versions in the record, inside the limits above | Keep the record. Then change the docs in a separate pull request |
| `NOT TESTED` | This part did not run, and the text says why. Other parts keep their own result. At `run stopped` there was no test server, so nothing is known about the health check | `gh run rerun RUN_ID --failed`. After three times, stop and read the log |
| `media` FAIL | A file is not the one we know. Nothing was started | Find out why before you change a hash. A new hash needs a new look at the file |
| `setup` FAIL | SQL Server did not install | Read the setup summary in the log. This is not about the kit |
| `agent service` or `agent jobs` FAIL | Agent did not start or did not run the jobs | This is about the test server. The Agent checks prove nothing then |
| `windows user` or `reader login` FAIL | The user is not what this test needs, or Windows did not start a program as him | This is about the test, not the kit |
| `same rights` FAIL | `sql/grant-reader.sql` and the grants in the workflow differ | Read the lines `Right that only one of them has`. Correct the workflow |
| `failed job`, `job without schedule`, `operator`, `agent running` or `agent stopped` FAIL | A check does not show what was planted | Maybe a fault in the kit. Compare the rows in `results.json` with the table above |
| `NEW check error` | A check gave an error | Find the cause first: the record has the settings as both users see them. Put it on the list only if it is right for this version |
| `console: old code` FAIL | The old file was not refused, or was not the expected file | See [The first query of a new console](#the-first-query-of-a-new-console). Do not merge the fix as the answer to the red run |
| `console: new code` FAIL | The first query is still refused, or the old code page did not come back | The fix is not enough. Read the bytes and the code pages in the record |
| `console: diagnosis` FAIL | A call did not run, or a start page was not set | Read the `console:` and `probe failed:` lines |
| `MARK: ALWAYS` or `MARK: SOME` | This sqlcmd writes a byte order mark | Do not make the code drop it: a name can start with the same character |
| `MARK: NOT KNOWN` | Fewer than five good answers, or no report | Not a pass. Read the `kit:` and `raw:` lines in the log |
| `command lines` FAIL with 0 seen | The look at the processes proved nothing | Not a pass. Find out why no process was seen |
| `label: files` FAIL | The label tool is not the one of the commit above. Nothing was tested | Bring the right commit in, or change the commit and the two hashes in the workflow on purpose |
| `label: rights ...` FAIL | Windows stored other rights than the tool wants, or the tool made no list | Read the line `Rights of the list` and the part before it. If the tool refused, that is safe, but it does not work there |
| `label: other user` FAIL | Read the two answers first. `read` at the list: another user can read the real names. `refused` at the control file: the test shows nothing | For the first one: serious, do not release the label tool for Windows |
| `label: FAT32 drive` or `label: network share` with `NOT TESTED` | The machine did not make the drive, or has no such share | This is about the machine, not the tool |
| `Run the label tests that need real Windows, as administrator` is red | A test failed or was skipped | Read the test name in the log of the other job |
| `password search` FAIL with files that are not readable | Those files were not searched. The report is kept only if all its own files were searched and are clean | Find out which part left such a file |
| `copy of the report` FAIL or `NOT SHOWN` | The report of the kit is not in the download: it was not made, not searched, not clean or not copied | Read the text of this part and of `password search` |
| `password search` or `command lines` FAIL with the password | Serious | Do not release. The password opened only this machine, which is gone |
| Only `offline tests on Windows` is red | A test does not fit Windows, or the kit has a fault there | Read each failed test before you say which one |

**Known risk.** SQL Server
[cannot start on a disk with sectors above 4 KB](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/database-file-operations/troubleshoot-os-4kb-disk-sector-size),
and some GitHub machines have one ([open report](https://github.com/actions/runner-images/issues/15621)). The workflow reads
the sector size first and stops with `NOT TESTED` when it is too large.

## Undo

The run removes what it made: the jobs, operators, alerts, logins, the database, the Windows user, the FAT32 disk file and the
downloaded files.
SQL Server itself and the profile folder of that user stay until GitHub deletes the machine after the job.

```bash
gh pr close windows-proof --delete-branch
gh run delete RUN_ID
```

Download the record first: `gh run delete` removes the log and the files, and the files go away after 14 days in any case.
The closed pull request and its commits stay visible on GitHub. That part has no undo.
