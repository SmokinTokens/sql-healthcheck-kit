# Compare two runs (re-check)

Back to the [README](../README.md).

After fixes, run the check again into a new folder, then compare the two JSON files:

```sh
python3 -m sqlhc.compare first/results.json recheck/results.json --out compare-out
```

This writes `compare.md` and `compare.json`. The tool reads two files; it never connects to a
server.

Use the same kit version for both runs. `results.json` records the kit version and a hash of the
checks (`kit`); compare prints a warning when the two files differ, or when a file has no such
record because an older kit made it. Older files still load.

## What each status means

Each finding row is one item, matched by check, scope and the check's key columns (login, table +
index, ...). Items are **fixed**, **new**, **changed** (same item, other values moved),
**unchanged** or **unknown**.

An error is never shown as a fix. An item is **unknown** when the two files cannot show what
happened, and its line in the report says why. The main cases:

- A check that errored, or that returned malformed rows.
- A finding in a database that only one run checked, for example because the database is offline,
  dropped or renamed. The same holds when the database list could not be read.
- An item that drops out of a full list. S13 and S21, for example, return only a top 10 / top 15, so
  the item may only have been ranked out.
- A check that is in a file but not in this tool. It is not compared.
- Results of a database that the file's own list does not name. They are not compared.

## After a server restart

S13, S21, S54 and D05 read counters or caches that a server restart empties. If the server restarted
between the runs, or if the files cannot rule it out, an item that drops out there is **unknown**,
not fixed, and its line says why. A D05 item that appears is then unknown too, because the restart
also sets the read counter to 0.

To find a restart, the tool reads the uptime in S01 and the start time of both files (in UTC; a file
from an older kit has only the local time, so there the tool allows for a time-zone difference). It
needs the clocks to be right. The margins are wide on purpose: when the server had been up for only
about a day before the first run (about two days with a file from an older kit), the tool says that
it cannot rule a restart out.

Counters can be cleared without a restart (for example when a database goes offline); the tool
cannot see that.

## Checks that never show fixed

- **S22:** a suspect page that is no longer listed may have been repaired, or somebody only deleted
  the row from msdb. Run `DBCC CHECKDB` to know.
- **S24:** a failed job that drops out may only have left the 7-day window or been purged from Agent
  history. Check the job's next runs instead.
- **S26, S27, S29 and S31:** they read backup history or one free-space value, so a row can drop out
  without a fix. [All checks](checks.md) says why for each one.
