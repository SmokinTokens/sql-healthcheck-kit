# Load lab: what the collector costs the server

LAB ONLY. `lab/load/run-load.sh` measures what one collector run costs a SQL Server,
check by check. It runs on a throwaway Docker container, never on a real server.
Nothing in this folder is part of the shipped collector.

## What the driver does

1. Refuses to start if the output folder or the container name already exists.
2. Makes random passwords for `sa` and `hc_reader`. They stay in the driver's
   environment and never go on a command line.
3. Creates, then starts, one container from a local image (`--pull=never`), limited to
   4 CPUs, 4 GB of memory and 3200 MB max server memory. With `EXPECT_IMAGE_ID` set, it
   refuses any other image.
4. As `sa`: seeds the demo database (`lab/seed-demo.sql`), creates the reader
   (`sql/grant-reader.sql`), runs `lab/workload.sql`, and starts an Extended Events
   capture (`xe-start.sql`). The capture records only batches of the `hc_reader` login.
   It writes at most 2 files of 50 MB.
5. Starts a light background workload as `sa` (`workload-loop.sql` in a loop). It is
   not captured, because the capture filters on `hc_reader`.
6. Runs the real collector `RUNS` times through `measure_collector.py`. Each run times
   every query from the client side and writes `calls-N.json`.
7. Stops the workload and waits up to `WL_WAIT` seconds until none of its sessions is
   left. Stops the capture (`xe-stop.sql`) and exports it (`xe-export.sql`).
8. Runs a separate tempdb pass (`tempdb_pass.py`) only after the capture has stopped.
   See "Reading the numbers".
9. Joins the calls, the capture and the tempdb readings with `aggregate.py --strict`,
   which writes `per-check.csv` and `SUMMARY.md`.
10. On every exit path (success, failure, interrupt) the EXIT trap stops the capture,
    ends every child process, then removes the container it created (by id). With
    `KEEP=1` it stops the container but keeps it.

## Required tools

- `bash`, `docker` (or a command given in `DOCKER`), and the SQL Server image already
  pulled. The driver never pulls an image.
- `setsid` (util-linux). The collector runs in its own process group so cleanup can
  end its children too. Without `setsid` the driver refuses with exit 2.
- `timeout` (coreutils). Every docker call is bounded by it.
- `python3` (or the command given in `PY`), run from the kit root.

The image must contain `/opt/mssql-tools18/bin/sqlcmd`.

## Usage

```
bash lab/load/run-load.sh [CONTAINER_NAME] [OUT_DIR]
```

- `CONTAINER_NAME` defaults to `test-sqlhc-load`. The driver refuses a name that
  already exists and never touches that container.
- `OUT_DIR` defaults to `lab-load-out`. It must not exist; the driver creates it.
  Use a folder outside the repo, for example `<lab output folder>/load-run-1`.

If your docker needs sudo, pass the passwords through explicitly, for example:

```
DOCKER="sudo -n --preserve-env=MSSQL_SA_PASSWORD,SQLCMDPASSWORD,HC_PW docker" \
  EXPECT_IMAGE_ID=<image id prefix> bash lab/load/run-load.sh test-sqlhc-load <lab output folder>/load-run-1
```

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `RUNS` | `3` | Collector runs. Positive whole number, no leading zero. |
| `WL_WAIT` | `30` | Seconds to wait for background workload sessions to end after the loop stops. Positive whole number. |
| `CLEAN_TIMEOUT` | `60` | Seconds each exit step (capture stop, container stop or remove) and each export may take. Positive whole number. |
| `STEP_TIMEOUT` | `600` | Seconds each setup step (container create and start, seed, grants, capture start, one workload pass) may take. Positive whole number. |
| `EXPECT_IMAGE_ID` | empty | Lowercase hex prefix of the image id, with or without `sha256:`. Empty means no check. Any other image gives exit 2. |
| `PAUSE` | `3` | Seconds between steps (the capture dispatches events within 1 s). Whole number. Tests set 0. |
| `IMAGE` | `mcr.microsoft.com/mssql/server:2022-latest` | Image name. It must already be local. |
| `DOCKER` | `docker` | Docker command, split on spaces. |
| `PY` | `python3` | Python command. |
| `KEEP` | `0` | `1` = stop the container on exit but do not remove it. |

A bad value for `RUNS`, `WL_WAIT`, `CLEAN_TIMEOUT`, `STEP_TIMEOUT`, `PAUSE` or
`EXPECT_IMAGE_ID` is refused with exit 2 before any docker call.

## Outputs

All files go into `OUT_DIR`.

| File | Contents |
|---|---|
| `SUMMARY.md` | One-page result. Starts with `INCOMPLETE - NOT USABLE AS EVIDENCE` and the reasons when anything is missing. |
| `per-check.csv` | One row per collector call: run, check, database, client wall ms, server ms, CPU ms, reads, writes, rows, tempdb KB, and whether it matched a capture event. |
| `tempdb.json` | Per-check tempdb readings (KB) from the tempdb pass. Missing when the pass failed or was skipped. |
| `meta.txt` | Step log: image id, server version, container limits, workload counts, cleanup and the final `RESULT:` line. |
| `calls-N.json` | Collector run N: every call with check id, database, client timing, text hash and run token, plus `complete` and `incomplete_reasons`. |
| `run-N.out`, `run-N.err`, `runs.log` | Collector run output. |
| `workload.log` | One `ok` or `fail` line per background workload pass. |
| `xe-raw.txt` | Capture export, one event per line, plus the file-count trailer. |
| `tempdb-pass.sql`, `tempdb-plan.json`, `tempdb-raw.txt` | Tempdb pass script, plan and raw output. |
| `xe-raw.txt.err`, `tempdb-raw.txt.err`, `tempdb-script.err`, `tempdb-parse.err` | Error output of the export, the tempdb pass, and the tempdb script and parse steps. |

## Exit codes

The driver's own exit codes:

| Exit | Meaning |
|---|---|
| 0 | Complete: every run, the workload, the capture, the tempdb pass and the join are complete. |
| 2 | Refused, or container setup failed (bad variable, existing output folder or container, missing `setsid`, wrong image, docker create or start failed, server not ready). |
| 3 | A setup SQL script failed. Its output is withheld, because a failed batch can echo values. |
| 4 | Finished but INCOMPLETE. Not evidence. Reasons are in `meta.txt`, and in `SUMMARY.md` when it was written (see below). |
| 130 | Interrupted (INT). |
| 143 | Interrupted (TERM). |

Only exit 0 is evidence. Judge a run by the driver's exit code and the last
`RESULT:` and `WARNING:` lines of `meta.txt`, not by `SUMMARY.md` alone:

- When no collector run wrote a calls file, the driver exits 4 before the join, so
  there is no `SUMMARY.md` or `per-check.csv`.
- The exit-time cleanup (capture stop, container stop or remove) runs after
  `SUMMARY.md` is written. If it fails, the driver turns exit 0 into exit 4 and
  writes a `WARNING:` line to `meta.txt` only. `SUMMARY.md` then still looks
  complete, but the run is not evidence. A cleanup failure never changes an exit
  code that is already nonzero.

Exit 4 covers every incomplete measurement, including:

- a collector run that exited nonzero. `measure_collector.py` exits 5 when some checks
  returned errors and 6 when some databases were skipped (unusual names), so they
  were not measured. The driver records `collector run N exit 5` or `exit 6` and ends
  with 4;
- background workload failures, or workload sessions still open after `WL_WAIT`;
- a capture stop, export or cleanup step that failed or timed out;
- a capture that rolled over or has another file count (events may be lost);
- a tempdb pass that failed or was skipped;
- capture events that do not match a call, fall outside the call's time window, or
  carry no run token of these runs.

Helper scripts, when run by hand: `aggregate.py` exits 4 under `--strict` when the
result is incomplete; `tempdb_pass.py` exits 2 on refused input and 4 when its parse
finds the pass incomplete.

## Reading the numbers

- Read `SUMMARY.md` first. If it says INCOMPLETE, the numbers are not evidence.
- Server numbers come from the `sql_batch_completed` event for `hc_reader`: duration,
  CPU, logical and physical reads, writes. Client wall time also includes docker exec,
  sqlcmd start and login, so it is an upper bound on the client side, not server CPU.
- Cold vs warm. "Per run" lists totals for each run; "Per check" shows the median of
  the runs. Run 1 is the first collector run after the container started. It is the
  closest this lab gets to a cold run, so read its physical reads in "Per run" as the
  upper bound. It is not a true cold cache: the seed and workload steps have already
  read the demo database. Later runs are warm. The per-check median mostly reflects
  warm runs.
- tempdb readings are warm-cache numbers. The pass runs each check once, after the
  timed runs, as `sa` under `EXECUTE AS LOGIN = 'hc_reader'` in one session. A reading
  is pages allocated (user and internal objects), not pages held.
- Batches that look like per-connection client setup are listed separately and left
  out of the per-check numbers. That is a structural match, not proof of the sender.
- One small container with a tiny database and a light workload shows the order of
  cost, not a promise for a large production server. Catalog checks grow with object
  count; plan cache and file checks grow with plan cache size and file count.

## Run token limit (trusted lab only)

Each collector run makes a random token (`hcload-` plus 16 hex digits) and sends it as
the sqlcmd workstation name (`-H`). The capture reads it back per event, so the join
can tell one run's events from another run's or from an earlier capture.

The token is client-supplied correlation, not provenance or authentication. It
separates runs only when every client on the lab server is isolated and trusted. It
gives no protection against a client that copies or forges a token. Do not run this
lab on a shared server, and do not treat its output as proof of who sent a query.
