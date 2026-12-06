-- LAB ONLY. Never run this on a real server.
-- Plants the S62 (Service Broker and asynchronous statistics update) fixture on a throwaway container:
--   BrokerOn     ENABLE_BROKER, AUTO_UPDATE_STATISTICS_ASYNC OFF            -> S62 lists it (service broker ON)
--   StatsAsync   DISABLE_BROKER, AUTO_UPDATE_STATISTICS_ASYNC ON             -> S62 lists it (async ON)
--   AsyncNoEff   DISABLE_BROKER, AUTO_UPDATE_STATISTICS OFF, ASYNC ON        -> S62 lists it (async ON (no effect))
--   BrkControl   DISABLE_BROKER, AUTO_UPDATE_STATISTICS_ASYNC OFF (control) -> not listed
-- Microsoft says new databases have Service Broker on by default, so the control and the async
-- databases turn it off explicitly. No server option is changed (so the plan cache is kept). No
-- queue, service, table, server trigger or Agent job is created: S62 reads settings only. The new
-- databases are idle; WITH ROLLBACK IMMEDIATE only guards ENABLE_BROKER's exclusive lock against a
-- stray connection.
-- lab/run-lab.sh then reads every database's settings as sa, and lab/assert-broker.py predicts
-- every column of the reader's S62 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('BrokerOn') IS NOT NULL OR DB_ID('StatsAsync') IS NOT NULL OR DB_ID('AsyncNoEff') IS NOT NULL
   OR DB_ID('BrkControl') IS NOT NULL
  THROW 50180, 'seed-broker: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE BrokerOn;
GO
CREATE DATABASE StatsAsync;
GO
CREATE DATABASE AsyncNoEff;
GO
CREATE DATABASE BrkControl;
GO
ALTER DATABASE BrokerOn SET ENABLE_BROKER WITH ROLLBACK IMMEDIATE;
GO
ALTER DATABASE BrokerOn SET AUTO_UPDATE_STATISTICS_ASYNC OFF;
GO
ALTER DATABASE StatsAsync SET DISABLE_BROKER WITH ROLLBACK IMMEDIATE;
GO
ALTER DATABASE StatsAsync SET AUTO_UPDATE_STATISTICS ON;
GO
ALTER DATABASE StatsAsync SET AUTO_UPDATE_STATISTICS_ASYNC ON;
GO
ALTER DATABASE AsyncNoEff SET DISABLE_BROKER WITH ROLLBACK IMMEDIATE;
GO
ALTER DATABASE AsyncNoEff SET AUTO_UPDATE_STATISTICS OFF;
GO
ALTER DATABASE AsyncNoEff SET AUTO_UPDATE_STATISTICS_ASYNC ON;
GO
ALTER DATABASE BrkControl SET DISABLE_BROKER WITH ROLLBACK IMMEDIATE;
GO
ALTER DATABASE BrkControl SET AUTO_UPDATE_STATISTICS_ASYNC OFF;
GO
-- Fail loudly if the fixture is not what lab/assert-broker.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'BrokerOn' AND is_broker_enabled = 1
               AND is_auto_update_stats_async_on = 0 AND is_auto_update_stats_on = 1)
  THROW 50181, 'seed-broker: BrokerOn is not broker ON with async statistics OFF.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'StatsAsync' AND is_broker_enabled = 0
               AND is_auto_update_stats_async_on = 1 AND is_auto_update_stats_on = 1)
  THROW 50182, 'seed-broker: StatsAsync is not broker OFF with async statistics ON.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'AsyncNoEff' AND is_broker_enabled = 0
               AND is_auto_update_stats_async_on = 1 AND is_auto_update_stats_on = 0)
  THROW 50183, 'seed-broker: AsyncNoEff is not broker OFF, auto update OFF, async ON.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'BrkControl' AND is_broker_enabled = 0
               AND is_auto_update_stats_async_on = 0 AND is_auto_update_stats_on = 1)
  THROW 50184, 'seed-broker: BrkControl is not broker OFF with async statistics OFF.', 1;
PRINT 'seed-broker: BrokerOn broker ON, StatsAsync async ON, AsyncNoEff async ON (no effect), BrkControl (control)';
GO
