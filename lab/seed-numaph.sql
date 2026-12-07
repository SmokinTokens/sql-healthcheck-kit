-- LAB ONLY. Never run this on a real server.
-- Plants the S71 (automatic soft-NUMA disabled, PH timeout) fixture on a throwaway container:
--   'PH timeout (s)' = 120 (advanced, dynamic) -> S71 lists one 'PH timeout (s)' row, 120 in use and
--     configured;
--   'automatic soft-NUMA disabled' = 1 configured (advanced, static) -> one 'automatic soft-NUMA
--     disabled' row with the default 0 still in use and the configured 1 waiting for a service restart.
--     The lab never restarts the container, so the row stays pending; lab/assert-numaph.py expects it
--     exactly as sa reads it.
-- Order matters. PH timeout is set first with sp_configure and RECONFIGURE. Soft-NUMA is turned off
-- last, with ALTER SERVER CONFIGURATION SET SOFTNUMA OFF (the way Microsoft Learn documents; Learn says
-- a later RECONFIGURE can set a pending SOFTNUMA change back). If the engine refuses that statement,
-- the seed falls back to sp_configure 'automatic soft-NUMA disabled', 1 without RECONFIGURE (a
-- static option keeps the configured value pending either way). No later lab seed runs RECONFIGURE.
-- PH timeout only changes how long the full-text protocol handler waits to connect; the lab has no
-- full-text population that depends on it. A pending soft-NUMA value changes nothing until a restart.
-- The not-judged branch and the in-use soft-NUMA branch are proven offline only.
-- This seed changes no other option: it needs 'show advanced options' already 1 in use and configured
-- (earlier lab seeds such as seed-workers.sql turn it on), and it refuses to run while any dynamic
-- option has a configured value waiting (this seed's own RECONFIGURE would apply it as a side effect).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the two options as sa, and lab/assert-numaph.py predicts every column of
-- the reader's S71 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: both options at their defaults (0 and 60), in use and configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'automatic soft-NUMA disabled'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0)
  THROW 50260, 'seed-numaph: automatic soft-NUMA disabled is not the default 0 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'PH timeout (s)'
               AND CAST(value AS bigint) = 60 AND CAST(value_in_use AS bigint) = 60)
  THROW 50261, 'seed-numaph: PH timeout (s) is not the default 60 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50262, 'seed-numaph: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50263, 'seed-numaph: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'PH timeout', 120;
RECONFIGURE;
GO
-- Soft-NUMA last, after the only RECONFIGURE.
BEGIN TRY
  EXEC (N'ALTER SERVER CONFIGURATION SET SOFTNUMA OFF;');
END TRY
BEGIN CATCH
  PRINT 'seed-numaph: ALTER SERVER CONFIGURATION SET SOFTNUMA refused; using sp_configure without RECONFIGURE';
END CATCH;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'automatic soft-NUMA disabled'
               AND CAST(value AS bigint) = 1)
  EXEC sp_configure 'automatic soft-NUMA disabled', 1;
GO
-- Fail loudly if the fixture is not what lab/assert-numaph.py expects: PH timeout 120 in use and
-- configured and dynamic; automatic soft-NUMA disabled 1 configured, 0 still in use, and static.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'PH timeout (s)'
               AND CAST(value_in_use AS bigint) = 120 AND CAST(value AS bigint) = 120
               AND CAST(is_dynamic AS int) = 1)
  THROW 50264, 'seed-numaph: PH timeout (s) is not 120 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'automatic soft-NUMA disabled'
               AND CAST(value_in_use AS bigint) = 0 AND CAST(value AS bigint) = 1
               AND CAST(is_dynamic AS int) = 0)
  THROW 50265, 'seed-numaph: automatic soft-NUMA disabled is not 1 configured with 0 in use, or not static (a restart?).', 1;
PRINT 'seed-numaph: PH timeout 120 in use and configured; automatic soft-NUMA disabled 1 configured, 0 in use';
GO
