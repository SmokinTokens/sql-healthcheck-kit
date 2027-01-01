# Windows proof run: SQL Server Agent and a Windows login

This page and `.github/workflows/windows-proof.yml` prepare one run of `python -m sqlhc.win_sqlcmd` on a GitHub Windows
machine. **This run has not happened yet.**

An earlier run, on 30 December 2026, was green for one setup: a SQL login on LocalDB (SQL Server 17.0 Express). See
[what was tested](windows.md#what-was-tested). This run is for a setup that is closer to a company server: a full SQL Server
2022 with SQL Server Agent, and a Windows login without administrator rights.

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

## What a green run shows

For the versions in the record only:

- The kit makes a full report with a Windows login that has no administrator rights, on a full SQL Server 2022 Developer.
- The rights of `sql/grant-reader.sql` are enough for that, also for the Agent tables.
- The four Agent checks above show what was planted, and leave out the cases that are in order.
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
- `python -m sqlhc.label`. Steps for it can come at the line `PLACE FOR THE LABEL TOOL` in the workflow

## What was tried before

- **Stand-ins on Linux.** The real PowerShell block ran with stand-ins for Windows, setup and `sqlcmd`, once for each planted
  fault. This shows how the workflow judges. **It does not show that Windows, setup, Agent or the Windows login work.** An
  earlier rehearsal passed, and the real run then failed.
- **A real SQL Server 2022 Developer with Agent, in a Linux container.** The SQL of the workflow ran there: rights, jobs,
  alerts and clean up. The login was a SQL login. Agent alerts do not work on Linux, so S32 was tried with its test for Linux
  switched off.

## Before the run

1. If `main` has changed since this branch was made, bring it in first, so that the result is about that code. A new test that
   starts bash or needs Unix file rights must also go on the list of left-out tests in the workflow.
2. Run `python3 -m pytest -q tests`. All tests must pass.
3. Read the difference to `main`. It must hold only the workflow and this page. All of it becomes public with the push.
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
| `NOT TESTED` | No test server, so nothing is known about the kit | `gh run rerun RUN_ID --failed`. After three times, stop and read the log |
| `media` FAIL | A file is not the one we know. Nothing was started | Find out why before you change a hash. A new hash needs a new look at the file |
| `setup` FAIL | SQL Server did not install | Read the setup summary in the log. This is not about the kit |
| `agent service` or `agent jobs` FAIL | Agent did not start or did not run the jobs | This is about the test server. The Agent checks prove nothing then |
| `windows user` or `reader login` FAIL | The user is not what this test needs, or Windows did not start a program as him | This is about the test, not the kit |
| `same rights` FAIL | `sql/grant-reader.sql` and the grants in the workflow differ | Read the lines `Right that only one of them has`. Correct the workflow |
| `failed job`, `job without schedule`, `operator`, `agent running` or `agent stopped` FAIL | A check does not show what was planted | Maybe a fault in the kit. Compare the rows in `results.json` with the table above |
| `NEW check error` | A check gave an error | Find the cause first: the record has the settings as both users see them. Put it on the list only if it is right for this version |
| `MARK: ALWAYS` or `MARK: SOME` | This sqlcmd writes a byte order mark | Do not make the code drop it: a name can start with the same character |
| `MARK: NOT KNOWN` | Fewer than five good answers, or no report | Not a pass. Read the `kit:` and `raw:` lines in the log |
| `command lines` FAIL with 0 seen | The look at the processes proved nothing | Not a pass. Find out why no process was seen |
| `password search` or `command lines` FAIL with the password | Serious | Do not release. The password opened only this machine, which is gone |
| Only `offline tests on Windows` is red | A test does not fit Windows, or the kit has a fault there | Read each failed test before you say which one |

**Known risk.** SQL Server
[cannot start on a disk with sectors above 4 KB](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/database-file-operations/troubleshoot-os-4kb-disk-sector-size),
and some GitHub machines have one ([open report](https://github.com/actions/runner-images/issues/15621)). The workflow reads
the sector size first and stops with `NOT TESTED` when it is too large.

## Undo

The run removes what it made: the jobs, operators, alerts, logins, the database, the Windows user and the downloaded files.
SQL Server itself and the profile folder of that user stay until GitHub deletes the machine after the job.

```bash
gh pr close windows-proof --delete-branch
gh run delete RUN_ID
```

Download the record first: `gh run delete` removes the log and the files, and the files go away after 14 days in any case.
The closed pull request and its commits stay visible on GitHub. That part has no undo.
