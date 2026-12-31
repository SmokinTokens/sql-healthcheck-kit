# The demo lab

Back to the [README](../README.md).

**Never run `lab/seed-demo.sql` on a real server.** It plants defects on purpose.

## Run it and what it proves

`lab/run-lab.sh` starts a throwaway SQL Server 2022 container, seeds `DemoShop` with 15 planted
defects (including a fake suspect-page row in msdb; no page is really damaged), creates the reader
login, proves that login is denied writes and row reads, proves the tool refuses `sa`, runs the
check, then proves the reader login could read both corruption sources (S22, S23) with
`lab/assert-integrity.py`, found the planted orphaned user and guest `CONNECT` grant (D07, D08) with
`lab/assert-security.py`, and that S26/S27 judge three planted backups correctly (a plain full, a
full `WITH CHECKSUM`, a copy-only full) with `lab/assert-backup-quality.py`, and that D11 lists the
`QsReadOnly` database (Query Store `READ_ONLY`) but not DemoShop (`READ_WRITE`) with
`lab/assert-qs.py`, and that D12 lists the `StatsOff` database (`AUTO_UPDATE_STATISTICS OFF`) but
not DemoShop with `lab/assert-stats.py` (a fresh container holds no week-old statistics, so the
stale branch is tested offline only), and that S33 lists `OwnerLogin` (owned by an enabled login
other than `sa`) but not the disabled-owner, snapshot and `sa`-owned controls with
`lab/assert-owner.py`.

`DROP LOGIN` on a database owner fails (Msg 15174), so `lab/seed-owner.sql` detaches `OwnerGone`,
drops its owner login and attaches it again; the script reads the resulting owner as `sa` and S33
must list `OwnerGone` as `owner has no login` only if `sa` saw no owner login.

`lab/seed-alerts.sql` plants SQL Agent operators and alerts in msdb, and `lab/assert-alerts.py`
checks that S32 lists all ten conditions with the Linux reason (the lab container runs SQL Server on
Linux, where Agent alerts are not supported) and the planted enabled-alert counts, which proves the
reader's msdb reads (including `sysnotifications.notification_method`, set to 0 on one planted
notification); the Windows issue labels and coverage logic are tested offline only.

S35 needs no seed: the script reads the server's `ProductVersion` and date as `sa`, and
`lab/assert-version.py` checks that the reader's S35 result is exactly what the date table predicts
for them (normally no row, since the lab image is a supported release, so the past-support and
not-judged branches stay tested offline only). `lab/seed-tempdb.sql` adds a 10% growth data file to
the container's tempdb, and `lab/assert-tempdb.py` checks that S38 lists every tempdb data file
exactly as `sa`'s own read predicts (lab proof 15).

Passwords are random and are never put on a command line; the container keeps `MSSQL_SA_PASSWORD` in
its config (`docker inspect`) until you remove it. Starting the container sets `ACCEPT_EULA=Y`: by
running the script you accept the Microsoft SQL Server Developer Edition licence.

The script never downloads the SQL Server image (it runs docker with `--pull=never`), so the image
must already be on the host. Download it once, before the first run:

```sh
docker pull mcr.microsoft.com/mssql/server:2022-latest
```

Then run the lab:

```sh
bash lab/run-lab.sh sqlhc-lab lab-out     # needs docker
docker rm -f sqlhc-lab                     # clean up
```

If the image is missing, the script stops at the docker step and leaves the folder `lab-out-proof`
behind. Pull the image, then remove that folder or use a new output name.

If docker needs sudo, keep the password variables across it: `DOCKER="sudo
--preserve-env=MSSQL_SA_PASSWORD,SQLCMDPASSWORD,HC_PW docker" bash lab/run-lab.sh`.

Result on SQL Server 2022 (16.0) before S22/S23 existed: 3 high, 7 medium, 5 low findings. The
S22/S23 lab run on 2026-11-24 confirmed that `hc_reader` could read both sources and find the
planted defects: a suspect page and DemoShop, model and msdb without a CHECKDB. The lab run summary
recorded `lab_exit=0`, no containers left, and passing read-only negative controls. This confirms
S22/S23; it is not a lab verification of the later S24/S25 checks or a fresh finding-count baseline.

All planted defects are found except AUTO_CLOSE: the lab workload turns AUTO_CLOSE off on purpose,
so the DMV-based sections have data to show. See [docs/sample.md](sample.md) and
[docs/sample.html](sample.html) (demo data only; CPU, RAM and run time are placeholders).
Rebuild both from `docs/sample-results.json` with `python3 docs/make-samples.py`.

After every assertion has passed, `lab/run-endspace.sh` plants one more database whose name ends
with a space, collects again into its own folder, and `lab/verify-endspace.py` checks that the kit
shows the true name, skips that database and does not open it. This is a test of the kit with a real
`sqlcmd`; it records no lab proof.

## Lab proofs and keeping them fresh

`docs/sample-results.json` has a `lab_proofs` map. Each proof records SHA-256 hashes of one check's
SQL, its columns, its result in the sample, and every lab file it depends on (the driver, the common
seeds and its own assert). `tests/test_lab_proofs.py` and `docs/make-samples.py` fail when any
recorded proof no longer matches today's files. They never create or refresh a proof.

When a proof goes stale (you changed a check, a seed, an assert or the driver):

1. Run the lab into a new output directory. `lab/run-lab.sh` refuses an existing one,
   so every proof comes from one clean run: `bash lab/run-lab.sh sqlhc-lab lab-out-2`.
2. The driver hashes the lab files before Docker starts and, only after every assert
   passed, writes `lab-out-2-proof/raw-bound-results.json`. That file holds the raw
   results and proofs. It is not the redacted sample; do not commit it.
3. Copy into `docs/sample-results.json` only the proofs whose sample result equals the
   raw result (`sqlhc.lab_proofs.scoped_result` gives both). Checks whose sample output
   is trimmed or redacted stay unproven; do not copy their proofs.
4. Run `python3 docs/make-samples.py` and the tests.

A missing proof means "not proven by the lab", never "failed".
