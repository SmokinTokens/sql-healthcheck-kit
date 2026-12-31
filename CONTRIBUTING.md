# Contributing

Found a wrong result, or have an idea? Use an
[issue form](https://github.com/SmokinTokens/sql-healthcheck-kit/issues/new/choose).
Found a security problem? Read [SECURITY.md](SECURITY.md) first.

This repository is public. Never put server names, logins, client data, passwords, `results.json` or
a report from a real server in an issue, a file, a test or a commit message.

## Run the tests

The tests need no SQL Server and no extra package:

```sh
python3 -m unittest discover -s tests
```

`pytest` runs the same tests, and it can run a part of them:

```sh
python3 -m pip install pytest
python3 -m pytest -q tests
```

A test file with plain `test_*` functions must end with `load_tests = plain_tests(globals())`, or
`unittest` skips those functions without a word. A test checks this.

Changes land by pull request. The check `ci-ok` runs the tests with `pytest` on Python 3.14.

## The one rule for checks

Each check is **one read-only `SELECT`** (it may start with `WITH`). It reads catalog views, DMVs or
the `msdb` tables that the reader login may read, never rows of a user table.

`guard()` in `sqlhc/runner.py` refuses writes, `INTO`, `EXEC`, `OPENROWSET`, `WAITFOR`, comments, a
second statement and `GO`. It does not look at which tables a query reads: the rights of the reader
login are the real limit there. If your query does not pass, change the query and not the guard. This
runs only the guard tests:

```sh
python3 -m pytest -q tests/test_sqlhc.py -k guard
```

## What a new check needs

1. An entry in `sqlhc/checks.py` with a new ID, title, area, SQL, columns, severity and fix text. `S`
   checks run once per server, `D` checks run in each user database.
2. No new rights. The query must work with the login from `sql/grant-reader.sql`.
3. One sentence for managers in `IMPACT` in `sqlhc/summary.py`, 220 characters at most.
4. The columns that name the thing found in `KEY_COLS` in `sqlhc/compare.py`, so that two runs can be
   compared. Without them, the whole row is the key.
5. A line in `REGISTRY` in `sqlhc/lab_proofs.py`. Write `None`: the check has no lab test yet.
6. A row in `docs/checks.md`, and the new number of checks in `README.md`.
7. Offline tests in `tests/`, with a case that is found and a case that is not.

Never run a file `lab/seed-*.sql` on a real server. Those files plant defects on purpose.

## Lab proofs are our job

A lab proof ties the result of a check to one run on a throwaway SQL Server. Every change to
`sqlhc/checks.py` makes the stored proofs stale. So `tests/test_lab_proofs.py` and
`tests/test_html_report.py` fail after your change, and `ci-ok` stays red. A few older tests also hold
the old number or order of checks.

That is expected. Name the failing tests in your pull request. Do not edit `lab_proofs` in
`docs/sample-results.json`, and do not change `docs/sample.md` or `docs/sample.html` by hand. We run
the lab and add the new proofs. [The demo lab](docs/lab.md) explains how that works.
