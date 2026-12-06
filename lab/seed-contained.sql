-- LAB ONLY. Never run this on a real server.
-- Plants the S50 (contained database authentication) fixture on a throwaway container:
--   server option 'contained database authentication' = 1 (in use and configured) -> S50 lists it
--   ContainPartial   CONTAINMENT = PARTIAL                                       -> S50 lists it
--   ContainNone      CONTAINMENT = NONE (control)                                -> not listed
-- No contained user (and so no password) is created: S50 reads settings only.
-- lab/run-lab.sh then reads the option and every database's containment as sa, and
-- lab/assert-contained.py predicts every column of the reader's S50 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('ContainPartial') IS NOT NULL OR DB_ID('ContainNone') IS NOT NULL
  THROW 50110, 'seed-contained: already seeded; run it once on a fresh lab container.', 1;
GO
EXEC sp_configure 'contained database authentication', 1;
RECONFIGURE;
GO
CREATE DATABASE ContainPartial CONTAINMENT = PARTIAL;
GO
CREATE DATABASE ContainNone CONTAINMENT = NONE;
GO
-- Fail loudly if the fixture is not what lab/assert-contained.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'contained database authentication'
               AND CAST(value_in_use AS int) = 1 AND CAST(value AS int) = 1)
  THROW 50111, 'seed-contained: contained database authentication is not 1 in use and configured.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'ContainPartial' AND containment = 1)
  THROW 50112, 'seed-contained: ContainPartial is not PARTIAL.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'ContainNone' AND containment = 0)
  THROW 50113, 'seed-contained: ContainNone is not NONE.', 1;
PRINT 'seed-contained: option on, ContainPartial PARTIAL, ContainNone NONE (control)';
GO
