-- LAB ONLY. Never run this on a real server.
-- Plants the S69 (remote login timeout, access check cache) fixture on a throwaway container:
--   'remote login timeout (s)' = 0 (dynamic) -> S69 lists one 'remote login timeout (s)' row,
--     0 in use and configured;
--   'access check cache bucket count' = 256 (advanced, dynamic) -> one row, 256 in use and configured;
--   'access check cache quota' = 1024 (advanced, dynamic) -> one row, 1024 in use and configured.
-- 256 and 1024 are the sizes SQL Server 2016 and later picks for 0 on x64 (Microsoft Learn), at the
-- recommended 1:4 ratio, so the cache behaves as it did; only the option values differ.
-- remote login timeout 0 only stops this server's outgoing linked server logins from timing out; the
-- lab never logs in to a linked server (the S43 linked servers are never queried), so nothing can wait.
-- The pending and not-judged branches are proven offline only.
-- This seed changes no other option: it needs 'show advanced options' already 1 in use and configured
-- (earlier lab seeds such as seed-workers.sql turn it on), and it refuses to run while any dynamic
-- option has a configured value waiting (this seed's own RECONFIGURE would apply it as a side effect).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the three options as sa, and lab/assert-loginacc.py predicts every column
-- of the reader's S69 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: the three options at their defaults (10, 0 and 0), in use and configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'remote login timeout (s)'
               AND CAST(value AS bigint) = 10 AND CAST(value_in_use AS bigint) = 10)
  THROW 50246, 'seed-loginacc: remote login timeout (s) is not the default 10 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'access check cache bucket count'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0)
  THROW 50247, 'seed-loginacc: access check cache bucket count is not the default 0 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'access check cache quota'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0)
  THROW 50248, 'seed-loginacc: access check cache quota is not the default 0 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50249, 'seed-loginacc: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50250, 'seed-loginacc: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'remote login timeout', 0;
EXEC sp_configure 'access check cache bucket count', 256;
EXEC sp_configure 'access check cache quota', 1024;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-loginacc.py expects: each option in use and
-- configured at the planted value, and dynamic.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'remote login timeout (s)'
               AND CAST(value_in_use AS bigint) = 0 AND CAST(value AS bigint) = 0
               AND CAST(is_dynamic AS int) = 1)
  THROW 50251, 'seed-loginacc: remote login timeout (s) is not 0 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'access check cache bucket count'
               AND CAST(value_in_use AS bigint) = 256 AND CAST(value AS bigint) = 256
               AND CAST(is_dynamic AS int) = 1)
  THROW 50252, 'seed-loginacc: access check cache bucket count is not 256 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'access check cache quota'
               AND CAST(value_in_use AS bigint) = 1024 AND CAST(value AS bigint) = 1024
               AND CAST(is_dynamic AS int) = 1)
  THROW 50253, 'seed-loginacc: access check cache quota is not 1024 in use and configured, or not dynamic.', 1;
PRINT 'seed-loginacc: remote login timeout 0, access check cache bucket count 256 and quota 1024 in use and configured';
GO
