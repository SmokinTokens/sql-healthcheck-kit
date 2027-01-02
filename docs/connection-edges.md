# Connection problems: ports, named instances and encryption

Read this if step 2 or step 3 of [run-the-collector.md](run-the-collector.md) cannot connect.
The checks below were run in a lab, not on a production server. See the end of this page for how.

## 1. Which `-S` value to use

| Your server | Use | Result in the lab |
|---|---|---|
| Default instance on port 1433 | `-S sql01` | works (a bare name fails when the server uses another port) |
| Any instance on another port, for example 14333 | `-S sql01,14333` | works |
| Same, forced TCP | `-S tcp:sql01,14333` | works |
| Named instance, port known | `-S 'sql01\PROD,14333'` | works (the port wins; the name is not checked) |
| Named instance, port not known | `-S 'sql01\PROD'` | not tested (no SQL Server Browser in the lab). Per Microsoft's docs it needs SQL Server Browser (UDP 1434), which SQL Server on Linux does not have |
| `host:port` with a colon | do not use | fails: sqlcmd reads it as a host name |

Use the same value in `--server` for the collector. Keep single quotes around a value
with a backslash.

Do not know the port? Ask the person who runs the server, or run this as an admin
on a connection that works:

```sql
SELECT local_tcp_port FROM sys.dm_exec_connections WHERE session_id = @@SPID;
```

## 2. Encryption and certificates

sqlcmd 18 (ODBC Driver 18) encrypts by default (`Encrypt=Mandatory`) and checks the
server certificate. The collector does the same. Choose one:

1. **Best:** the server has a certificate from a CA your machine trusts, and you
   connect with the name that is in the certificate. No extra flag. Lab: works.
2. **Accept the server's certificate without a check:** add `-C` to `sqlcmd` and
   `--trust-cert` to the collector (same as `TrustServerCertificate=yes`). The
   connection is still encrypted, but the client does not prove who the server is,
   so anyone who can intercept the connection can pretend to be the server.
   Use it only in an isolated, disposable test lab. On production servers, use
   option 1: a trusted certificate and the host name that is in it.

`-No` (Optional) does not help when the server forces encryption: the lab still
gave the certificate error.

**Strict encryption (`-Ns`, TDS 8.0):** the collector does not support it. It has no
`-N` option and always uses sqlcmd's default (Mandatory). If your server forces
Strict, the collector cannot connect, so this kit cannot check it. In the lab,
SQL Server 2022 on Linux refused every Strict connection, also with `-C` and with
`-J`/`-F`. A public report shows the same on the 2022 Linux container
(https://github.com/microsoft/mssql-docker/issues/878; a later comment there says
2025 works). Microsoft documents Strict for SQL Server 2022 and later
(https://learn.microsoft.com/en-us/sql/relational-databases/security/networking/connect-with-strict-encryption).
These are public sources, not lab results. The collector was not tested against them.

## 3. Error texts and what they mean

The collector prints only the FIRST line of the sqlcmd error, after
`could not connect or run the privilege probe:`. Run the same `-S` value with plain
`sqlcmd -Q "SELECT 1"` to see all lines.

| You see (Linux client, ODBC Driver 18.7) | Cause | Fix |
|---|---|---|
| `SSL Provider: [error:0A000086:SSL routines::certificate verify failed:unable to get local issuer certificate]` | The certificate is self-signed or from a CA your machine does not trust | Option 1 or 2 in section 2 |
| `SSL Provider: [error:0A000086:SSL routines::certificate verify failed:subject name does not match host name]` | The CA is trusted, but the name in `-S` is not in the certificate | Connect with the name in the certificate (often the full DNS name), or option 2 |
| `Login timeout expired.` then `TCP Provider: Error code 0x2749.` and `A network-related or instance-specific error ...` | Nothing answers on that port (wrong port, or the default 1433 when the server uses another one), or a firewall | Add the right `,port` |
| `Login timeout expired.` then `SQL Server Network Interfaces: Error Locating Server/Instance Specified [xFFFFFFFF].` | Named instance without a port, and SQL Server Browser did not answer | Use `'host\INSTANCE,port'` |
| `Login timeout expired.` then `TCP Provider: Error code 0x2AF9.` | A colon in `host:port`: the host name is not found | Use a comma: `host,port` |
| `TCP Provider: Error code 0x2746.` then `Client unable to establish connection.` | Strict (`-Ns`) refused by the server | Use the default (Mandatory) if the server allows it; otherwise see section 2 |

The step 2 note in the main guide quotes `certificate chain was issued by an
authority that is not trusted`. That is the text Windows clients commonly show
(not tested here). On Linux the lab showed the `SSL Provider` lines above instead.

When the collector itself fails, you see one line only, for example:

```
could not connect or run the privilege probe: Sqlcmd: Error: Microsoft ODBC Driver 18 for SQL Server : Login timeout expired.
```

That line alone does not say whether the port, the instance name or a firewall is
wrong. Use the sqlcmd test above.

**The connection breaks during the run.** What you see depends on the moment:

- The first query already fails: the `could not connect` line above, and no report.
- It breaks before the collector has read the rights of the login in each database:
  `refusing to run: could not read the rights of the login in master, msdb, model (...)` and no report. The
  sqlcmd error stands in the brackets. This text does not say that the login has too many rights, so test
  the connection before you change any rights.
- It breaks during the database checks: the collector still writes a report, but with exit code 1 and
  `errors` above 0. Both report files say `INCOMPLETE` above the top findings, and the list "Check errors"
  is at the end. Such a report can miss findings. Do not use it: run the check again with a new folder name.

**The server stops answering.** The collector waits 120 seconds for each query. Then it stops `sqlcmd`, and
that check gets the error `no answer in 120 s, so sqlcmd was stopped`. After two such queries with no good
answer between them, it sends no more queries: each check that is left gets the error
`not run: earlier queries got no answer, so no more were sent`. What you get then depends on the moment, as
above. Two slow checks in a row on a busy server have the same effect, so run the check again at a quiet time.

## 4. Which sqlcmd to use

Use the ODBC `sqlcmd` from `mssql-tools18`. That is the version the tool is tested with.

The newer Go `sqlcmd` is not supported with a SQL login: its `-X1` mode ignores `SQLCMDPASSWORD`, so
the tool stops at start-up with a clear message. A `sqlcmd` that cannot be identified (its
`--version` check fails or times out) is refused for a SQL login in the same way. Windows
authentication with Go `sqlcmd` parses cleanly in offline tests but has no live run yet.

On Windows without WSL, two builds of the ODBC `SQLCMD.EXE` were tested, each with a local server:
15.0.1300.359 with a SQL login and SQL Server 17.0 Express, and 16.0.1000.6 with a Windows login and
SQL Server 2022 Developer. See [Windows without WSL](windows.md).

## How this was tested

Throwaway SQL Server 2022 container (16.0.4325.4 CU28) with `tcpport = 14333`,
`forceencryption = 1`, `tlsprotocols = 1.2` and a lab certificate (CN and SAN
`sqllab.test`) signed by a throwaway lab CA. Client: sqlcmd 18.7.0001.1 inside the
container, login `hc_reader` from `sql/grant-reader.sql`. 19 sqlcmd cases and 6
collector cases. Every sqlcmd case that worked read `encrypt_option = TRUE` and
`local_tcp_port = 14333` back from `sys.dm_exec_connections`. The collector cases
that worked used the same server settings; their own output does not show these values. In this run the
collector used the lab-only `--docker` option.

**From a second container.** On 2027-01-01 `lab/run-remote.py` ran the kit (version 0.4.0) from a second
container, over a private container network on one machine. Server: SQL Server 2022 (16.0.4325.4 CU28).
Client: sqlcmd 18.7.0001.1 and Python 3.13.15, login `hc_reader`, no `--docker` and no `--trust-cert`, so the
client checked the certificate. The result:

- The bare name on port 1433 and the name with port 14333 each gave a full report with no check error.
  Both connections were encrypted TCP from another address.
- The run on port 1433 listed the same findings as two `--docker` runs on the same server.
- An unknown certificate authority, a name that is not in the certificate and a wrong port each gave an
  error and no report.
- The driver cut the network before the last server check: no report, and the text that the rights could
  not be read. It cut the network before the fifth database check: a report with 9 of 84 checks as
  errors, and 26 findings in place of 31. Both report files said `INCOMPLETE` above the top findings.

The limit for a server that does not answer (section 3) has offline tests only.

This was Linux to Linux on one machine, not a real network with a firewall. The output of the run is not in
this repository.

**Not tested.** These connection cases were not tested with a Windows client, a SQL Server on Windows, a
server on another physical machine, SQL Server Browser, SQL Server 2025 or Azure SQL. The checks
themselves also ran on other versions: see [Tested on](../README.md#tested-on).

**TLS 1.3.** Another lab run with `tlsprotocols = 1.2,1.3` did not accept any connection
(manual sqlcmd probe as sa; the matrix script stopped at its readiness wait). Mandatory gave `Unable to complete login process due to delay in login response`;
Strict gave 0x2746. The cause was not proven; issue #878 cites the Microsoft Learn
TLS 1.3 page as listing Windows only for TLS 1.3 support.
