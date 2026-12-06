-- LAB ONLY. Never run this on a real server.
-- Plants the S62 (asynchronous statistics update) fixture on a throwaway container:
--   StatsAsync    AUTO_UPDATE_STATISTICS ON,  AUTO_UPDATE_STATISTICS_ASYNC ON  -> S62 lists it (ON)
--   AsyncNoEff    AUTO_UPDATE_STATISTICS OFF, AUTO_UPDATE_STATISTICS_ASYNC ON  -> S62 lists it (ON (no effect))
--   AsyncControl  AUTO_UPDATE_STATISTICS ON,  AUTO_UPDATE_STATISTICS_ASYNC OFF -> not listed (control)
-- AUTO_UPDATE_STATISTICS_ASYNC is OFF by default, so no other lab database is expected in S62.
-- No server option is changed (so the plan cache is kept). No queue, service, table, server
-- trigger or Agent job is created: S62 reads settings only.
-- lab/run-lab.sh then reads every database's settings as sa, and lab/assert-asyncstats.py
-- predicts every column of the reader's S62 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('StatsAsync') IS NOT NULL OR DB_ID('AsyncNoEff') IS NOT NULL OR DB_ID('AsyncControl') IS NOT NULL
  THROW 50180, 'seed-asyncstats: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE StatsAsync;
GO
CREATE DATABASE AsyncNoEff;
GO
CREATE DATABASE AsyncControl;
GO
ALTER DATABASE StatsAsync SET AUTO_UPDATE_STATISTICS ON;
GO
ALTER DATABASE StatsAsync SET AUTO_UPDATE_STATISTICS_ASYNC ON;
GO
ALTER DATABASE AsyncNoEff SET AUTO_UPDATE_STATISTICS OFF;
GO
ALTER DATABASE AsyncNoEff SET AUTO_UPDATE_STATISTICS_ASYNC ON;
GO
ALTER DATABASE AsyncControl SET AUTO_UPDATE_STATISTICS ON;
GO
ALTER DATABASE AsyncControl SET AUTO_UPDATE_STATISTICS_ASYNC OFF;
GO
-- Fail loudly if the fixture is not what lab/assert-asyncstats.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'StatsAsync'
               AND is_auto_update_stats_async_on = 1 AND is_auto_update_stats_on = 1)
  THROW 50181, 'seed-asyncstats: StatsAsync is not auto update ON with async statistics ON.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'AsyncNoEff'
               AND is_auto_update_stats_async_on = 1 AND is_auto_update_stats_on = 0)
  THROW 50182, 'seed-asyncstats: AsyncNoEff is not auto update OFF with async statistics ON.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'AsyncControl'
               AND is_auto_update_stats_async_on = 0 AND is_auto_update_stats_on = 1)
  THROW 50183, 'seed-asyncstats: AsyncControl is not auto update ON with async statistics OFF.', 1;
PRINT 'seed-asyncstats: StatsAsync async ON, AsyncNoEff async ON (no effect), AsyncControl (control)';
GO
