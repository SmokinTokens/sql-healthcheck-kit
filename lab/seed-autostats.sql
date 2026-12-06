-- LAB ONLY. Never run this on a real server.
-- Plants the S63 (auto create statistics OFF, recursive triggers ON) fixture on a throwaway container:
--   NoAutoCreate  AUTO_CREATE_STATISTICS OFF, RECURSIVE_TRIGGERS OFF -> S63 lists it (auto create statistics OFF)
--   RecTrig       AUTO_CREATE_STATISTICS ON,  RECURSIVE_TRIGGERS ON  -> S63 lists it (recursive triggers ON)
--   AcsControl    AUTO_CREATE_STATISTICS ON,  RECURSIVE_TRIGGERS OFF -> not listed (control, defaults)
-- Both defaults (AUTO_CREATE_STATISTICS ON, RECURSIVE_TRIGGERS OFF) hold for every other lab
-- database, so no other lab database is expected in S63.
-- No server option is changed (so the plan cache is kept). No table, trigger, server trigger,
-- Agent job or CDC is created: S63 reads settings only.
-- lab/run-lab.sh then reads every database's settings as sa, and lab/assert-autostats.py
-- predicts every column of the reader's S63 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('NoAutoCreate') IS NOT NULL OR DB_ID('RecTrig') IS NOT NULL OR DB_ID('AcsControl') IS NOT NULL
  THROW 50190, 'seed-autostats: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE NoAutoCreate;
GO
CREATE DATABASE RecTrig;
GO
CREATE DATABASE AcsControl;
GO
ALTER DATABASE NoAutoCreate SET AUTO_CREATE_STATISTICS OFF;
GO
ALTER DATABASE NoAutoCreate SET RECURSIVE_TRIGGERS OFF;
GO
ALTER DATABASE RecTrig SET AUTO_CREATE_STATISTICS ON;
GO
ALTER DATABASE RecTrig SET RECURSIVE_TRIGGERS ON;
GO
ALTER DATABASE AcsControl SET AUTO_CREATE_STATISTICS ON;
GO
ALTER DATABASE AcsControl SET RECURSIVE_TRIGGERS OFF;
GO
-- Fail loudly if the fixture is not what lab/assert-autostats.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'NoAutoCreate'
               AND is_auto_create_stats_on = 0 AND is_recursive_triggers_on = 0)
  THROW 50191, 'seed-autostats: NoAutoCreate is not auto create statistics OFF with recursive triggers OFF.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'RecTrig'
               AND is_auto_create_stats_on = 1 AND is_recursive_triggers_on = 1)
  THROW 50192, 'seed-autostats: RecTrig is not auto create statistics ON with recursive triggers ON.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'AcsControl'
               AND is_auto_create_stats_on = 1 AND is_recursive_triggers_on = 0)
  THROW 50193, 'seed-autostats: AcsControl is not auto create statistics ON with recursive triggers OFF.', 1;
PRINT 'seed-autostats: NoAutoCreate auto create statistics OFF, RecTrig recursive triggers ON, AcsControl (control)';
GO
