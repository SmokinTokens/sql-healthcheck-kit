-- LAB ONLY. Never run this on a real server.
-- Plants the S52 (cross-database ownership chaining) fixture on a throwaway container:
--   server option 'cross db ownership chaining' stays 0 (the default)   -> no server row
--   ChainOn    DB_CHAINING ON                                           -> S52 lists it
--   ChainOff   DB_CHAINING OFF (control)                                -> not listed
-- master, tempdb and msdb have DB_CHAINING on by design; S52 skips them.
-- No objects or chains are created: S52 reads settings only.
-- lab/run-lab.sh then reads the option and every database's is_db_chaining_on as sa, and
-- lab/assert-xdbchain.py predicts every column of the reader's S52 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('ChainOn') IS NOT NULL OR DB_ID('ChainOff') IS NOT NULL
  THROW 50130, 'seed-xdbchain: already seeded; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'cross db ownership chaining'
               AND CAST(value_in_use AS int) = 0 AND CAST(value AS int) = 0)
  THROW 50131, 'seed-xdbchain: cross db ownership chaining is not the default 0 before seeding.', 1;
GO
CREATE DATABASE ChainOn;
GO
CREATE DATABASE ChainOff;
GO
ALTER DATABASE ChainOn SET DB_CHAINING ON;
GO
ALTER DATABASE ChainOff SET DB_CHAINING OFF;
GO
-- Fail loudly if the fixture is not what lab/assert-xdbchain.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'cross db ownership chaining'
               AND CAST(value_in_use AS int) = 0 AND CAST(value AS int) = 0)
  THROW 50132, 'seed-xdbchain: cross db ownership chaining is not 0 in use and configured.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'ChainOn' AND is_db_chaining_on = 1)
  THROW 50133, 'seed-xdbchain: ChainOn does not have DB_CHAINING on.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'ChainOff' AND is_db_chaining_on = 0)
  THROW 50134, 'seed-xdbchain: ChainOff does not have DB_CHAINING off.', 1;
PRINT 'seed-xdbchain: server option 0, ChainOn DB_CHAINING ON, ChainOff OFF (control)';
GO
