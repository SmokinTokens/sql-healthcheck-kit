# Windows proof run on a GitHub machine

This page and `.github/workflows/windows-proof.yml` prepare one run of
`python -m sqlhc.win_sqlcmd` on a real Windows machine. The first run, on 2026-12-30, passed the offline tests on Windows,
but stopped before the test server started: the kit did not know the answer of that `sqlcmd` (15.0.1300.359) to
`--version`. The second run reached the test server, but the SQL login failed: that `sqlcmd` ignores `SQLCMDPASSWORD`
with `-X1`. The kit now leaves `-X1` out for a SQL login on Windows and gives the same protection itself. The third run made
a full report with exact names, but it is not green: the checks S59, S74 and S76 were not judged on that LocalDB (17.0,
Express). The fourth run showed why. Express has no row for two of the options that S74 and S76 read, so these two stay not
judged, and the workflow expects exactly that. For S59 the test database had `AUTO_CLOSE` on and was closed, so the
workflow now switches that off for its own test database. The sixth run is for the texts that S59, S74 and S76 give since
then: it first runs S59 while the test database is closed, and it expects `not in this edition` from S74 and S76.

The workflow file, this page and the Windows code stay on a branch. They do not go to `main` with this run.

## What a GitHub machine can show

Each job gets a [new virtual machine](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job),
free for a public repository, and
[runs as administrator](https://docs.github.com/actions/reference/runners/github-hosted-runners#administrative-privileges).

| Step of the manual test | On a GitHub machine | In the workflow |
|---|---|---|
| 1. Find sqlcmd | Yes | Lists each sqlcmd on the path and in the ODBC tools folder, and uses the first ODBC one |
| 2. Answer to `--version` | Yes | Writes the text and the exit code to the record |
| 3. Make the reader login | Yes | Runs `sql/grant-reader.sql`, then logs in without `-X1`, and records if `-X1` works too |
| 4. Refusal without a password | Yes | Exit 1, the right message and no output folder |
| 5. Names with letters outside ASCII | Yes | Same SQL as in the manual test |
| 6. The real run | Yes | Also reads the command lines of sqlcmd during the run |
| 6. Byte order mark | Yes | Looks at the raw bytes of five answers, then gives MARK: ALWAYS, SOME or NEVER |
| 7. Result and leftovers | Yes | Compares the names exactly and searches all files for the password |
| 8. Compare with a run from Linux | Not in this run | It needs a second system that reaches the same server. LocalDB is meant for programs on its own machine, and Microsoft says it [can't be managed remotely](https://learn.microsoft.com/en-us/sql/database-engine/configure-windows/sql-server-express-localdb?view=sql-server-ver17) |
| 9. Clean up | Yes | Removes only what this run made. GitHub then deletes the machine |
| If step 3 failed | Not needed | A person looks at a server that stays. This one does not stay |

A green run does **not** show:

- a Windows domain login, or `--windows-auth` in the kit (the reader is a SQL login)
- a remote server, a firewall, or a server certificate that is checked over a network
- SQL Server Agent: [Express has no Agent](https://learn.microsoft.com/en-us/sql/database-engine/configure-windows/configure-windows-service-accounts-and-permissions?view=sql-server-ver17), and LocalDB is Express
- another Windows language, Windows 10 or 11, or Windows PowerShell 5.1
- a user without administrator rights
- a server with many databases or a real load
- `python -m sqlhc.label`: it needs Unix file rights to keep its list private, so it is not for Windows and its tests are left out

## Test server: LocalDB

- It is in the image. The lists for [Windows Server 2025](https://github.com/actions/runner-images/blob/main/images/windows/Windows2025-VS2026-Readme.md)
  and [2022](https://github.com/actions/runner-images/blob/main/images/windows/Windows2022-Readme.md) name
  `SQL.LocalDB.Runtime` and `MSSQL.CMDLnUtils`. So the run downloads no installer and accepts no license.
- Microsoft's [SqlLocalDB page](https://learn.microsoft.com/en-us/sql/tools/sqllocaldb-utility?view=sql-server-ver17) makes a
  SQL login in a shared LocalDB and connects with `sqlcmd -U`. We use a private one, so the run must still show that this works.
- Express or Developer needs a download and a
  [setup run](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/install-sql-server-from-the-command-prompt?view=sql-server-ver17).
  Only Developer adds Agent. Take it later if Agent on Windows becomes a question.

**Known risk.** SQL Server
[cannot start on a disk with sectors above 4 KB](https://learn.microsoft.com/en-us/troubleshoot/sql/database-engine/database-file-operations/troubleshoot-os-4kb-disk-sector-size),
and some GitHub machines have one ([open report](https://github.com/actions/runner-images/issues/15621)). In
[one count of 1,440 jobs](https://github.com/tediousjs/setup-sqlserver/pull/349), 14 had it, all on `windows-2022`. So the
workflow uses `windows-2025`. It reads the sector size first and stops with `NOT TESTED` when it is too large.

## Before the run

1. This branch holds the code that goes to `main` next. If `main` has changed since then, rebase this branch first, so that
   the result is about that code. A new test that starts bash or needs Unix file rights must also go on the list of
   left-out tests in the workflow.
2. Run `python3 -m pytest -q tests`. All tests must pass.
3. Read the difference to `main`. It must hold only the Windows entry point, its tests, the workflow and this page.
   All of it becomes public with the push.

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

Read `record.md`, also shown on the page of the run. The job `real run on Windows` decides about the kit.

| You see | It means | Do |
|---|---|---|
| Green, `MARK: NEVER` | The kit works on the versions in the record, inside the limits above | Keep the record. Then change the docs in a separate pull request |
| `NOT TESTED` | No test server, so nothing is known about the kit | `gh run rerun RUN_ID --failed`. After three times, stop and read the log |
| `MARK: ALWAYS` or `MARK: SOME` | This sqlcmd writes a byte order mark | Do not make the code drop it: a name can start with the same character |
| `MARK: NOT KNOWN` | Fewer than five good answers, or no report | Not a pass. Read the `kit:` and `raw:` lines in the log |
| `reader login` FAIL | LocalDB refuses the SQL login | Look at `Windows login only` in the record. This is about the test server, not the kit |
| `NEW check error` | A check failed that is not on the list in the workflow | Find the cause. Add it to the list only if it is right for that version |
| `command lines` FAIL with 0 seen | The look at the processes proved nothing | Not a pass. Find out why no process was seen |
| `password search` or `command lines` FAIL with the password | Serious | Do not release. The password opened only this test server, which is gone |
| Only `offline tests on Windows` is red | A test does not fit Windows, or the kit has a fault there | Read each failed test before you say which one |

The second job leaves out the tests that start bash or a fake sqlcmd made as a `#!` script. Windows cannot start those.
It also leaves out the tests of `sqlhc.label`.

## Undo

```bash
gh pr close windows-proof --delete-branch
gh run delete RUN_ID
```

Download the record first: `gh run delete` removes the log and the files, and the files go away after 14 days in any case.
The closed pull request and its commits stay visible on GitHub. That part has no undo.
