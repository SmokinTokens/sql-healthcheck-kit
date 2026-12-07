-- LAB ONLY. Never run this on a real server.
-- Plants the S66 (min server memory, cursor threshold) fixture on a throwaway container:
--   'min server memory (MB)' = 512 (dynamic, so in use once reconfigured; far below max server
--     memory, which stays at the default 2147483647) -> S66 lists one 'min server memory (MB)'
--     row, 512 in use and configured, concern low;
--   'cursor threshold' = 1000 (dynamic) -> S66 lists one 'cursor threshold' row, 1000 in use and
--     configured, concern low.
-- 512 MB is well below the memory a SQL Server container needs (2 GB or more), so the floor does
-- not squeeze the lab. The near-max (medium), pending and not-judged branches are proven offline
-- only: the lab never sets min server memory near max server memory.
-- These options are advanced options. This seed changes no other option: it needs
-- 'show advanced options' already 1 in use and configured (earlier lab seeds such as
-- seed-workers.sql turn it on) and fails loudly otherwise.
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the three options as sa, and lab/assert-minmem.py predicts every
-- column of the reader's S66 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: min server memory configured 0 (in use 0, 8 or 16), cursor threshold -1,
-- and max server memory at the default (so the planted 512 is far from it).
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'min server memory (MB)'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) IN (0, 8, 16))
  THROW 50220, 'seed-minmem: min server memory (MB) is not the default 0 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'cursor threshold'
               AND CAST(value AS bigint) = -1 AND CAST(value_in_use AS bigint) = -1)
  THROW 50221, 'seed-minmem: cursor threshold is not the default -1 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'max server memory (MB)'
               AND CAST(value AS bigint) = 2147483647 AND CAST(value_in_use AS bigint) = 2147483647)
  THROW 50222, 'seed-minmem: max server memory (MB) is not the default 2147483647; the fixture expects it.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50223, 'seed-minmem: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
GO
EXEC sp_configure 'min server memory (MB)', 512;
EXEC sp_configure 'cursor threshold', 1000;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-minmem.py expects: both options in use and
-- configured at the planted values and dynamic, and max server memory still at the default.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'min server memory (MB)'
               AND CAST(value_in_use AS bigint) = 512 AND CAST(value AS bigint) = 512
               AND CAST(is_dynamic AS int) = 1)
  THROW 50224, 'seed-minmem: min server memory (MB) is not 512 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'cursor threshold'
               AND CAST(value_in_use AS bigint) = 1000 AND CAST(value AS bigint) = 1000
               AND CAST(is_dynamic AS int) = 1)
  THROW 50225, 'seed-minmem: cursor threshold is not 1000 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'max server memory (MB)'
               AND CAST(value AS bigint) = 2147483647 AND CAST(value_in_use AS bigint) = 2147483647)
  THROW 50226, 'seed-minmem: max server memory (MB) moved away from the default.', 1;
PRINT 'seed-minmem: min server memory 512 MB and cursor threshold 1000 in use and configured; max server memory at default';
GO
