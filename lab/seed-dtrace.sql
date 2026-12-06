-- LAB ONLY. Never run this on a real server.
-- Plants the S51 (default trace turned off) fixture on a throwaway container:
--   server option 'default trace enabled' = 0 (in use and configured) -> S51 lists one row
-- 'default trace enabled' is an advanced option, so 'show advanced options' is turned on first.
-- lab/run-lab.sh then reads the option as sa, and lab/assert-dtrace.py predicts every
-- column of the reader's S51 row from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'default trace enabled'
               AND CAST(value_in_use AS int) = 1 AND CAST(value AS int) = 1)
  THROW 50120, 'seed-dtrace: default trace enabled is not the default 1 before seeding; run it once on a fresh lab container.', 1;
GO
EXEC sp_configure 'show advanced options', 1;
RECONFIGURE;
GO
EXEC sp_configure 'default trace enabled', 0;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-dtrace.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'default trace enabled'
               AND CAST(value_in_use AS int) = 0 AND CAST(value AS int) = 0)
  THROW 50121, 'seed-dtrace: default trace enabled is not 0 in use and configured.', 1;
PRINT 'seed-dtrace: default trace enabled 0 (in use and configured)';
GO
