# Design: post-quantum context checks (not built yet)

Status: proposal. No check in the kit does this today. Facts were read on 2026-12-27.
The SQL below has not been run on any SQL Server.

## Rule

The kit never says a server is quantum-safe, ready or compliant. T-SQL can show
that hybrid post-quantum TLS is **not possible** in two cases: SQL Server older
than 2022, and SQL Server 2022 on Linux. It cannot show that a connection used
it. Everything else is **UNKNOWN**.

## Facts

1. Hybrid ML-KEM key exchange needs TLS 1.3. SQL Server uses TLS 1.3 only with
   TDS 8.0 (`Encrypt=Strict`), from SQL Server 2022; on Linux from SQL Server 2025.
   TDS 8.0 can also run on TLS 1.2, so TDS 8.0 alone proves neither. [1][2]
2. Windows Server 2022 has TLS 1.3 but no hybrid groups. Windows Server 2025 has
   them from KB5099536 (build 26100.33158), **off by default**. Windows 11 24H2
   and later also has them, after an update, off by default. [3][4][11]
3. The client must support and enable a matching group too. Enabling a group does
   not mean a connection uses it. Schannel does not report the negotiated group
   per connection; a packet capture of the ServerHello does. [3] One third-party
   test saw Windows Server 2022 accept the enable command and still negotiate a
   classical group. [14]
4. The documented algorithms for `CREATE ASYMMETRIC KEY` are RSA only. [8]
   Microsoft says to plan replacements for RSA key wrapping. [9] A longer RSA key
   is not post-quantum.

## What plain T-SQL can show

| Item | Source | Limit |
|---|---|---|
| SQL Server major version | `SERVERPROPERTY` | Azure editions: platform decides, UNKNOWN |
| Windows build (context only) | `@@VERSION` banner [10] | May differ from the retail OS (host, VM or container). No update revision, so KB5099536 is not proven |
| Encryption of current connections | `sys.dm_exec_connections.encrypt_option` [5] | Snapshot only |
| TDS version value | `protocol_version` [5] | The value for TDS 8.0 is not documented on that page |
| Certificate key length | `sys.certificates.key_length` [6] | No algorithm column |
| Asymmetric key algorithm and length | `sys.asymmetric_keys` [7] | Per database |

## What it cannot show (stays UNKNOWN)

- The TLS version and the key exchange group of any connection.
- Which groups Schannel (or OpenSSL on Linux) has enabled.
- Whether clients can use a hybrid group.
- The algorithm of the TLS server certificate.
- Force Strict Encryption, within the kit rules: the guard refuses `xp_` calls.
  Whether `sys.dm_server_registry` returns that value is not verified, so this
  design does not use it.

Scope: client connections to the Database Engine. Availability group and
mirroring endpoints, linked servers and other outbound connections are not covered.

## Proposed checks

All are severity `info` (context, never a finding) (assumed). No new grants:
the reader login already has VIEW SERVER STATE and VIEW ANY DEFINITION.
Ids are the next free ones today.

### S77: can this server use hybrid post-quantum TLS at all?

Only two verdicts exist: `NOT POSSIBLE` and `UNKNOWN`.

```sql
SELECT CAST(o.major AS varchar(4)), ISNULL(CAST(b.build AS varchar(10)), 'unknown'),
 CASE
  WHEN o.edition IS NULL OR o.edition NOT IN (2, 3, 4) OR o.major IS NULL THEN 'UNKNOWN: edition or version not assessed'
  WHEN o.major < 16 THEN 'NOT POSSIBLE: SQL Server older than 2022 has no TLS 1.3'
  WHEN o.banner LIKE N'%on Linux%' AND o.major = 16 THEN 'NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3'
  WHEN o.banner LIKE N'%on Linux%' THEN 'UNKNOWN: Linux TLS library settings are not visible'
  WHEN o.banner LIKE N'%on Windows%' AND b.build IN (14393, 17763, 20348) THEN 'UNKNOWN: reported Windows Server build has no hybrid groups, confirm the OS on the host'
  ELSE 'UNKNOWN: update level, enabled groups and negotiated group are not visible'
 END
FROM (SELECT CAST(SERVERPROPERTY('EngineEdition') AS int) AS edition,
  CAST(SERVERPROPERTY('ProductMajorVersion') AS int) AS major, @@VERSION AS banner) o
CROSS APPLY (SELECT NULLIF(CHARINDEX(N'(Build ', o.banner), 0) + 7 AS s) p
CROSS APPLY (SELECT TRY_CAST(SUBSTRING(o.banner, p.s, NULLIF(CHARINDEX(N':', o.banner, p.s), 0) - p.s) AS int) AS build) b
```

The Windows build never gives `NOT POSSIBLE`. The banner comes from the host, VM
or container and may differ from the retail OS. [10] The report shows the build
it read, so a person can confirm it on the host. 14393, 17763 and 20348 are
Windows Server 2016, 2019 and 2022. [15]

### S78: current connections (value shown raw)

```sql
SELECT CONVERT(varchar(10), CONVERT(binary(4), protocol_version), 1), encrypt_option, net_transport, COUNT(*)
FROM sys.dm_exec_connections
WHERE protocol_type = 'TSQL'
GROUP BY protocol_version, encrypt_option, net_transport
```

No "TDS 8.0" label yet. Microsoft's SqlClient test code uses `0x08000000` as the
TDS 8.0 wire value [12], but the protocol specification says TDS 8.0 takes its
version from the TLS handshake and ignores the login field [13]. So first see in
a throwaway lab what the DMV reports for a strict connection.

### S79 (master) and D13 (each user database): public-key inventory

`msdb` and `model` are not covered.

```sql
SELECT 'certificate', name, 'not shown by the catalog', key_length
FROM sys.certificates WHERE name NOT LIKE N'##%'
UNION ALL
SELECT 'asymmetric key', name, ISNULL(algorithm_desc, 'unknown'), key_length
FROM sys.asymmetric_keys WHERE name NOT LIKE N'##%'
```

Report text: "Public-key objects for your cryptography inventory. RSA of any
length is not post-quantum. Do not drop or replace a certificate or key because
of this list: TDE databases and encrypted backups need it to restore."

## Build notes (next step)

1. Tests first: the guard accepts each query; no verdict or report text contains
   "safe", "ready" or "compliant"; a failed check shows as not run. A NULL
   edition or version, any Windows banner, and a build of 0, -1 or unreadable
   text never give `NOT POSSIBLE` on SQL Server 2022 or later.
2. Redaction must cover certificate and key names (same treatment as S29).
3. Add `docs/checks.md` entries with the limits above.
4. Lab: one assert per check, registered for lab proofs. Changing the shared lab
   files makes every bound sample proof stale, so do the lab run on the final head.
5. Lab also answers: the `protocol_version` of a strict connection, and whether
   the `@@VERSION` build parse works on Windows (the lab is Linux).

## Sources

1. https://learn.microsoft.com/en-us/sql/relational-databases/security/networking/tls-1-3
2. https://learn.microsoft.com/en-us/sql/relational-databases/security/networking/tds-8
3. https://learn.microsoft.com/en-us/security/saf/foundations/tls-1-3
4. https://learn.microsoft.com/en-us/windows/win32/secauthn/tls-supported-groups-in-windows-11-24h2-and-later
5. https://learn.microsoft.com/en-us/sql/relational-databases/system-dynamic-management-objects/sys-dm-exec-connections-transact-sql
6. https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-certificates-transact-sql
7. https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-asymmetric-keys-transact-sql
8. https://learn.microsoft.com/en-us/sql/t-sql/statements/create-asymmetric-key-transact-sql
9. https://learn.microsoft.com/en-us/azure/well-architected/security/encryption
10. https://learn.microsoft.com/en-us/sql/t-sql/functions/version-transact-sql-configuration-functions
11. https://techcommunity.microsoft.com/blog/post-quantum-crypto-tech-blog/windows-tls-1-3-and-post-quantum-crypto-faq/4556389
12. https://github.com/dotnet/SqlClient/blob/main/src/Microsoft.Data.SqlClient/tests/tools/TDS/TDS/TDSVersion.cs
13. https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-tds/6809de85-1665-44ad-a459-6f6621e02257
14. https://www.dbi-services.com/blog/sql-server-are-you-really-post-quantum-compliant-if-you-run-sql-server-2025 (third party)
15. https://learn.microsoft.com/windows/release-health/windows-server-release-info
