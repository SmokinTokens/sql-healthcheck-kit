-- LAB ONLY. Never run this on a real server.
-- Plants the S57 (more surface-area options) fixture on a throwaway container:
--   server option 'Database Mail XPs' = 1 (dynamic, so in use after RECONFIGURE)
--   -> S57 lists one 'Database Mail XPs' row.
-- 'remote access' is left as the container has it (default 1, static) and is listed as-is.
-- 'external scripts enabled' and 'polybase enabled' (where present) stay off: they are the
-- negative controls, and their branches are proven offline only (the lab never turns on
-- external code execution or external data access).
-- No mail profile, account or message is created: only the option is turned on.
-- 'Database Mail XPs' is an advanced option, so 'show advanced options' is turned on first.
-- lab/run-lab.sh then reads the four options as sa, and lab/assert-surface2.py predicts every
-- column of the reader's S57 rows from that read.
-- This seed runs RECONFIGURE, which clears the plan cache, so run-lab.sh runs it BEFORE
-- seed-plancache.sql.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name IN ('external scripts enabled', 'polybase enabled')
             AND (CAST(value_in_use AS int) <> 0 OR CAST(value AS int) <> 0))
  THROW 50140, 'seed-dbmailxps: external scripts enabled or polybase enabled is not off before seeding; use a fresh lab container.', 1;
GO
EXEC sp_configure 'show advanced options', 1;
RECONFIGURE;
GO
EXEC sp_configure 'Database Mail XPs', 1;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-surface2.py expects: Database Mail XPs on in
-- use and configured, and the two controls still off.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'Database Mail XPs'
               AND CAST(value_in_use AS int) = 1 AND CAST(value AS int) = 1)
  THROW 50141, 'seed-dbmailxps: Database Mail XPs is not 1 in use and configured.', 1;
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name IN ('external scripts enabled', 'polybase enabled')
             AND (CAST(value_in_use AS int) <> 0 OR CAST(value AS int) <> 0))
  THROW 50142, 'seed-dbmailxps: a control option moved away from 0.', 1;
PRINT 'seed-dbmailxps: Database Mail XPs on; external scripts and polybase off';
GO
