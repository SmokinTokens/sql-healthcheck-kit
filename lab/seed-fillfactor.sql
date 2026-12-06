-- LAB ONLY. Never run this on a real server.
-- Plants the S58 (server default fill factor) fixture on a throwaway container:
--   server option 'fill factor (%)' configured 90. The option is static (is_dynamic = 0), and the
--   lab never restarts, so the value in use stays at the default 0 -> S58 lists one row:
--   0 in use, 90 configured, pending a service restart.
-- The 'below 100 in use' branches need a restart and are proven offline only.
-- 'fill factor (%)' is an advanced option. This seed changes no other option: it needs
-- 'show advanced options' already 1 in use and configured (earlier lab seeds such as seed-workers.sql turn it on)
-- and fails loudly otherwise.
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the option as sa, and lab/assert-fillfactor.py predicts every column
-- of the reader's S58 row from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name = 'fill factor (%)'
             AND (CAST(value_in_use AS int) <> 0 OR CAST(value AS int) <> 0))
  THROW 50150, 'seed-fillfactor: fill factor (%) is not the default 0 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50153, 'seed-fillfactor: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
GO
EXEC sp_configure 'fill factor', 90;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-fillfactor.py expects: 90 configured, the
-- default 0 still in use (static option, no restart), and the option static.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'fill factor (%)' AND CAST(value AS int) = 90)
  THROW 50151, 'seed-fillfactor: fill factor (%) is not configured 90.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'fill factor (%)' AND CAST(value_in_use AS int) = 0
                 AND CAST(is_dynamic AS int) = 0)
  THROW 50152, 'seed-fillfactor: fill factor (%) is not 0 in use and static (a restart or a dynamic option?).', 1;
PRINT 'seed-fillfactor: fill factor configured 90; 0 in use until a restart';
GO
