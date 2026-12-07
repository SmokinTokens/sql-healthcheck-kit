-- LAB ONLY. Never run this on a real server.
-- Plants the S65 (blocked process threshold) fixture on a throwaway container:
--   server option 'blocked process threshold (s)' = 3 (dynamic, so in use after RECONFIGURE)
--     -> S65 lists one row: 3 in use, 3 configured, concern medium (under 5 seconds).
-- The 5-or-more (low), pending and not-judged branches are proven offline only.
-- 'blocked process threshold' is an advanced option. This seed changes no other option: it needs
-- 'show advanced options' already 1 in use and configured (earlier lab seeds such as
-- seed-workers.sql turn it on) and fails loudly otherwise.
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the option as sa, and lab/assert-bpt.py predicts every column of the
-- reader's S65 row from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name = 'blocked process threshold (s)'
             AND (CAST(value_in_use AS int) <> 0 OR CAST(value AS int) <> 0))
  THROW 50210, 'seed-bpt: blocked process threshold (s) is not the default 0 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50211, 'seed-bpt: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
GO
EXEC sp_configure 'blocked process threshold', 3;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-bpt.py expects: 3 in use and configured, and
-- the option dynamic.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'blocked process threshold (s)' AND CAST(value_in_use AS int) = 3
                 AND CAST(value AS int) = 3 AND CAST(is_dynamic AS int) = 1)
  THROW 50212, 'seed-bpt: blocked process threshold (s) is not 3 in use and configured, or not dynamic.', 1;
PRINT 'seed-bpt: blocked process threshold 3 seconds in use and configured';
GO
