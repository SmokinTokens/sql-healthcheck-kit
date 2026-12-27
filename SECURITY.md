# Security policy

## Which version gets fixes

Fixes go into `main` and the next release. Only the
[latest release](https://github.com/SmokinTokens/sql-healthcheck-kit/releases/latest) is
supported. Older releases get no separate fixes.

## What counts as a security problem

[How the kit stays safe](docs/safety.md) says what the kit must do. Tell us in private if you can
break one of these:

- **Read-only.** A check changes data or settings, or reads rows of a user table.
- **The guard.** SQL that is not one read-only `SELECT` gets past `guard()` in
  `sqlhc/runner.py`.
- **The login test.** The tool runs with a login that can change the server, without
  `--allow-powerful-login`. Or `sql/grant-reader.sql` gives the login more rights than it lists.
- **Report text.** A name or query text from the server becomes a live link, HTML or a script in
  `report.md` or `report.html`.
- **Secrets.** A password shows up in the output, in an error message or on a command line. Or a
  string, number or hex value from a query stays in the report without `--full-query-text`.

Some things are known limits. The reader login can see metadata, such as query text and procedure
source, and the raw `results.json` can hold sensitive text.

A check with a wrong result is a normal bug. Please use the
[issue form](https://github.com/SmokinTokens/sql-healthcheck-kit/issues/new/choose).

The tools that `toolkit/` installs belong to other authors, who are listed in [NOTICE](NOTICE).
Report a problem in one of those tools to its author.

## How to report it in private

Do not open a public issue or pull request for a security problem.

1. Open the [private report form](https://github.com/SmokinTokens/sql-healthcheck-kit/security/advisories/new).
   You need a GitHub account. You can also open the security tab of this repository and choose
   **Report a vulnerability**.
2. Say which kit version, SQL Server version and `sqlcmd` version you used.
3. Give the steps that show the problem. Use made-up names, or the
   [demo lab](docs/lab.md).

Do not send `results.json`, a report or a password from a real server, also not in a private report.
