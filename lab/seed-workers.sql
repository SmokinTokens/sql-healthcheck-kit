-- LAB ONLY. Never run this on a real server.
-- Plants the S56 (risky legacy engine settings) fixture on a throwaway container:
--   server option 'max worker threads' = 512 (configured; in use after RECONFIGURE if the
--   option is dynamic on this build) -> S56 lists one 'max worker threads' row.
-- priority boost, lightweight pooling and the affinity masks stay at the default 0: they are
-- the negative controls, and the medium-concern branches are proven offline only (setting
-- priority boost or fiber mode on even a lab container is not worth the risk).
-- 'max worker threads' is an advanced option, so 'show advanced options' is turned on first.
-- lab/run-lab.sh then reads all seven options as sa, and lab/assert-legacyopts.py predicts every
-- column of the reader's S56 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name IN ('priority boost', 'lightweight pooling', 'max worker threads', 'affinity mask',
                          'affinity I/O mask', 'affinity64 mask', 'affinity64 I/O mask')
             AND (CAST(value_in_use AS int) <> 0 OR CAST(value AS int) <> 0))
  THROW 50130, 'seed-workers: an S56 option is not the default 0 before seeding; run it once on a fresh lab container.', 1;
GO
EXEC sp_configure 'show advanced options', 1;
RECONFIGURE;
GO
EXEC sp_configure 'max worker threads', 512;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-legacyopts.py expects: 512 configured, and
-- every other S56 option still 0 in use and configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'max worker threads' AND CAST(value AS int) = 512)
  THROW 50131, 'seed-workers: max worker threads is not configured 512.', 1;
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name IN ('priority boost', 'lightweight pooling', 'affinity mask', 'affinity I/O mask',
                          'affinity64 mask', 'affinity64 I/O mask')
             AND (CAST(value_in_use AS int) <> 0 OR CAST(value AS int) <> 0))
  THROW 50132, 'seed-workers: a control option moved away from 0.', 1;
PRINT 'seed-workers: max worker threads configured 512; controls at 0';
GO
